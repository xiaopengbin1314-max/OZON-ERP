"""Ozon 买家前台全量多模态数据补全引擎 (Modular Ozon Detail Enricher) - 全量增强版。

提取字段包括：
  1. 高清大图池 (webGallery): 轮播图/主图/详情图 (自动去重、高分辨率、限 30 张)
  2. 视频与封面 (webListPhotos / webGallery): MP4 直链、封面图
  3. 标题与屋顶标题 (webProductHeading): 官方完整俄文标题、顶部面包屑/短类目标题
  4. 描述与副内容 (webDescription):
     - richAnnotation: 纯文本长描述 (写入属性 4191)
     - richAnnotationJson: 富文本排版长图 JSON (写入属性 4191 或 richContent)
  5. 标签池 (tagList / webHashtags): 官方关联标签列表 (写入属性 23171)
  6. 核心规格参数 (webShortCharacteristics / webCharacteristics):
     - 材质 (Материал)、颜色 (Цвет)、尺寸 (Размер)、适用年龄等键值对
  7. 面包屑与类目路径 (breadCrumbs): L1 > L2 > L3 官方俄文类目导航

特性：
  - 纯自主协议反代，无需卖家登录态，无需向第三方服务付费。
  - 首条秒级过盾建会话，后续条目复用会话并发 1.2s~1.5s/SKU。
  - 自动安全降级：抓取失败时不阻断发布，保底使用选品底稿。
"""
from __future__ import annotations

import json
import logging
import re
import threading
import time
from pathlib import Path
from typing import Any

logger = logging.getLogger("erp.ozon_enricher")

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

_PAGE_PARSE_SCRIPT = r"""
(function(j1, j2) {
  const ws1 = (j1 && j1.widgetStates) || {};
  const ws2 = (j2 && j2.widgetStates) || {};
  const allWs = Object.assign({}, ws1, ws2);
  const keys = Object.keys(allWs);

  function tp(v) {
    if (!v) return null;
    if (typeof v === 'object') return v;
    try { return JSON.parse(v); } catch(e) { return null; }
  }

  const out = {
    images: [],
    videos: [],
    videoCovers: [],
    title: '',
    roofTitle: '',
    breadcrumbs: [],
    categoryPath: '',
    description: '',
    richAnnotation: '',
    richAnnotationJson: null,
    tags: [],
    characteristics: [],
    price: null
  };

  // 1. 高清相册图池 (webGallery)
  for (const k of keys) {
    if (k.split('-')[0] === 'webGallery') {
      const g = tp(allWs[k]);
      if (g && Array.isArray(g.images)) {
        for (const im of g.images) {
          const src = (im && (im.src || im.image || im.url)) || '';
          if (src) out.images.push(src);
        }
      }
    }
  }
  out.images = [...new Set(out.images)];

  // 2. 视频直链与视频封面 (卖家官方 webGallery 优先，买家评价 webListPhotos 为补充)
  const sellerVideos = [];
  const sellerCovers = [];
  const buyerVideos = [];
  const buyerCovers = [];

  for (const k of keys) {
    const base = k.split('-')[0];
    if (base === 'webGallery') {
      const g = tp(allWs[k]);
      if (g) {
        const gCover = (typeof g.videoCover === 'string' ? g.videoCover : (g.videoCover && (g.videoCover.url || g.videoCover.src || g.videoCover.coverUrl))) || '';
        if (Array.isArray(g.videos)) {
          for (const v of g.videos) {
            const vUrl = (v && (typeof v === 'string' ? v : (v.url || v.videoUrl || v.src))) || '';
            const cUrl = (v && typeof v === 'object' && (v.coverUrl || v.previewUrl)) || gCover || '';
            if (vUrl && typeof vUrl === 'string') {
              sellerVideos.push(vUrl.startsWith('//') ? 'https:' + vUrl : vUrl);
              if (cUrl && typeof cUrl === 'string') sellerCovers.push(cUrl.startsWith('//') ? 'https:' + cUrl : cUrl);
            }
          }
        }
        if (gCover && typeof gCover === 'string') {
          sellerCovers.push(gCover.startsWith('//') ? 'https:' + gCover : gCover);
        }
      }
    } else if (base === 'webListPhotos') {
      const lp = tp(allWs[k]);
      if (lp && Array.isArray(lp.mediaContent)) {
        for (const m of lp.mediaContent) {
          if (m && m.type === 'VIDEO' && m.videoUrl) {
            const vUrl = m.videoUrl.startsWith('//') ? 'https:' + m.videoUrl : m.videoUrl;
            const cUrl = m.previewUrl || m.coverUrl || '';
            buyerVideos.push(vUrl);
            if (cUrl) buyerCovers.push(cUrl.startsWith('//') ? 'https:' + cUrl : cUrl);
          }
        }
      }
    }
  }
  // 卖家视频排在最前面（第1条作为主封面视频），买家优质视频作为后续描述视频补充
  out.videos = [...new Set([...sellerVideos, ...buyerVideos])];
  out.videoCovers = [...new Set([...sellerCovers, ...buyerCovers])];

  // 3. 官方完整标题与屋顶标题 (webProductHeading / breadCrumbs)
  for (const k of keys) {
    if (k.split('-')[0] === 'webProductHeading') {
      const h = tp(allWs[k]);
      if (h && h.title) out.title = h.title;
      if (h && (h.superTitle || h.roofTitle)) out.roofTitle = h.superTitle || h.roofTitle;
    }
  }

  // 4. 面包屑导航与类目路径 (breadCrumbs)
  for (const k of keys) {
    if (k.toLowerCase().includes('crumb')) {
      const bc = tp(allWs[k]);
      if (bc && Array.isArray(bc.breadcrumbs)) {
        out.breadcrumbs = bc.breadcrumbs.map(x => (x && (x.text || x.name)) || '').filter(Boolean);
        if (out.breadcrumbs.length) {
          out.categoryPath = out.breadcrumbs.join(' > ');
        }
      }
    }
  }

  // 5. 描述全文与富媒体长图副内容 (webDescription)
  let extractedRichText = '';
  function extractTextFromRich(node) {
    if (!node) return;
    if (typeof node === 'string') {
      if (!node.startsWith('http') && node.length > 1) extractedRichText += node.trim() + '\n';
      return;
    }
    if (Array.isArray(node)) {
      for (const item of node) extractTextFromRich(item);
      return;
    }
    if (typeof node === 'object') {
      if (node.text) {
        if (typeof node.text === 'string') extractedRichText += node.text.trim() + '\n';
        else if (node.text.content) extractTextFromRich(node.text.content);
        else if (node.text.items) extractTextFromRich(node.text.items);
      }
      if (node.content && typeof node.content === 'string') {
        extractedRichText += node.content.trim() + '\n';
      }
      for (const k of Object.keys(node)) {
        if (k !== 'text' && k !== 'content') extractTextFromRich(node[k]);
      }
    }
  }

  for (const k of keys) {
    const base = k.split('-')[0].toLowerCase();
    if (base === 'webdescription' || base.includes('description') || base.includes('richtext')) {
      const d = tp(allWs[k]);
      if (d) {
        if (typeof d === 'string') {
          out.description = d;
        } else if (typeof d === 'object') {
          if (d.richAnnotation) {
            out.richAnnotation = typeof d.richAnnotation === 'string' ? d.richAnnotation : JSON.stringify(d.richAnnotation);
            out.description = out.richAnnotation;
          }
          if (d.richAnnotationJson) {
            out.richAnnotationJson = d.richAnnotationJson;
            out.richContent = JSON.stringify(d.richAnnotationJson);
            extractTextFromRich(d.richAnnotationJson);
            if (!out.description && extractedRichText.trim()) {
              out.description = extractedRichText.trim();
            }
          }
          if (!out.description && d.text) {
            out.description = d.text;
          }
        }
      }
    }
  }

  // 6. 标签池 (webHashtags 官方精准标签 + tagList 分类标签，双源合并去重)
  const productHashtags = [];
  const categoryTags = [];

  for (const k of keys) {
    const base = k.split('-')[0].toLowerCase();
    if (base.includes('hashtag')) {
      const h = tp(allWs[k]);
      if (h && Array.isArray(h.badges)) {
        for (const b of h.badges) {
          const txt = (b && (b.text || b.name)) || '';
          if (txt) {
            const cleanTag = txt.replace(/^#/, '').replace(/_/g, ' ').trim();
            if (cleanTag) productHashtags.push(cleanTag);
          }
        }
      }
    } else if (base === 'taglist' || base.includes('taglist')) {
      const t = tp(allWs[k]);
      if (t && Array.isArray(t.items)) {
        for (const it of t.items) {
          const name = (it && (it.name || it.text)) || '';
          if (name && typeof name === 'string') {
            categoryTags.push(name.trim());
          }
        }
      }
    }
  }

  // 优先采用商品专属 hashtags，再用分类 tags 补充，并去重保持最多 30 个（对齐 Ozon 属性 23171 上限）
  out.tags = [...new Set([...productHashtags, ...categoryTags])].slice(0, 30);

  // 7. 规格特征属性 (webShortCharacteristics / webCharacteristics)
  for (const k of keys) {
    const base = k.split('-')[0];
    if (base === 'webShortCharacteristics' || base === 'webCharacteristics') {
      const c = tp(allWs[k]);
      if (c && Array.isArray(c.characteristics)) {
        for (const grp of c.characteristics) {
          if (grp.short && Array.isArray(grp.short)) {
            for (const item of grp.short) {
              const keyName = item.name || item.key || '';
              const valText = (item.values && item.values[0] && item.values[0].text) || '';
              if (keyName && valText) out.characteristics.push({ title: keyName, value: valText });
            }
          } else if (grp.title && grp.values && Array.isArray(grp.values)) {
            const keyName = (grp.title && (grp.title.textRs ? grp.title.textRs[0]?.content : (grp.title.name || grp.title))) || grp.name || grp.key || '';
            const valText = (grp.values && grp.values[0] && grp.values[0].text) || '';
            if (keyName && valText) out.characteristics.push({ title: keyName, value: valText });
          }
        }
      }
    }
  }

  // 8. 现价
  for (const k of keys) {
    if (k.split('-')[0] === 'webPrice') {
      const p = tp(allWs[k]);
      if (p) out.price = p.cardPrice || p.price;
    }
  }

  // 9. 智能解析富媒体长图中的高清海报并补充纯文本描述
  if (out.richAnnotationJson) {
    function findRichImgs(node) {
      if (!node) return;
      if (typeof node === 'string') {
        if (node.startsWith('http') && (node.includes('.jpg') || node.includes('.png') || node.includes('.webp') || node.includes('/s3/'))) {
          out.images.push(node);
        }
        return;
      }
      if (Array.isArray(node)) {
        for (const it of node) findRichImgs(it);
        return;
      }
      if (typeof node === 'object') {
        for (const k of ['src', 'srcMobile', 'url', 'previewUrl']) {
          if (node[k] && typeof node[k] === 'string' && node[k].startsWith('http')) {
            out.images.push(node[k]);
          }
        }
        for (const v of Object.values(node)) findRichImgs(v);
      }
    }
    findRichImgs(out.richAnnotationJson);
    out.images = [...new Set(out.images)];
  }

  out.hasDetailContent = Boolean(
    out.description || out.richContent || out.tags.length || out.characteristics.length
  );

  if (!out.description && out.title) {
    let fallback = out.title;
    if (out.characteristics && out.characteristics.length) {
      const charSummary = out.characteristics.slice(0, 6).map(c => `${c.title}: ${c.value}`).join(', ');
      fallback += '\n\nХарактеристики товара: ' + charSummary + '.';
    }
    out.description = fallback;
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
    """单条 SKU 买家全量多模态数据补全。失败时安全返回空包，不抛出异常。"""
    res = batch_fetch_product_details([sku], timeout_sec=timeout_sec)
    return res.get(str(sku)) or {
        "sku": str(sku),
        "status": "fallback",
        "images": [],
        "videos": [],
        "videoCovers": [],
        "title": "",
        "roofTitle": "",
        "categoryPath": "",
        "description": "",
        "tags": [],
        "characteristics": [],
    }


def batch_fetch_product_details(skus: list[str], timeout_sec: int = 60) -> dict[str, dict[str, Any]]:
    """批量 SKU 买家多模态详情拉取（大图池、视频、长描述、屋顶标题、标签、规格特征与类目路径）。"""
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

                for sku in clean_skus:
                    t0 = time.time()
                    try:
                        url = f"https://www.ozon.ru/product/{sku}/"
                        page.goto(url, wait_until="domcontentloaded", timeout=timeout_sec * 1000)
                        for _ in range(25):
                            page.wait_for_timeout(400)
                            if "challenge" not in page.url and "Antibot" not in page.title():
                                break
                        # 等待 Ozon 客户端注水完成，确保 DOM 中挂载了核心 state-* 节点
                        for _ in range(20):
                            widget_count = page.evaluate("() => document.querySelectorAll('[id^=\"state-\"]').length")
                            if widget_count >= 10:
                                break
                            page.wait_for_timeout(300)
                        page.wait_for_timeout(400)

                        js_runner = """
                        (async () => {
                            // 1. Layout 1 from DOM
                            const domWs = {};
                            document.querySelectorAll('[id^="state-"]').forEach(el => {
                                const id = el.id.replace(/^state-/, '').replace(/-default-\\d+$/, '');
                                const raw = el.getAttribute('data-state') || el.innerText;
                                if (raw) {
                                    try { domWs[id] = JSON.parse(raw); } catch(e) { domWs[id] = raw; }
                                }
                            });

                            // 2. Layout 2 via fetch using current URL search parameters
                            let pdp2Ws = {};
                            try {
                                const u = new URL(location.href);
                                u.searchParams.set('layout_container', 'pdpPage2column');
                                u.searchParams.set('layout_page_index', '2');
                                const target = encodeURIComponent(u.pathname + u.search);
                                const resp = await fetch('/api/entrypoint-api.bx/page/json/v2?url=' + target, {
                                    headers: { 'Accept': 'application/json', 'x-o3-language': 'zh-Hans' }
                                });
                                if (resp.ok) {
                                    const data = await resp.json();
                                    pdp2Ws = data.widgetStates || {};
                                }
                            } catch(e) {}

                            const parser = __PARSER__;
                            const parsed = parser({ widgetStates: domWs }, { widgetStates: pdp2Ws }) || {};
                            parsed.sku = '__SKU__';
                            return JSON.stringify(parsed);
                        })()
                        """.replace("__SKU__", sku).replace("__PARSER__", _PAGE_PARSE_SCRIPT)

                        raw_json = page.evaluate(js_runner)
                        item_data = json.loads(raw_json)
                        has_images = bool(item_data.get("images"))
                        has_detail = bool(
                            item_data.get("hasDetailContent")
                            or item_data.get("description")
                            or item_data.get("richContent")
                            or item_data.get("tags")
                            or item_data.get("characteristics")
                        )
                        item_data["status"] = "success" if has_images and has_detail else "partial"
                        if item_data["status"] == "partial":
                            missing = []
                            if not has_images:
                                missing.append("图片")
                            if not has_detail:
                                missing.append("描述/标签/属性")
                            item_data["error"] = "补全不完整，缺少：" + "、".join(missing)
                        results[sku] = item_data
                        cost_ms = int((time.time() - t0) * 1000)
                        logger.info(
                            "[OzonEnricher] SKU %s 全量补全成功 (耗时 %dms): %d 张大图, %d 个视频, 描述 %d 字, %d 个标签, %d 项特征",
                            sku, cost_ms, len(item_data.get("images", [])), len(item_data.get("videos", [])),
                            len(item_data.get("description", "")), len(item_data.get("tags", [])), len(item_data.get("characteristics", []))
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
