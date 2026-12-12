"""商品图片托管：上传与批量转存。

自旧 app.py 的 /api/images/upload、/api/images/transfer 平移（存储逻辑来自
services/storage_service.py）。发布时 Ozon 只能抓取公网 URL，因此：
- 公网 CDN 图（alicdn 等）未配置自有托管时直接引用原 URL；
- base64 / 代理 URL / 内网图下载转存到本地 uploads 或七牛云。
"""
from __future__ import annotations

import base64
import binascii
import hashlib
import hmac
import json
import time
import urllib.parse
import urllib.request
import uuid
from typing import Any

from ...core import config as core_config

IMAGE_EXTENSIONS = {"jpg", "jpeg", "png", "webp", "gif", "mp4"}
_CONTENT_TYPE_EXT = {
    "image/jpeg": "jpg",
    "image/jpg": "jpg",
    "image/png": "png",
    "image/webp": "webp",
    "image/gif": "gif",
}
_DOWNLOAD_TIMEOUT = 15
_DOWNLOAD_HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
        "(KHTML, like Gecko) Chrome/120.0 Safari/537.36"
    ),
    "Referer": "https://detail.1688.com/",
    "Accept": "image/webp,image/apng,image/*,*/*;q=0.8",
}


class ImageError(ValueError):
    """图片处理失败（格式/大小/下载错误）。"""


# ---------- 存储后端 ----------


def is_public_media_url(url: str) -> bool:
    """Validate URL form and exclude local hosts; does not probe reachability."""
    from ipaddress import ip_address

    try:
        parsed = urllib.parse.urlsplit(url)
        host = (parsed.hostname or "").rstrip(".").lower()
        if parsed.scheme not in ("http", "https") or not host or parsed.username is not None:
            return False
        try:
            address = ip_address(host)
        except ValueError:
            return "." in host and not host.endswith((".localhost", ".local"))
        return address.is_global and not address.is_multicast
    except ValueError:
        return False


def has_public_hosting() -> bool:
    """是否具备公网素材托管配置；实际直链还需由 Ozon 下载验证。"""
    if is_public_media_url(core_config.IMAGE_BASE_URL):
        return True
    if core_config.MEDIA_UPLOAD_URL and is_public_media_url(
        core_config.MEDIA_PUBLIC_BASE or core_config.IMAGE_BASE_URL
    ):
        return True
    return (core_config.OBJECT_STORAGE_TYPE == "qiniu"
            and all((core_config.QINIU_ACCESS_KEY, core_config.QINIU_SECRET_KEY, core_config.QINIU_BUCKET))
            and is_public_media_url(core_config.QINIU_DOMAIN))


def is_public_cdn_url(url: str) -> bool:
    """公网 CDN 图可直接被 Ozon 抓取，无需转存。"""
    if not str(url).startswith(("http://", "https://")):
        return False
    if "://localhost" in url or "://127.0.0.1" in url:
        return False
    return any(domain in url for domain in core_config.PUBLIC_CDN_DOMAINS)


def _urlsafe_b64encode(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).decode("utf-8").rstrip("=")


def _upload_to_qiniu(image_data: bytes, filename: str, domain: str) -> str | None:
    """上传到七牛云对象存储，失败返回 None（调用方降级本地存储）。"""
    access_key = core_config.QINIU_ACCESS_KEY
    secret_key = core_config.QINIU_SECRET_KEY
    bucket = core_config.QINIU_BUCKET
    if not all([access_key, secret_key, bucket, domain]):
        return None

    put_policy = {"scope": f"{bucket}:{filename}", "deadline": int(time.time()) + 3600}
    encoded_policy = _urlsafe_b64encode(json.dumps(put_policy).encode("utf-8"))
    sign = hmac.new(
        secret_key.encode("utf-8"), encoded_policy.encode("utf-8"), hashlib.sha1
    ).digest()
    token = f"{access_key}:{_urlsafe_b64encode(sign)}:{encoded_policy}"

    boundary = "----GeekOzonBoundary" + uuid.uuid4().hex[:8]
    body = b""
    for field, value in (("token", token), ("key", filename)):
        body += f"--{boundary}\r\n".encode()
        body += f'Content-Disposition: form-data; name="{field}"\r\n\r\n'.encode()
        body += value.encode() + b"\r\n"
    body += f"--{boundary}\r\n".encode()
    body += b'Content-Disposition: form-data; name="file"; filename="' + filename.encode() + b'"\r\n'
    body += b"Content-Type: application/octet-stream\r\n\r\n"
    body += image_data + b"\r\n"
    body += f"--{boundary}--\r\n".encode()

    request = urllib.request.Request(
        "https://up.qiniup.com/", data=body, method="POST"
    )
    request.add_header("Content-Type", f"multipart/form-data; boundary={boundary}")
    try:
        with urllib.request.urlopen(request, timeout=_DOWNLOAD_TIMEOUT):
            return f"{domain.rstrip('/')}/{filename}"
    except Exception as exc:  # noqa: BLE001 - 网络异常统一降级
        print(f"[图片存储] 七牛云上传失败，降级本地存储: {exc}")
        return None


_UPLOAD_USER_AGENT = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/124.0.0.0 Safari/537.36"
)

_MEDIA_CONTENT_TYPES = {
    "jpg": "image/jpeg",
    "jpeg": "image/jpeg",
    "png": "image/png",
    "webp": "image/webp",
    "gif": "image/gif",
    "mp4": "video/mp4",
}


def _upload_to_http(image_data: bytes, filename: str, ext: str) -> str | None:
    """推送到自建图库/对象站，失败返回 None（调用方降级本地存储）。

    两种形态共用一套配置：
    - WebDAV/目录式：MEDIA_UPLOAD_URL 含 {filename}，按 MEDIA_UPLOAD_METHOD 直接写文件；
    - 上传接口：MEDIA_UPLOAD_URL 固定，POST/PUT 一个 multipart 字段（MEDIA_UPLOAD_FIELD）。
    返回的直链优先取响应里的 url/key/path，否则用 MEDIA_PUBLIC_BASE 拼。
    """
    endpoint = core_config.MEDIA_UPLOAD_URL
    if not endpoint:
        return None
    method = core_config.MEDIA_UPLOAD_METHOD or "PUT"
    content_type = _MEDIA_CONTENT_TYPES.get(ext, "application/octet-stream")
    directory_style = "{filename}" in endpoint
    url = endpoint.replace("{filename}", urllib.parse.quote(filename)) if directory_style else endpoint
    if core_config.MEDIA_UPLOAD_QUERY:
        extra = core_config.MEDIA_UPLOAD_QUERY.lstrip("?&")
        url += ("&" if "?" in url else "?") + extra
    # 目录式上传时，公开直链要沿用 URL 目录（如 /media/{filename} → <base>/media/<file>）。
    path_prefix = urllib.parse.urlsplit(url).path.rsplit("/", 1)[0] + "/" if directory_style else "/"

    if directory_style:
        body = image_data
        headers = {"Content-Type": content_type}
    else:
        boundary = "----GeekOzonBoundary" + uuid.uuid4().hex[:8]
        body = (
            f"--{boundary}\r\n".encode()
            + f'Content-Disposition: form-data; name="{core_config.MEDIA_UPLOAD_FIELD}"; '
            f'filename="{filename}"\r\n'.encode()
            + f"Content-Type: {content_type}\r\n\r\n".encode()
            + image_data
            + b"\r\n"
            + f"--{boundary}--\r\n".encode()
        )
        headers = {"Content-Type": f"multipart/form-data; boundary={boundary}"}
    if core_config.MEDIA_UPLOAD_TOKEN:
        header = core_config.MEDIA_UPLOAD_TOKEN_HEADER or "Authorization"
        prefix = core_config.MEDIA_UPLOAD_TOKEN_PREFIX
        headers[header] = f"{prefix}{core_config.MEDIA_UPLOAD_TOKEN}"
    # 不少对象站前置 Cloudflare，会直接拦掉 Python-urllib 的默认 UA（403）。
    headers.setdefault("User-Agent", _UPLOAD_USER_AGENT)
    headers.setdefault("Accept", "application/json, */*")

    request = urllib.request.Request(url, data=body, method=method, headers=headers)
    try:
        with urllib.request.urlopen(request, timeout=max(_DOWNLOAD_TIMEOUT, 120)) as response:
            payload = response.read(4096).decode("utf-8", "ignore")
    except Exception as exc:  # noqa: BLE001 - 网络异常统一降级
        print(f"[图片存储] 自建图库上传失败，降级本地存储: {exc}")
        return None

    remote = ""
    if payload.strip().startswith("{"):
        try:
            data = json.loads(payload)
        except ValueError:
            data = {}
        for key in ("url", "key", "path", "filename", "data"):
            value = data.get(key)
            if isinstance(value, dict):
                value = value.get("url") or value.get("key")
            if isinstance(value, str) and value.strip():
                remote = value.strip()
                break
    if remote.startswith(("http://", "https://")):
        return remote
    base = (core_config.MEDIA_PUBLIC_BASE or core_config.IMAGE_BASE_URL).rstrip("/")
    if not base:
        return None
    path = remote.lstrip("/") or f"{path_prefix.lstrip('/')}{filename}"
    return f"{base}/{path}"


def save_image(image_data: bytes, ext: str = "jpg", base_url: str = "") -> str:
    """保存图片二进制，返回可访问 URL。

    base_url 为当前请求的服务地址（本地存储且未配置 IMAGE_BASE_URL 时使用）。
    """
    ext = ext if ext in IMAGE_EXTENSIONS else "jpg"
    filename = f"{uuid.uuid4().hex[:16]}.{ext}"

    if core_config.OBJECT_STORAGE_TYPE == "http" or core_config.MEDIA_UPLOAD_URL:
        url = _upload_to_http(image_data, filename, ext)
        if url:
            return url

    if core_config.OBJECT_STORAGE_TYPE == "qiniu":
        url = _upload_to_qiniu(image_data, filename, core_config.QINIU_DOMAIN)
        if url:
            return url

    core_config.UPLOAD_DIR.mkdir(parents=True, exist_ok=True)
    (core_config.UPLOAD_DIR / filename).write_bytes(image_data)
    base = (core_config.IMAGE_BASE_URL or base_url or "http://127.0.0.1:5001").rstrip("/")
    return f"{base}/uploads/{filename}"


# ---------- 对外能力 ----------


def upload_image(
    data: bytes, filename: str, base_url: str = ""
) -> dict[str, str]:
    """保存上传的单张图片。"""
    if len(data) > core_config.MAX_IMAGE_SIZE:
        limit_mb = core_config.MAX_IMAGE_SIZE // 1024 // 1024
        raise ImageError(f"图片大小超过限制（{limit_mb}MB）")
    ext = filename.rsplit(".", 1)[-1].lower() if "." in filename else "jpg"
    if ext not in IMAGE_EXTENSIONS:
        ext = "jpg"
    url = save_image(data, ext, base_url)
    return {"url": url, "filename": url.rsplit("/", 1)[-1]}


def _store_one(img_url: str, base_url: str) -> tuple[str, bool, str]:
    """转存单张图片，返回 (url, success, error)。"""
    if not img_url:
        return "", False, "空 URL"

    # 已托管的本地图片：补全域名即可
    if img_url.startswith("/uploads/") or "/uploads/" in img_url:
        return (img_url if img_url.startswith("http") else f"{base_url}{img_url}"), True, ""

    # base64 内联图直接落盘
    if img_url.startswith("data:"):
        header, _, payload = img_url.partition(",")
        ext = "jpg"
        for marker, mapped in (("image/png", "png"), ("image/webp", "webp"), ("image/gif", "gif")):
            if marker in header:
                ext = mapped
                break
        try:
            return save_image(base64.b64decode(payload), ext, base_url), True, ""
        except (binascii.Error, ValueError) as exc:
            return "", False, f"base64 解码失败: {exc}"

    # 代理 URL：取出真实地址再处理
    if "/api/image_proxy?url=" in img_url:
        query = urllib.parse.parse_qs(urllib.parse.urlparse(img_url).query)
        actual = query.get("url", [""])[0]
        if actual:
            img_url = actual

    # 公网 CDN：未配置自有托管时直接引用（Ozon 可访问）
    if is_public_cdn_url(img_url) and not has_public_hosting():
        return img_url, True, ""

    if not img_url.startswith(("http://", "https://")):
        return "", False, f"不支持的图片地址: {img_url[:80]}"

    request = urllib.request.Request(img_url)
    for key, value in _DOWNLOAD_HEADERS.items():
        request.add_header(key, value)
    try:
        with urllib.request.urlopen(request, timeout=_DOWNLOAD_TIMEOUT) as resp:
            content_type = (resp.headers.get("Content-Type") or "image/jpeg").split(";")[0].strip()
            image_data = resp.read()
    except Exception as exc:  # noqa: BLE001 - 下载失败需回退原 URL
        if is_public_cdn_url(img_url):
            return img_url, True, ""
        return "", False, f"下载失败: {exc}"

    if len(image_data) > core_config.MAX_IMAGE_SIZE:
        return "", False, "图片大小超过限制"

    ext = _CONTENT_TYPE_EXT.get(content_type, "jpg")
    return save_image(image_data, ext, base_url), True, ""


def transfer_images(images: list[str], base_url: str = "") -> list[dict[str, Any]]:
    """批量转存，返回 [{original, url, success, error?}]。"""
    results: list[dict[str, Any]] = []
    for img_url in images:
        url, success, error = _store_one(str(img_url), base_url)
        item: dict[str, Any] = {"original": img_url, "url": url, "success": success}
        if error:
            item["error"] = error
        results.append(item)
    return results


def fetch_image_bytes(img_url: str) -> bytes | None:
    """下载图片原始字节（含 base64 / 代理 URL 解析）；失败返回 None。"""
    if not img_url:
        return None
    if img_url.startswith("data:"):
        _, _, payload = img_url.partition(",")
        try:
            return base64.b64decode(payload)
        except (binascii.Error, ValueError):
            return None
    if "/api/image_proxy?url=" in img_url:
        query = urllib.parse.parse_qs(urllib.parse.urlparse(img_url).query)
        actual = query.get("url", [""])[0]
        if actual:
            img_url = actual
    if img_url.startswith("/uploads/"):
        local = core_config.UPLOAD_DIR / img_url.rsplit("/", 1)[-1]
        try:
            if local.is_file():
                return local.read_bytes()
        except OSError:
            return None
        return None
    if img_url.startswith("/api/media/files/"):
        # 素材库对外暴露的下载地址（media/router.py 的 /files/{filename}），
        # 与 /uploads/ 指向同一目录。预览与上架改图都走这里取水印底图。
        local = core_config.UPLOAD_DIR / img_url.rsplit("/", 1)[-1]
        try:
            if local.is_file():
                return local.read_bytes()
        except OSError:
            return None
        return None
    if img_url.startswith(("http://", "https://")):
        # 本机绝对地址（上传接口返回的是 http://127.0.0.1:5001/uploads/x.png）
        # 直接读磁盘，避免自己 HTTP 请求自己造成的死锁/超时。
        parsed = urllib.parse.urlparse(img_url)
        if (parsed.hostname or "") in ("127.0.0.1", "localhost", "0.0.0.0"):
            if parsed.path.startswith(("/uploads/", "/api/media/files/")):
                local = core_config.UPLOAD_DIR / parsed.path.rsplit("/", 1)[-1]
                try:
                    if local.is_file():
                        return local.read_bytes()
                except OSError:
                    return None
    if not img_url.startswith(("http://", "https://")):
        return None
    request = urllib.request.Request(img_url)
    for key, value in _DOWNLOAD_HEADERS.items():
        request.add_header(key, value)
    try:
        with urllib.request.urlopen(request, timeout=_DOWNLOAD_TIMEOUT) as resp:
            data = resp.read()
        return data if len(data) <= core_config.MAX_IMAGE_SIZE else None
    except Exception:  # noqa: BLE001
        return None


def store_processed_image(data: bytes, base_url: str = "", ext: str = "webp") -> str:
    """保存引擎处理后的图片，返回可访问 URL。"""
    return save_image(data, ext, base_url)


def is_hosted_image(url: str) -> bool:
    """是否是**我们自己托管**的图片（本机 uploads 或对象存储域名），可安全清理。

    Ozon 原 CDN 图（ir-20.ozonstatic.cn 等）不是我们托管的，不能也不该删。
    """
    text = str(url or "")
    if not text:
        return False
    if "/uploads/" in text:
        return True
    domain = (core_config.QINIU_DOMAIN or "").strip().rstrip("/")
    return bool(domain) and text.startswith(domain)


def delete_hosted_image(url: str) -> bool:
    """删除一张我们自己托管的图片（本地文件或对象存储）。返回是否删除成功。

    ⚠️ 调用方必须先确认该图所属商品已上架成功（Ozon 已抓走副本），
    否则会导致在途商品图片 404、上架失败。
    """
    text = str(url or "")
    if not is_hosted_image(text):
        return False
    filename = text.rsplit("/", 1)[-1].split("?", 1)[0]
    if not filename:
        return False
    if "/uploads/" in text:
        path = core_config.UPLOAD_DIR / filename
        try:
            if path.is_file():
                path.unlink()
                return True
        except OSError:
            return False
        return False
    # 对象存储：调用方可用各自 SDK；此处只处理本地，七牛留待扩展
    return False


