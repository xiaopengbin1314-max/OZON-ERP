"""能力层（生图 / 文案 / 卖家精灵）契约与注册表测试。"""
from __future__ import annotations

import sys
from pathlib import Path

BACKEND_DIR = Path(__file__).resolve().parents[1]
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

import pytest  # noqa: E402

from erp.capabilities.bootstrap import bootstrap_capabilities  # noqa: E402
from erp.capabilities.contracts import (  # noqa: E402
    CapabilityDescriptor,
    CapabilityError,
    CapabilityHealth,
    CapabilityNotFound,
)
from erp.capabilities.registry import (  # noqa: E402
    capability_catalog,
    capability_summary,
    get_capabilities,
    get_capability,
    probe_capability,
    register_capability,
    reset_registry,
)

EXPECTED_KEYS = (
    "content_ai_image_set",
    "content_batch_attributes",
    "content_batch_image_render",
    "content_batch_video",
    "copy_generation",
    "image_generation",
    "image_process",
    "ozon_payload_preflight",
    "pricing_calculate",
    "sellersprite",
)


@pytest.fixture(autouse=True)
def _clean_registry():
    """每个用例前后都还原成内置能力集，避免相互污染。"""
    reset_registry()
    bootstrap_capabilities()
    yield
    reset_registry()
    bootstrap_capabilities()


def test_bootstrap_registers_builtin_capabilities():
    # bootstrap 返回注册顺序（声明顺序），catalog 按 key 排序，两者不同属预期
    assert set(bootstrap_capabilities()) == set(EXPECTED_KEYS)


def test_capability_descriptor_contract_complete():
    for key in EXPECTED_KEYS:
        port = get_capability(key)
        d = port.descriptor
        assert isinstance(d, CapabilityDescriptor)
        assert d.key == key and d.name and d.category and d.version
        assert d.description
        assert d.channels, f"{key} 必须声明至少一个通道"


def test_catalog_exposes_real_health_probe():
    """健康状态必须来自 probe，取值受限于四态。"""
    items = capability_catalog(probe=True)
    assert [i["key"] for i in items] == list(EXPECTED_KEYS)
    for item in items:
        health = item["health"]
        assert health["state"] in {"ready", "degraded", "unconfigured", "unavailable"}
        assert health["checked_at"], "探测结果必须带时间戳"


def test_capability_summary_counts_match_catalog():
    items = capability_catalog(probe=True)
    summary = capability_summary(items)
    assert summary["total"] == len(items)
    assert sum(summary["counts"].values()) == len(items)
    assert summary["unconfigured"] == summary["counts"].get("unconfigured", 0)


def test_duplicate_registration_is_rejected():
    port = get_capability("copy_generation")
    with pytest.raises(ValueError, match="重复注册"):
        register_capability(port)


def test_unknown_capability_raises_not_found():
    with pytest.raises(CapabilityNotFound):
        get_capability("not_a_real_capability")


def test_probe_exception_degrades_without_crashing():
    """探测抛异常时降级为 unavailable，看板不得整体崩掉。"""
    class Broken:
        descriptor = CapabilityDescriptor(
            key="broken_probe", name="坏探测", category="测试", version="0.0.1", description="仅测试"
        )

        def probe(self):
            raise RuntimeError("模拟探测失败")

    health = probe_capability(Broken())
    assert health.state == "unavailable"
    assert "模拟探测失败" in health.detail


def test_sellersprite_unconfigured_by_default():
    """未启用时必须是 unconfigured，不能假装 ready。"""
    port = get_capability("sellersprite")
    assert port.probe().state in {"unconfigured", "degraded"}


def test_sellersprite_rejects_blank_asin():
    port = get_capability("sellersprite")
    with pytest.raises(CapabilityError):
        port.fetch_competitor("")


def test_copy_generation_rejects_unknown_kind():
    port = get_capability("copy_generation")
    with pytest.raises(CapabilityError) as exc:
        port.generate("not_a_kind", "商品信息")
    assert exc.value.kind == "invalid_request"


def test_image_generation_prompt_required():
    """空 prompt 必须被上游拦住（保持既有 media 行为）。"""
    port = get_capability("image_generation")
    from erp.modules.media.ai_image import AIImageError

    with pytest.raises(CapabilityError):
        port.generate(None, "")
    assert AIImageError is not None


# ---------------------------------------------------------------------------
# /api/v1/capabilities 发现契约（架构规划 Phase 1 验收第 1 条）
# ---------------------------------------------------------------------------


def test_v1_capabilities_exposes_real_health_not_static_claims():
    """v1 发现清单必须带真实能力与健康状态，供外部编排判断。"""
    from erp.main import list_api_capabilities

    payload = list_api_capabilities()
    assert payload["api_version"] == "v1"
    # 模块清单保持向后兼容
    assert payload["modules"]
    # 新增的能力真相
    assert "capabilities" in payload, "v1 清单必须暴露真实能力，否则调用方只能猜"
    assert "capability_summary" in payload
    keys = [c["key"] for c in payload["capabilities"]]
    assert set(EXPECTED_KEYS) <= set(keys)
    for cap in payload["capabilities"]:
        health = cap["health"]
        assert health["state"] in {"ready", "degraded", "unconfigured", "unavailable"}
        assert health["checked_at"]


def test_v1_capabilities_summary_matches_capability_list():
    """汇总数字必须与逐项状态一致，不能出现对不上的看板。"""
    from erp.main import list_api_capabilities

    payload = list_api_capabilities()
    summary = payload["capability_summary"]
    caps = payload["capabilities"]
    assert summary["total"] == len(caps)
    for state in ("ready", "degraded", "unconfigured", "unavailable"):
        actual = sum(1 for c in caps if c["health"]["state"] == state)
        assert summary[state] == actual, f"{state} 统计与逐项不一致"


def test_v1_capabilities_probe_false_skips_health_probe(monkeypatch):
    """?probe=false 只取静态元数据，不得触发下游探测。"""
    from erp.capabilities import registry as registry_module
    from erp.main import list_api_capabilities

    calls: list[str] = []

    def _boom(port):
        calls.append(port.descriptor.key)
        raise AssertionError("probe=false 时不应执行健康探测")

    monkeypatch.setattr(registry_module, "probe_capability", _boom)
    payload = list_api_capabilities(probe=False)
    assert calls == []
    assert payload["capabilities"], "仍需返回静态能力元数据"
    for cap in payload["capabilities"]:
        assert "health" not in cap


# ---------------------------------------------------------------------------
# 引擎状态必须可验证（架构规划 Phase 1 验收第 1 条 / AGENTS.md）
# ---------------------------------------------------------------------------


def test_engine_status_is_evidence_based_not_hardcoded_running():
    """引擎状态不得一律 running；未接入的必须如实标 not_implemented。"""
    from erp.modules.system.service import get_system_capabilities

    payload = get_system_capabilities()
    engines = payload["engines"]
    assert engines
    allowed = {"verified", "not_implemented"}
    for engine in engines:
        assert engine["status"] in allowed, (
            f"{engine['key']} 状态 {engine['status']!r} 不是可验证取值，"
            "禁止以静态描述推断为运行正常"
        )
        assert engine.get("evidence"), f"{engine['key']} 必须给出判定依据"


def test_unregistered_dependency_reports_not_implemented(monkeypatch):
    """依赖模块不在册时，引擎必须降级为 not_implemented 而非谎报运行。"""
    from erp.modules.system import service as system_service

    monkeypatch.setattr(
        system_service,
        "_ENGINE_EVIDENCE",
        {"ozon_enricher": ("module:no_such_module", "测试用")},
    )
    status, evidence = system_service._resolve_engine_status(
        "ozon_enricher", poller_active=False
    )
    assert status == "not_implemented"
    assert "no_such_module" in evidence


def test_stock_daemon_follows_real_thread_state(monkeypatch):
    """守护线程状态必须跟随真实线程，不能恒为运行中。"""
    from erp.modules.system import service as system_service

    monkeypatch.setattr(system_service, "_check_daemon_thread_active", lambda: False)
    payload = system_service.get_system_capabilities()
    daemon = next(e for e in payload["engines"] if e["key"] == "stock_daemon")
    assert daemon["status"] == "not_implemented"
    assert daemon["active_thread"] is False

    monkeypatch.setattr(system_service, "_check_daemon_thread_active", lambda: True)
    payload = system_service.get_system_capabilities()
    daemon = next(e for e in payload["engines"] if e["key"] == "stock_daemon")
    assert daemon["status"] == "verified"
    assert daemon["active_thread"] is True


def test_engine_metrics_drop_unverifiable_numbers():
    """「99.99% 自愈」这类不可复现指标不得出现在看板上。"""
    from erp.modules.system.service import _strip_unverified_metrics

    cleaned = _strip_unverified_metrics(
        {"key": "x", "metrics": {"daemonReliability": "99.99% 线程防崩自愈", "mode": "异步守护"}}
    )
    assert "daemonReliability" not in cleaned["metrics"]
    assert cleaned["metrics"]["mode"] == "异步守护"


# ---------------------------------------------------------------------------
# 规划点名要求覆盖的能力（Phase 1：pricing_calculate / ozon_payload_preflight）
# ---------------------------------------------------------------------------


def test_plan_required_capabilities_are_registered():
    """规划第 Phase 1 节点名要求的核心能力必须在册，未接入的不得假装实现。"""
    keys = {port.descriptor.key for port in get_capabilities()}
    for required in ("pricing_calculate", "ozon_payload_preflight"):
        assert required in keys, f"规划要求覆盖的能力 {required} 未注册"


def test_pricing_capability_probe_reflects_database_outage(monkeypatch):
    """数据库断开时定价能力必须降级，而不是仍然显示就绪。"""
    from erp.core import database as core_database

    def _boom(*args, **kwargs):
        raise RuntimeError("模拟数据库断开")

    monkeypatch.setattr(core_database, "ping", _boom)
    health = get_capability("pricing_calculate").probe()
    assert health.state == "unavailable"
    assert "模拟数据库断开" in health.detail


def test_payload_preflight_probe_reflects_empty_category_library(monkeypatch):
    """类目库为空时预检必须标 degraded 并说明会跳过校验。"""
    from erp.modules.category import service as category_service

    monkeypatch.setattr(category_service, "category_count", lambda session: 0)
    health = get_capability("ozon_payload_preflight").probe()
    assert health.state == "degraded"
    assert "类目库为空" in health.detail


def test_payload_preflight_probe_ready_when_categories_exist(monkeypatch):
    from erp.modules.category import service as category_service

    monkeypatch.setattr(category_service, "category_count", lambda session: 1234)
    health = get_capability("ozon_payload_preflight").probe()
    assert health.state == "ready"
    assert "1234" in health.detail


def test_pricing_calculate_delegates_to_module_service(db_session):
    """能力调用必须复用业务实现，而不是另写一套公式。"""
    port = get_capability("pricing_calculate")
    result = port.calculate_price(db_session, cost_cny=100.0, weight_g=500.0)
    assert isinstance(result, dict)
    assert result, "定价能力应返回真实计算结果"

    from erp.modules.pricing import service as pricing_service

    expected = pricing_service.calculate_price(db_session, cost_cny=100.0, weight_g=500.0)
    assert result == expected, "能力层不得复制定价逻辑，必须与业务实现一致"


def test_payload_preflight_rejects_missing_category_ids():
    """缺类目 ID 时预检必须给出确定错误，而不是放行。"""
    port = get_capability("ozon_payload_preflight")
    verdict = port.preflight({"typeId": 1}, [])
    assert verdict["valid"] is False
    assert any("descriptionCategoryId" in e for e in verdict["errors"])


# ---------------------------------------------------------------------------
# image_process：本地确定性后处理（Phase 1 点名的 image_process）
# ---------------------------------------------------------------------------


def test_image_process_probe_reflects_database_outage(monkeypatch):
    """数据库不可达时无法读模板，必须降级而不是显示就绪。"""
    from erp.core import database as core_database

    def _boom(*args, **kwargs):
        raise RuntimeError("模拟数据库断开")

    monkeypatch.setattr(core_database, "ping", _boom)
    health = get_capability("image_process").probe()
    assert health.state == "degraded"
    assert "模拟数据库断开" in health.detail


def test_image_process_probe_unavailable_without_pillow(monkeypatch):
    """Pillow 不可用时该能力整体不可用。"""
    import builtins

    real_import = builtins.__import__

    def _fake_import(name, *args, **kwargs):
        if name == "PIL" or name.startswith("PIL."):
            raise ImportError("模拟缺少 Pillow")
        return real_import(name, *args, **kwargs)

    monkeypatch.setattr(builtins, "__import__", _fake_import)
    health = get_capability("image_process").probe()
    assert health.state == "unavailable"
    assert "Pillow" in health.detail


def test_image_process_actually_transforms_a_real_image():
    """必须真的处理出图片，而不是只返回成功标记。"""
    import io

    from PIL import Image

    port = get_capability("image_process")
    src = Image.new("RGB", (400, 300), (120, 30, 200))
    buf = io.BytesIO()
    src.save(buf, format="PNG")

    out = port.process(buf.getvalue(), {"outputFormat": "webp", "quality": 80})
    assert isinstance(out, bytes) and out, "应返回处理后的图片字节"
    result = Image.open(io.BytesIO(out))
    result.load()
    assert result.format == "WEBP", "应按 outputFormat 输出 webp"


def test_image_process_accepts_both_quality_conventions():
    """quality 既可能是 0~1 小数也可能是 0~100 百分数，两者都必须可用。

    回归防护：曾出现 `quality: 80` 被当作 0.8 再乘 100 得到 8000，
    导致 Pillow 抛 `invalid configuration`、整条图片处理链路失败，
    而报错完全没提 quality，极难定位。
    """
    import io

    from PIL import Image

    port = get_capability("image_process")
    src = Image.new("RGB", (400, 300), (120, 30, 200))
    buf = io.BytesIO()
    src.save(buf, format="PNG")
    payload = buf.getvalue()

    as_percent = port.process(payload, {"outputFormat": "webp", "quality": 80})
    as_fraction = port.process(payload, {"outputFormat": "webp", "quality": 0.8})
    assert as_percent, "百分数写法必须可用"
    assert as_fraction, "小数写法必须可用"
    assert as_percent == as_fraction, "两种写法应等价"

    for out in (as_percent, as_fraction):
        Image.open(io.BytesIO(out)).load()


def test_image_process_quality_edges_do_not_raise():
    """quality 取 0 / 100 / 非法值时不得让整条链路崩掉。"""
    import io

    from PIL import Image

    port = get_capability("image_process")
    buf = io.BytesIO()
    Image.new("RGB", (80, 60), (5, 5, 5)).save(buf, format="PNG")
    payload = buf.getvalue()

    for value in (0, 100, 1, -5, "bad"):
        out = port.process(payload, {"outputFormat": "webp", "quality": value})
        assert out, f"quality={value!r} 应仍能产出图片"
        Image.open(io.BytesIO(out)).load()


def test_image_process_delegates_to_module_engine(db_session):
    """能力层不得自写图像逻辑，必须与业务实现逐字节一致。"""
    import io

    from PIL import Image
    from erp.modules.media import image_engine
    from erp.modules.media.image_engine import process_image_bytes

    port = get_capability("image_process")
    src = Image.new("RGB", (120, 90), (10, 200, 30))
    buf = io.BytesIO()
    src.save(buf, format="PNG")
    payload = buf.getvalue()
    config = {"enableZoom": True, "zoomScale": 1.2, "outputFormat": "webp"}

    assert port.process(payload, config) == process_image_bytes(payload, config)
    assert image_engine.ImageEngineError is not None


def test_image_process_rejects_empty_input():
    """空输入必须被拦住，不能静默返回空结果。"""
    from erp.capabilities.contracts import CapabilityError

    port = get_capability("image_process")
    with pytest.raises(CapabilityError) as exc:
        port.process(b"", {})
    assert exc.value.kind == "invalid_request"


def test_image_process_and_generation_are_distinct():
    """生成（依赖外部 API）与处理（纯本地）失败模式不同，必须分开注册。"""
    gen = get_capability("image_generation")
    proc = get_capability("image_process")
    assert gen.descriptor.key != proc.descriptor.key
    assert gen.descriptor.version and proc.descriptor.version
    assert gen.descriptor.meta.get("provider"), "生图应说明外部 provider"
    assert proc.descriptor.meta.get("deterministic"), "处理应声明为本地确定性"
