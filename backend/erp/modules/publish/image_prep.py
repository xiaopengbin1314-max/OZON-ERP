"""发布前图片预处理。

自旧 services/publish_service.py 的 ``preprocess_images_for_publish``（180-471）
与 ``_download_and_save_image``（133-179）平移。

存储逻辑不重复实现：下载/落盘/对象存储统一复用
``modules/media/images.py``（旧 services/storage_service.py 的对应实现）：

- base64、代理 URL、需要转存的 http 图 → ``images.transfer_images``（含大小校验）；
- 本地 /uploads 图与公网 URL 的判定沿用旧版语义：
  未配置自有托管时，公网 CDN（alicdn 等）与普通公网 URL 都直接引用原地址，
  只有配置了 IMAGE_BASE_URL / 七牛云后才转存到自有托管。

旧版用独立线程池并发下载；新版复用 media 层同步转存（单商品图片数量有限，
且发布本身已在后台 worker 线程执行，不再额外开线程池）。
"""
from __future__ import annotations

from typing import Any

from ...core import config as core_config
from ..media import images as media_images
from ..media import image_engine

# 公网 CDN 域名，Ozon 可直接抓取；未配置托管时保留原 URL
PUBLIC_CDN_DOMAINS = tuple(core_config.PUBLIC_CDN_DOMAINS)


def _base_url(fallback: str = '') -> str:
    return (
        core_config.IMAGE_BASE_URL or fallback or 'http://127.0.0.1:5001'
    ).rstrip('/')


def _has_public_hosting() -> bool:
    return media_images.has_public_hosting()


def _is_public_cdn_url(url: str) -> bool:
    return media_images.is_public_cdn_url(url)


def _looks_like_url(value: str) -> bool:
    return value.startswith(('http://', 'https://', 'data:', '/api/image_proxy', '/uploads/'))


def _to_stored_url(url: str, base_url: str) -> tuple[str | None, str]:
    """调用 media 层转存单张图片，返回 (新URL, 错误信息)。"""
    result = media_images.transfer_images([url], base_url)[0]
    if result.get('success') and result.get('url'):
        return result['url'], ''
    return None, result.get('error') or f'图片转存失败: {url[:60]}'


def _process_single_image(url: Any, base_url: str) -> tuple[str | None, str]:
    """处理单张图片 URL，返回 (新URL, 错误信息)；无需转存时原样返回。"""
    if not url or not isinstance(url, str):
        return None, ''

    # base64 内联图 / 代理 URL：media 层负责解码、提取真实地址与落盘
    if url.startswith('data:') or '/api/image_proxy?' in url:
        new_url, error = _to_stored_url(url, base_url)
        if not new_url:
            return None, error
        return new_url, ''

    # 已是本地托管的图片：补全域名（localhost + 公网 IMAGE_BASE_URL 时改写）
    if url.startswith('/uploads/'):
        return f'{base_url}{url}', ''
    if '/uploads/' in url and url.startswith('http'):
        if core_config.IMAGE_BASE_URL and ('://localhost' in url or '://127.0.0.1' in url):
            idx = url.find('/uploads/')
            return f"{core_config.IMAGE_BASE_URL.rstrip('/')}{url[idx:]}", ''
        return url, ''

    # 公网 CDN 图片（alicdn 等）：未配置公网托管时直接用原 URL
    if _is_public_cdn_url(url) and not _has_public_hosting():
        return url, ''

    if url.startswith(('http://', 'https://')):
        # 已配置公网托管时转存到自有托管（更可靠）；否则公网 URL 直接使用
        if _has_public_hosting():
            new_url, error = _to_stored_url(url, base_url)
            if new_url:
                return new_url, ''
            # 转存失败时回退使用原 URL（旧版同样回退）
            return url, error
        return url, ''

    return None, f'不支持的图片格式: {url[:60]}'


def _template_logo_bytes(template_config: dict[str, Any] | None) -> bytes | None:
    """按模板配置取图片水印底图字节。

    历史缺陷：``image_engine.process_image_bytes`` 的图片水印分支要求
    ``logo_asset`` 非空（image_engine.py:289），但本模块与预览接口原先都没传，
    导致「图片水印」在预览和上架两条链路里都被静默跳过，用户以为开了却没效果。
    """
    if not template_config:
        return None
    if not bool(template_config.get('enableWatermark')):
        return None
    if str(template_config.get('watermarkType') or 'text') != 'image':
        return None
    url = str(template_config.get('imageWatermarkUrl') or '').strip()
    if not url:
        options = template_config.get('watermarkOptions')
        if isinstance(options, dict):
            url = str(options.get('imageWatermarkUrl') or '').strip()
    if not url or url.startswith('blob:'):
        return None
    try:
        return media_images.fetch_image_bytes(url)
    except Exception:  # noqa: BLE001 - 底图取不到就退化为无水印
        return None


def _apply_template(url: str, base_url: str, template_config: dict[str, Any] | None) -> tuple[str | None, str]:
    """把模板配置应用到一张图片：下载 → 处理 → 存回，返回 (新URL, 错误)。"""
    if not template_config:
        return None, ''
    raw = media_images.fetch_image_bytes(url)
    if not raw:
        return None, ''
    try:
        processed = image_engine.process_image_bytes(
            raw, template_config, logo_asset=_template_logo_bytes(template_config)
        )
    except Exception as exc:  # noqa: BLE001 - 处理失败则回退原图
        return None, f'改图失败: {type(exc).__name__}: {str(exc)[:80]}'
    new_url = media_images.store_processed_image(processed, base_url)
    return (new_url, '') if new_url else (None, '改图后保存失败')


def preprocess_images_for_publish(product: dict[str, Any], base_url: str = '',
                                  template_config: dict[str, Any] | None = None,
                                  template_name: str = '') -> tuple[bool, list[str]]:
    """确保商品所有图片都是公网可访问的 URL（可选套改图模板）。

    处理逻辑（智能转存，零配置即可发布）：
    1. base64 图片 → 保存到后端/对象存储 → 返回 URL
    2. 代理 URL (/api/image_proxy?url=...) → 提取实际 URL → 下载转存
    3. 公网 CDN 图片（alicdn 等）→ 未配置自有托管时直接保留原 URL
    4. 已是 /uploads/ 的本地托管图片 → 补全为完整 URL
    5. 其他公网 URL → 未配置托管时保持不变
    6. 传了 ``template_config`` 时：先按模板改图（水印/边框/放大/像素扰动/比例），
       再走上面的转存逻辑

    修改 product 的 images、skus 中的图片字段、detailImages。

    Returns:
        tuple: (success: bool, errors: list[str])
    """
    errors: list[str] = []
    base = _base_url(base_url)
    has_public_hosting = _has_public_hosting()

    # === 收集所有需要处理的图片 URL（去重） ===
    all_urls: list[str] = []
    seen: set[str] = set()

    def collect(value: Any) -> None:
        if not isinstance(value, str) or not value or value in seen:
            return
        seen.add(value)
        all_urls.append(value)

    for img in product.get('images') or []:
        collect(img)
    for sku in product.get('skus') or []:
        if not isinstance(sku, dict):
            continue
        collect(sku.get('image'))
        for img in sku.get('images') or []:
            collect(img)
        # combo 存的是 SKU 属性值（颜色名、尺码等文本），只有看起来像图片 URL
        # 的值才收集（保留旧版兼容性）。
        combo = sku.get('combo') or {}
        for val in combo.values():
            if isinstance(val, str) and _looks_like_url(val):
                collect(val)
    for img in product.get('detailImages') or []:
        collect(img)

    # === 逐张处理，构建 原URL → 新URL 映射 ===
    url_map: dict[str, str | None] = {}
    for url in all_urls:
        # 先套改图模板（若配置），得到新的本地 URL 再走转存
        if template_config:
            processed_url, tpl_error = _apply_template(url, base, template_config)
            if processed_url:
                url_map[url] = processed_url
                continue
            if tpl_error:
                errors.append(tpl_error)
        try:
            new_url, error = _process_single_image(url, base)
        except Exception as exc:  # noqa: BLE001 - 单张失败不应中断其余图片
            new_url, error = None, f'图片处理异常: {url[:60]} - {exc}'
        if error:
            errors.append(error)
        url_map[url] = new_url

    # === 将处理结果写回 product 对象 ===
    def replace_url(url):
        if not url:
            return url
        return url_map.get(url, url) or url

    if product.get('images'):
        product['images'] = [u for u in (replace_url(img) for img in product['images']) if u]
    for sku in product.get('skus') or []:
        if not isinstance(sku, dict):
            continue
        if sku.get('image'):
            sku['image'] = replace_url(sku['image'])
        if sku.get('images'):
            sku['images'] = [u for u in (replace_url(img) for img in sku['images']) if u]
        combo = sku.get('combo') or {}
        for key, val in list(combo.items()):
            if isinstance(val, str) and val in url_map:
                new_val = url_map[val]
                if new_val:
                    combo[key] = new_val
    if product.get('detailImages'):
        product['detailImages'] = [u for u in (replace_url(img) for img in product['detailImages']) if u]

    # 检查是否有足够的主图
    if not product.get('images'):
        errors.append('商品没有有效的主图（所有图片转存失败或无图片）')

    # 最终校验：主图若仍是 localhost URL 且未配置公网托管，Ozon 服务器无法访问
    if not has_public_hosting:
        localhost_imgs = [
            u for u in product.get('images', [])
            if isinstance(u, str) and ('://localhost' in u or '://127.0.0.1' in u)
            and not _is_public_cdn_url(u)
        ]
        if localhost_imgs:
            errors.append(
                '图片为 localhost URL，Ozon 无法访问。解决方案（任选其一）：\n'
                '1. 在 backend/.env 配置 IMAGE_BASE_URL 为公网地址（如内网穿透地址 cpolar/ngrok）\n'
                '2. 配置对象存储：OBJECT_STORAGE_TYPE=qiniu 并填写七牛云凭证\n'
                '3. 重新采集商品，让图片保持公网 CDN 源 URL（alicdn 等）'
            )

    return (len(errors) == 0, errors)
