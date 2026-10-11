"""系统微内核与核心引擎看板接口测试。"""
from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from erp.main import app

EXPECTED_ENGINES = {
    "ozon_enricher",
    "payload_assembly",
    "image_engine",
    "quota_allocator",
    "stock_daemon",
    "category_matcher",
    "pricing_engine",
    "selection_connector",
}


def test_system_capabilities_endpoint():
    client = TestClient(app)
    response = client.get("/api/system/capabilities")
    assert response.status_code == 200
    data = response.json()

    # 1. 验证微内核状态指标
    microkernel = data.get("microkernel")
    assert microkernel is not None
    assert microkernel["status"] in {"healthy", "degraded"}
    assert microkernel["registered_engines_count"] == 8
    assert "version" in microkernel
    assert "architecture" in microkernel

    # 2. 验证 8 大核心引擎
    engines = data.get("engines")
    assert isinstance(engines, list)
    assert len(engines) == 8
    engine_keys = {e["key"] for e in engines}
    assert engine_keys == EXPECTED_ENGINES

    for engine in engines:
        assert engine["key"] in EXPECTED_ENGINES
        assert engine["name"]
        assert engine["category"]
        # 状态必须来自可验证证据（架构规划 Phase 1 验收第 1 条）：
        # 不允许再出现「一律 running」或静态推断的运行中。
        assert engine["status"] in {"verified", "not_implemented"}
        assert engine.get("evidence"), f"{engine['key']} 缺少状态判定依据"
        assert engine["description"]
        assert isinstance(engine["triggerChannels"], list)
        assert len(engine["triggerChannels"]) >= 1

        # 检查输入输出契约
        io_summary = engine["inputOutputSummary"]
        assert "inputs" in io_summary and isinstance(io_summary["inputs"], list)
        assert "outputs" in io_summary and isinstance(io_summary["outputs"], list)
        assert "protocols" in io_summary and isinstance(io_summary["protocols"], list)

        # 检查链路关联
        linkage = engine["linkageChain"]
        assert "upstream" in linkage and isinstance(linkage["upstream"], list)
        assert "downstream" in linkage and isinstance(linkage["downstream"], list)

        # 检查核心特性
        assert "features" in engine and isinstance(engine["features"], list)

    # 3. 验证业务联动拓扑
    topology = data.get("topology")
    assert topology is not None
    assert "stages" in topology and len(topology["stages"]) >= 5
    assert "flow" in topology and len(topology["flow"]) >= 7

    # 4. 验证扩展规范
    extension_spec = data.get("extension_spec")
    assert extension_spec is not None
    assert "workflow_steps" in extension_spec
    assert len(extension_spec["workflow_steps"]) == 6
