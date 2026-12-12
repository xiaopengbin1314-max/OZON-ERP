"""图片托管接口测试：上传、批量转存、旧路径别名。

不访问外网：使用 base64 内联图与本地 CDN 判定分支。
"""
from __future__ import annotations

import base64

# 1x1 PNG
_PNG_BASE64 = (
    "data:image/png;base64,"
    "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mP8z8DwHwAFAAH/q842iQAAAABJRU5ErkJggg=="
)


def test_upload_image_base64(api_client, tmp_path, monkeypatch):
    from erp.core import config as core_config

    monkeypatch.setattr(core_config, "UPLOAD_DIR", tmp_path)
    monkeypatch.setattr(core_config, "IMAGE_BASE_URL", "https://cdn.example.com")

    response = api_client.post("/api/media/images/upload", json={"image": _PNG_BASE64})
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["url"].startswith("https://cdn.example.com/uploads/")
    assert body["filename"].endswith(".png")
    assert (tmp_path / body["filename"]).is_file()


def test_upload_image_rejects_empty(api_client):
    """缺 image 字段要明确报错，而不是静默成功。"""
    response = api_client.post("/api/media/images/upload", json={})
    assert response.status_code == 400
    assert "未选择文件" in response.json()["detail"]


def test_transfer_keeps_public_cdn_url(api_client, monkeypatch):
    from erp.core import config as core_config

    # 未配置自有托管时，公网 CDN 图直接引用，避免无谓下载
    monkeypatch.setattr(core_config, "IMAGE_BASE_URL", "")
    monkeypatch.setattr(core_config, "OBJECT_STORAGE_TYPE", "local")
    monkeypatch.setattr(core_config, "QINIU_ACCESS_KEY", "")

    response = api_client.post(
        "/api/media/images/transfer",
        json={"images": ["https://cbu01.alicdn.com/img/x.jpg"]},
    )
    assert response.status_code == 200, response.text
    results = response.json()["results"]
    assert results[0]["success"] is True
    assert results[0]["url"] == "https://cbu01.alicdn.com/img/x.jpg"


def test_transfer_stores_inline_base64(api_client, tmp_path, monkeypatch):
    from erp.core import config as core_config

    monkeypatch.setattr(core_config, "UPLOAD_DIR", tmp_path)
    monkeypatch.setattr(core_config, "IMAGE_BASE_URL", "https://cdn.example.com")

    response = api_client.post("/api/media/images/transfer", json={"images": [_PNG_BASE64]})
    assert response.status_code == 200, response.text
    item = response.json()["results"][0]
    assert item["success"] is True
    assert item["url"].startswith("https://cdn.example.com/uploads/")
    assert item["original"].startswith("data:image/png")


def test_transfer_requires_images(api_client):
    response = api_client.post("/api/media/images/transfer", json={"images": []})
    assert response.status_code == 400


def test_transfer_reports_local_relative_url(api_client, tmp_path, monkeypatch):
    from erp.core import config as core_config

    monkeypatch.setattr(core_config, "UPLOAD_DIR", tmp_path)
    response = api_client.post(
        "/api/media/images/transfer", json={"images": ["/uploads/abc.jpg"]}
    )
    assert response.status_code == 200, response.text
    item = response.json()["results"][0]
    assert item["success"] is True
    assert item["url"].endswith("/uploads/abc.jpg")


def test_legacy_pricing_config_alias(api_client):
    """老版采集编辑器直接调用 /api/config/pricing。"""
    response = api_client.get("/api/config/pricing")
    assert response.status_code == 200, response.text
    body = response.json()
    assert "exchange_rate_cny_to_rub" in body
    assert "storeCurrency" in body


def test_legacy_pricing_config_update_alias(api_client):
    response = api_client.put("/api/config/pricing", json={"profitMargin": 1.45})
    assert response.status_code == 200, response.text
    assert response.json()["profit_margin"] == 1.45
    # 复原，避免影响其它用例
    api_client.put("/api/config/pricing", json={"profitMargin": 1.3})


def test_legacy_category_commission_alias(api_client):
    response = api_client.get("/api/categories/17028741/commission", params={"typeId": 92851})
    assert response.status_code == 200, response.text
    body = response.json()
    assert "sale_commission_rate" in body
    assert "matched" in body


# ---------- AI 图片生成 ----------


def test_ai_image_generate_requires_prompt(api_client):
    response = api_client.post("/api/media/ai/images/generate", json={"prompt": ""})
    assert response.status_code == 400
    assert "图片描述" in response.json()["detail"]


def test_ai_image_generate_requires_api_key(api_client, monkeypatch):
    """未配置 API Key 时应给出明确指引，而不是 500。"""
    from erp.shared import ai_config

    monkeypatch.setattr(ai_config, "get_ai_config", lambda *args, **kwargs: {"api_key": "", "base_url": ""})
    response = api_client.post(
        "/api/media/ai/images/generate", json={"prompt": "a product photo"}
    )
    assert response.status_code == 400
    assert "模型管理" in response.json()["detail"]


def test_ai_image_legacy_path_alias(api_client, monkeypatch):
    from erp.shared import ai_config

    monkeypatch.setattr(ai_config, "get_ai_config", lambda *args, **kwargs: {"api_key": "", "base_url": ""})
    response = api_client.post("/api/ai/images/generate", json={"prompt": "test"})
    assert response.status_code == 400
    assert "模型管理" in response.json()["detail"]
