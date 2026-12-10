"""media 模块 API 测试（内存库，不触碰真实 PostgreSQL）。"""
from __future__ import annotations

PNG_BYTES = b"\x89PNG\r\n\x1a\n" + b"0" * 64


def test_gallery_upload_list_update_delete(api_client):
    response = api_client.post(
        "/api/media/gallery/upload",
        files={"files": ("demo.png", io_bytes(PNG_BYTES), "image/png")},
        data={"tags": "测试,AI"},
    )
    assert response.status_code == 200, response.text
    assets = response.json()["list"]
    assert len(assets) == 1
    asset = assets[0]
    assert asset["tags"] == ["测试", "AI"]
    assert asset["url"].startswith("/api/media/files/")

    listed = api_client.get("/api/media/gallery", params={"keyword": "demo"}).json()
    assert listed["total"] == 1

    updated = api_client.put(f"/api/media/gallery/{asset['id']}", json={"favorite": True})
    assert updated.status_code == 200
    assert updated.json()["favorite"] is True

    favorites = api_client.get("/api/media/gallery", params={"favorite": "true"}).json()
    assert favorites["total"] == 1

    file_response = api_client.get(asset["url"])
    assert file_response.status_code == 200

    deleted = api_client.delete(f"/api/media/gallery/{asset['id']}")
    assert deleted.status_code == 200
    assert api_client.get(asset["url"]).status_code == 404
    assert api_client.get("/api/media/gallery").json()["total"] == 0


def test_gallery_rejects_unsupported_format(api_client):
    response = api_client.post(
        "/api/media/gallery/upload",
        files={"files": ("evil.gif", io_bytes(b"GIF89a"), "image/gif")},
    )
    assert response.status_code == 400
    assert "不支持的图片格式" in response.json()["detail"]


def test_watermark_template_crud_and_default_exclusive(api_client):
    first = api_client.post(
        "/api/media/watermark/templates",
        json={"name": "默认模板", "config": {"position": "br"}, "isDefault": True},
    )
    assert first.status_code == 200, first.text
    second = api_client.post(
        "/api/media/watermark/templates",
        json={"name": "备用模板", "config": {}, "isDefault": True},
    )
    assert second.status_code == 200

    listed = api_client.get("/api/media/watermark/templates").json()
    defaults = [item for item in listed["list"] if item["isDefault"]]
    assert len(defaults) == 1, "设为默认时应清掉其他默认标记"
    assert defaults[0]["name"] == "备用模板"

    duplicate = api_client.post(
        "/api/media/watermark/templates", json={"name": "默认模板", "config": {}}
    )
    assert duplicate.status_code == 400

    updated = api_client.put(
        f"/api/media/watermark/templates/{first.json()['id']}", json={"name": "改名模板"}
    )
    assert updated.status_code == 200
    assert updated.json()["name"] == "改名模板"

    deleted = api_client.delete(f"/api/media/watermark/templates/{second.json()['id']}")
    assert deleted.status_code == 200
    assert api_client.get("/api/media/watermark/templates").json()["total"] == 1


def test_watermark_and_retouch_templates_do_not_mix(api_client):
    """水印模板页与 AI 改图模板页共用一张表，但列表必须按 kind 隔离。"""
    watermark = api_client.post(
        "/api/media/watermark/templates",
        json={
            "name": "水印-右下",
            "config": {"kind": "watermark", "textContent": "ОРИГИНАЛ", "position": "bottom-right"},
        },
    )
    assert watermark.status_code == 200, watermark.text
    assert watermark.json()["config"]["kind"] == "watermark"

    retouch = api_client.post(
        "/api/media/watermark/templates",
        json={
            "name": "改图-放大",
            "config": {"kind": "retouch", "enableZoom": True, "zoomScale": 1.2},
        },
    )
    assert retouch.status_code == 200, retouch.text

    # 历史数据没有 kind，只能靠改图专有键反推
    legacy = api_client.post(
        "/api/media/watermark/templates",
        json={"name": "旧改图模板", "config": {"enableBorder": True, "borderColor": "black"}},
    )
    assert legacy.status_code == 200, legacy.text
    assert legacy.json()["config"]["kind"] == "retouch"

    all_rows = api_client.get("/api/media/watermark/templates").json()["list"]
    assert {row["name"] for row in all_rows} == {"水印-右下", "改图-放大", "旧改图模板"}

    watermark_rows = api_client.get("/api/media/watermark/templates?kind=watermark").json()["list"]
    assert [row["name"] for row in watermark_rows] == ["水印-右下"]

    retouch_rows = api_client.get("/api/media/watermark/templates?kind=retouch").json()["list"]
    assert {row["name"] for row in retouch_rows} == {"改图-放大", "旧改图模板"}

    # 更新时不允许把已有归属改丢
    renamed = api_client.put(
        f"/api/media/watermark/templates/{watermark.json()['id']}",
        json={"name": "水印-改名", "config": {"textContent": "NEW"}},
    )
    assert renamed.status_code == 200
    assert renamed.json()["config"]["kind"] == "watermark"


def io_bytes(data: bytes):
    return data
