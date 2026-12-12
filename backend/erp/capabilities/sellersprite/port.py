"""卖家精灵技能（sellersprite）：竞品 ASIN / 关键词 / 以图搜品。

通道优先级（`channel` 配置决定）：
1. `api`  → 官方 REST（Key 到位后启用）
2. `mcp`  → MCP Server（stdio / http）
3. `csv`  → 本地 CSV 兜底（Key 到位前也能跑通端到端链路）

三种通道共享同一组方法签名，调用方（listing 模块 / UI）只认 Port。
"""
from __future__ import annotations

import csv
import io
import time
from pathlib import Path
from typing import Any

from ...core.config import DATA_DIR
from ..contracts import CapabilityDescriptor, CapabilityError, CapabilityHealth
from . import config as sprite_config
from .client import SellerSpriteMcpClient, SellerSpriteRestClient

CSV_DIR = DATA_DIR / "sellersprite"


class SellerSpritePort:
    """卖家精灵能力实现：竞品信息 + 关键词 + 以图搜品。"""

    descriptor = CapabilityDescriptor(
        key="sellersprite",
        name="卖家精灵竞品情报技能",
        category="外部数据源",
        version="1.0.0",
        description=(
            "按竞品 ASIN 拉取标题、价格、评分、BSR、评论数与关键词池，"
            "支持以图搜品反查 ASIN；为 Listing 标题/五点/长描述/关键词提供事实来源。"
        ),
        channels=("API", "MCP", "CSV"),
        upstream=(),
        downstream=("copy_generation", "listing"),
        inputs=(
            "asin（竞品 ASIN）",
            "marketplace（US / UK / DE …）",
            "image_url（以图搜品时的图片地址）",
        ),
        outputs=(
            "竞品快照（标题、品牌、价格、评分、评论数、BSR、类目）",
            "关键词列表（词、搜索量、竞争度、转化）",
            "以图搜品的候选 ASIN 列表",
        ),
        meta={
            "channels": {
                "api": "官方 REST API（base_url + api_key）",
                "mcp": "MCP Server（stdio command 或 http url）",
                "csv": f"本地 CSV 兜底，目录 {CSV_DIR}",
            },
            "config_source": "backend/data/sellersprite.json（Key 加密存储）",
        },
    )

    # ---------- 通道选择 ----------
    def _use_client(self, config: dict[str, Any]) -> Any:
        channel = (config.get("channel") or "api").lower()
        if channel == "mcp":
            return SellerSpriteMcpClient(config.get("mcp") or {})
        if channel == "api":
            api = config.get("api") or {}
            return SellerSpriteRestClient(
                api.get("base_url") or "",
                api.get("api_key") or "",
                api.get("timeout_seconds") or 30,
            )
        return None  # csv 通道

    # ---------- 健康探测 ----------
    def probe(self) -> CapabilityHealth:
        config = sprite_config.load_config(with_secrets=True)
        if not config.get("enabled"):
            return CapabilityHealth(
                state="unconfigured",
                detail="卖家精灵能力未启用（系统设置 → 技能配置）",
            )

        channel = (config.get("channel") or "api").lower()

        if channel == "csv":
            ready = CSV_DIR.exists() and any(CSV_DIR.glob("*.csv"))
            if not ready:
                return CapabilityHealth(
                    state="unconfigured", detail=f"CSV 通道未就绪：请把竞品 CSV 放入 {CSV_DIR}"
                )
            return CapabilityHealth(state="ready", detail=f"CSV 通道可用（{CSV_DIR}）")

        if channel == "api":
            api = config.get("api") or {}
            if not api.get("api_key") or not api.get("base_url"):
                return CapabilityHealth(
                    state="unconfigured", detail="卖家精灵 API Key / base_url 未配置"
                )
        else:
            mcp = config.get("mcp") or {}
            if not (mcp.get("url") or mcp.get("command")):
                return CapabilityHealth(
                    state="unconfigured", detail="卖家精灵 MCP 地址 / 启动命令未配置"
                )

        client = self._use_client(config)
        started = time.time()
        try:
            ok, detail, elapsed = client.ping()
        except CapabilityError as exc:
            return CapabilityHealth(state="degraded", detail=str(exc), latency_ms=int((time.time() - started) * 1000))
        if ok:
            return CapabilityHealth(state="ready", detail=detail, latency_ms=elapsed)
        # 有配置但连不通：进 degraded，让看板暴露问题而不是假装健康
        return CapabilityHealth(state="degraded", detail=detail, latency_ms=int((time.time() - started) * 1000))

    # ---------- 调用 ----------
    def fetch_competitor(self, asin: str, marketplace: str = "US") -> dict[str, Any]:
        asin = (asin or "").strip()
        if not asin:
            raise CapabilityError("ASIN 不能为空", kind="invalid_request")
        config = sprite_config.load_config(with_secrets=True)
        self._ensure_enabled(config)
        client = self._use_client(config)
        if client is None:
            return self._csv_competitor(asin, marketplace)
        try:
            result = client.fetch_competitor(asin, marketplace)
        except CapabilityError:
            raise
        except Exception as exc:  # noqa: BLE001 - 统一翻译成能力错误
            raise CapabilityError(f"拉取竞品失败: {exc}", kind="upstream_error") from exc
        return {**result, "channel": (config.get("channel") or "api").lower(), "fetched_at": _now()}

    def fetch_keywords(self, asin: str, marketplace: str = "US") -> list[dict[str, Any]]:
        asin = (asin or "").strip()
        if not asin:
            raise CapabilityError("ASIN 不能为空", kind="invalid_request")
        config = sprite_config.load_config(with_secrets=True)
        self._ensure_enabled(config)
        client = self._use_client(config)
        if client is None:
            return self._csv_keywords(asin)
        try:
            return list(client.fetch_keywords(asin, marketplace) or [])
        except CapabilityError:
            raise
        except Exception as exc:  # noqa: BLE001
            raise CapabilityError(f"拉取关键词失败: {exc}", kind="upstream_error") from exc

    def fetch_reverse_asin(self, image_url: str, marketplace: str = "US") -> list[dict[str, Any]]:
        image_url = (image_url or "").strip()
        if not image_url:
            raise CapabilityError("图片地址不能为空", kind="invalid_request")
        config = sprite_config.load_config(with_secrets=True)
        self._ensure_enabled(config)
        client = self._use_client(config)
        if client is None:
            raise CapabilityError("CSV 通道不支持以图搜品，请配置 API 或 MCP", kind="unconfigured")
        try:
            return list(client.fetch_reverse_asin(image_url, marketplace) or [])
        except CapabilityError:
            raise
        except Exception as exc:  # noqa: BLE001
            raise CapabilityError(f"以图搜品失败: {exc}", kind="upstream_error") from exc

    # ---------- CSV 兜底 ----------
    @staticmethod
    def _ensure_enabled(config: dict[str, Any]) -> None:
        if not config.get("enabled"):
            raise CapabilityError(
                "卖家精灵能力未启用，请在系统设置 → 技能配置里开启", kind="unconfigured"
            )

    def _csv_competitor(self, asin: str, marketplace: str) -> dict[str, Any]:
        """从 CSV 里找一行竞品数据；找不到时报明确错误。"""
        for path in sorted(CSV_DIR.glob("*.csv")):
            for row in _read_csv(path):
                if (row.get("asin") or "").strip().upper() == asin.upper():
                    return {
                        "asin": asin,
                        "marketplace": marketplace,
                        "channel": "csv",
                        "source_file": path.name,
                        "raw": row,
                        "fetched_at": _now(),
                    }
        raise CapabilityError(
            f"CSV 通道未找到 ASIN {asin}（目录 {CSV_DIR}）", kind="not_found"
        )

    def _csv_keywords(self, asin: str) -> list[dict[str, Any]]:
        for path in sorted(CSV_DIR.glob("*.csv")):
            rows = [
                row for row in _read_csv(path)
                if (row.get("asin") or "").strip().upper() == asin.upper()
            ]
            if rows:
                return [
                    {
                        "keyword": row.get("keyword", ""),
                        "search_volume": row.get("search_volume", ""),
                        "competition": row.get("competition", ""),
                        "conversion": row.get("conversion", ""),
                    }
                    for row in rows if row.get("keyword")
                ]
        raise CapabilityError(f"CSV 通道未找到 ASIN {asin} 的关键词", kind="not_found")


def _read_csv(path: Path) -> list[dict[str, str]]:
    """宽容读取：自动兼容 UTF-8 BOM 与 GBK。"""
    for encoding in ("utf-8-sig", "gbk"):
        try:
            text = path.read_text(encoding=encoding)
            break
        except (UnicodeDecodeError, OSError):
            continue
    else:
        return []
    return list(csv.DictReader(io.StringIO(text)))


def _now() -> str:
    return time.strftime("%Y-%m-%d %H:%M:%S")


sellersprite_port = SellerSpritePort();
