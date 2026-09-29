"""Ozon 买家前台全量多模态数据补全引擎 (Modular Ozon Detail Enricher)。

基于 Ozon 买家前台公开聚合端点（entrypoint-api.bx），在 Camoufox 浏览器上下文中直接执行两跳取数：
  - 第 1 跳：/api/entrypoint-api.bx/page/json/v2?url=/product/{sku}/
    ➔ 提取：高清相册大图池（webGallery）、视频直链（webListPhotos）、短规格特征、俄文标题、价格。
  - 第 2 跳：/api/entrypoint-api.bx/page/json/v2?url=/product/{sku}/?layout_container=pdpPage2column&layout_page_index=2
    ➔ 提取：长副文本纯文本描述（webDescription / richAnnotation）、标签数组（tagList）。

特性：
  - 纯自主协议反代，无需卖家登录态，无需向第三方服务付费。
  - 支持单条与批量秒级并发（首条建上下文并自解盾，后续条目 1.2s~1.5s/SKU）。
  - 全方位安全兜底：超时或无浏览器环境时不阻断主流程，降级回退基础字段。
"""
from __future__ import annotations

import json
import logging
import threading
import time
from pathlib import Path
from typing import Any

logger = logging.getLogger("erp.ozon_enricher")

# Camoufox 浏览器推荐性能与防挂起选项
_CAMOUFOX_PREFS = {
    "dom.timeout.enable_budget_timer_throttling": False,
    "dom.min_background_timeout_value": 4,
    "dom.min_tracking_background_timeout_value": 4,
    "dom.timeout.throttling_delay": 0,
    "dom.timeout.tracking_throttling_delay": 0,
    "dom.timeout.background_budget_regeneration_rate": 1,
    "dom.timeout.background_throttling_max_budget": -1,
    "dom.timeout.budget_throttling_max_delay": 0,
    "network.http.throttle.enable": False,
    "widget.windows.window_occlusion_tracking.enabled": False,
    "layout.throttled_frame_rate": 60,
    "browser.tabs.unloadOnLowMemory": False,
    "gfx.webrender.enabled": False,
    "gfx.webrender.all": False,
    "layers.acceleration.disabled": True,
    "layers.offmainthreadcomposition.enabled": False,
}

_CAMOUFOX_EXECUTABLE_CANDIDATES = [
    Path(r"C:\Users\Administrator\AppData\Local\camoufox\camoufox\Cache\camoufox.exe"),
    Path.home() / "AppData" / "Local" / "camoufox" / "camoufox" / "Cache" / "camoufox.exe",
]

# 页面内 JavaScript 解析算法（两跳 JSON 解析）
_PAGE_PARSE_SCRIPT = r"""
(function(j) {
  const ws = (j && j.widgetStates) || {};
  const keys = Object.keys(ws);
  function tp(v) {
    if (!v) return null;
    if (typeof v === 'object') return v;
    try { return JSON.parse(v); } catch(e) { return null; }
  }
  const pick = (frag) => keys.filter(k => k.split('-')[0] === frag);
  const out = {};

  // 1. 高清大图池 (webGallery)
  out.images = [];
  for (const k of pick('webGallery')) {
    const g = tp(ws[k]);
    if (g && Array.isArray(g.images)) {
      for (const im of g.images) {
        const src = (im && (im.src || im.image || im.url)) || '';
        if (src) out.images.push(src);
      }
    }
  }
  out.images = [...new Set(out.images)];

  // 2. 视频列表 (webListPhotos)
  out.videos = [];
  for (const k of pick('webListPhotos')) {
    const lp = tp(ws[k]);
    if (lp && Array.isArray(lp.mediaContent)) {
      for (const m of lp.mediaContent) {
        if (m.type === 'VIDEO' && m.videoUrl) out.videos.push(m.videoUrl);
      }
    }
  }

  // 3. 描述全文 (webDescription / richAnnotation)
  out.description = '';
  for (const k of keys) {
    const base = k.split('-')[0].toLowerCase();
    if (base === 'webdescription' || base.includes('description') || base.includes('richtext')) {
      const d = tp(ws[k]);
      if (d) {
        if (typeof d === 'string') out.description = d;
        else if (d.richAnnotation) out.description = d.richAnnotation;
        else if (d.text) out.description = d.text;
        else if (d.content) out.description = typeof d.content === 'string' ? d.content : JSON.stringify(d.content);
      }
    }
  }

  // 4. 标签列表 (tagList / webHashtags)
  out.tags = [];
  for (const k of keys) {
    if (k.split('-')[0] === 'tagList') {
      const t = tp(ws[k]);
      if (t && Array.isArray(t.items)) {
        out.tags = t.items.map(x => (x && x.name) || '').filter(Boolean);
      }
    }
  }
  if (!out.tags.length) {
    for (const k of keys) {
      if (k.toLowerCase().includes('hashtag')) {
        const h = tp(ws[k]);
        if (h && Array.isArray(h.badges)) {
          for (const b of h.badges) {
            const txt = (b && (b.text || b.name)) || '';
            if (txt) out.tags.push(txt.replace(/^#/, ''));
          }
        }
      }
    }
  }

  // 5. 核心规格特征 (webShortCharacteristics)
  out.characteristics = [];
  for (const k of pick('webShortCharacteristics')) {
    const c = tp(ws[k]);
    if (c && Array.isArray(c.characteristics)) {
      out.characteristics = c.characteristics.map(x => ({
        title: (x.title && x.title.textRs && x.title.textRs[0] && x.title.textRs[0].content) || (x.title || ''),
        value: (x.values && x.values[0] && x.values[0].text) || ''
      }));
    }
  }

  // 6. 俄文官方完整标题与现价
  for (const k of pick('webProductHeading')) {
    const h = tp(ws[k]);
    if (h && h.title) out.title = h.title;
  }
  for (const k of pick('webPrice')) {
    const p = tp(ws[k]);
    if (p) out.price = p.cardPrice || p.price;
  }

  return out;
})
"""

_LOCK = threading.RLock()


def _resolve_camoufox_executable() -> str | None:
    for candidate in _CAMOUFOX_EXECUTABLE_CANDIDATES:
        if candidate.is_file():
            return str(candidate)
    return None


def fetch_product_full_detail(sku: str, timeout_sec: int = 35) -> dict[str, Any]:
    """单条 SKU 买家全量详情补全。失败时安全返回空包，不抛出异常。"""
    res = batch_fetch_product_details([sku], timeout_sec=timeout_sec)
    return res.get(str(sku)) or {
        "sku": str(sku),
        "status": "fallback",
        "images": [],
        "videos": [],
        "description": "",
        "tags": [],
        "characteristics": [],
    }


def batch_fetch_product_details(skus: list[str], timeout_sec: int = 60) -> dict[str, dict[str, Any]]:
    """批量 SKU 买家多模态详情拉取。

    复用同一浏览器会话，过盾一次后快速获取批内所有商品。
    返回: { sku: { sku, images, videos, description, tags, characteristics, status } }
    """
    clean_skus = [str(s).strip() for s in skus if str(s).strip()]
    if not clean_skus:
        return {}

    exe = _resolve_camoufox_executable()
    if not exe:
        logger.warning("[OzonEnricher] 未找到 Camoufox 执行文件，跳过买家详情抓取，使用已有底稿")
        return {s: {"sku": s, "status": "no_browser", "images": [], "videos": [], "description": "", "tags": [], "characteristics": []} for s in clean_skus}

    results: dict[str, dict[str, Any]] = {}

    with _LOCK:
        try:
            from camoufox.sync_api import Camoufox
            from camoufox import DefaultAddons

            with Camoufox(
                executable_path=exe,
                headless=False,
                humanize=True,
                ff_version=135,
                i_know_what_im_doing=True,
                locale="ru-RU",
                os="windows",
                window=(1280, 900),
                exclude_addons=[DefaultAddons.UBO],
                firefox_user_prefs=_CAMOUFOX_PREFS,
            ) as browser:
                page = browser.new_page()
                # 访问首个商品以建立会话并完成 Ozon JS 盾解算
                first_sku = clean_skus[0]
                try:
                    page.goto(f"https://www.ozon.ru/product/{first_sku}/", wait_until="commit", timeout=timeout_sec * 1000)
                except Exception as e:
                    logger.debug("[OzonEnricher] 首页面导航超时或等待: %s", e)
                # 等待盾自解
                page.wait_for_timeout(6500)

                for sku in clean_skus:
                    t0 = time.time()
                    js_runner = f"""
                    (async () => {{
                        const sku = '{sku}';
                        const enc1 = encodeURIComponent('/product/' + sku + '/');
                        const headers = {{'Accept': 'application/json', 'x-o3-language': 'zh-Hans'}};
                        let r1, r2, j1 = {{}}, j2 = {{}};
                        try {{
                            r1 = await fetch('/api/entrypoint-api.bx/page/json/v2?url=' + enc1, {{headers}});
                            j1 = await r1.json();
                        }} catch (e) {{}}

                        const enc2 = encodeURIComponent('/product/' + sku + '/?layout_container=pdpPage2column&layout_page_index=2');
                        try {{
                            r2 = await fetch('/api/entrypoint-api.bx/page/json/v2?url=' + enc2, {{headers}});
                            j2 = await r2.json();
                        }} catch (e) {{}}

                        const parser = {_PAGE_PARSE_SCRIPT};
                        const p1 = parser(j1) || {{}};
                        const p2 = parser(j2) || {{}};

                        return JSON.stringify({{
                            sku: sku,
                            st1: r1 ? r1.status : 0,
                            st2: r2 ? r2.status : 0,
                            title: p1.title || p2.title || '',
                            images: (p1.images && p1.images.length) ? p1.images : (p2.images || []),
                            videos: (p1.videos && p1.videos.length) ? p1.videos : (p2.videos || []),
                            description: p2.description || p1.description || '',
                            tags: (p2.tags && p2.tags.length) ? p2.tags : (p1.tags || []),
                            characteristics: (p1.characteristics && p1.characteristics.length) ? p1.characteristics : (p2.characteristics || [])
                        }});
                    }})()
                    """
                    try:
                        raw_json = page.evaluate(js_runner)
                        item_data = json.loads(raw_json)
                        item_data["status"] = "success" if item_data.get("images") or item_data.get("description") else "partial"
                        results[sku] = item_data
                        cost_ms = int((time.time() - t0) * 1000)
                        logger.info(
                            "[OzonEnricher] SKU %s 补全成功 (耗时 %dms): %d 张大图, 描述 %d 字, %d 个标签",
                            sku, cost_ms, len(item_data.get("images", [])),
                            len(item_data.get("description", "")), len(item_data.get("tags", []))
                        )
                    except Exception as exc:
                        logger.warning("[OzonEnricher] SKU %s 抓取失败: %s", sku, exc)
                        results[sku] = {
                            "sku": sku,
                            "status": "failed",
                            "error": str(exc),
                            "images": [],
                            "videos": [],
                            "description": "",
                            "tags": [],
                            "characteristics": [],
                        }
        except Exception as e:
            logger.error("[OzonEnricher] 浏览器上下文启动或运行异常: %s", e)
            for sku in clean_skus:
                if sku not in results:
                    results[sku] = {
                        "sku": sku,
                        "status": "error",
                        "error": str(e),
                        "images": [],
                        "videos": [],
                        "description": "",
                        "tags": [],
                        "characteristics": [],
                    }

    return results
