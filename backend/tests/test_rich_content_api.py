"""Rich-content module: assets, document contract, templates, uploads and AI."""
from __future__ import annotations

import json
from io import BytesIO

import pytest
from PIL import Image

from erp.modules.rich_content import service


def _document(text: str = "Текст") -> dict:
    return {
        "content": [
            {
                "widgetName": "raTextBlock",
                "title": {"items": [{"type": "text", "content": "Заголовок"}]},
                "text": {"items": [{"type": "text", "content": text}]},
            }
        ],
        "version": 0.3,
    }


def _png_bytes() -> bytes:
    buffer = BytesIO()
    Image.new("RGB", (8, 6), (20, 120, 220)).save(buffer, format="PNG")
    return buffer.getvalue()


# ---------- built-in assets ----------


def test_editor_assets_are_served(api_client):
    health = api_client.get("/api/rich_content/health").json()
    assert health["ok"] is True
    assert health["editor"] is True
    assert health["classicEditor"] is True

    editor = api_client.get("/api/rich_content/editor")
    assert editor.status_code == 200
    assert "JSON富内容编辑器" in editor.text
    assert editor.headers["cache-control"].startswith("no-cache")

    classic = api_client.get("/api/rich_content/editor/classic")
    assert classic.status_code == 200
    assert "Конструктор Rich-контента" in classic.text

    css = api_client.get("/api/rich_content/static/bcs_editor.css")
    assert css.status_code == 200
    assert len(css.content) > 5_000

    js = api_client.get("/api/rich_content/static/bcs_editor.js")
    assert js.status_code == 200
    assert len(js.content) > 10_000

    main_css = api_client.get("/api/rich_content/static/main.css")
    assert main_css.status_code == 200
    assert len(main_css.content) > 10_000

    template = api_client.get("/api/rich_content/template/desktop")
    assert template.status_code == 200
    assert template.json()["code"] == 200
    assert isinstance(template.json()["data"], dict)


def test_static_asset_whitelist_rejects_traversal(api_client):
    response = api_client.get("/api/rich_content/static/..%2Fapp.py")
    assert response.status_code in (400, 404)


# ---------- document contract ----------


def test_normalize_document_accepts_list_and_rejects_bad_widgets():
    normalized = service.normalize_document([{"widgetName": "raVideo"}])
    assert normalized["version"] == 0.3
    assert len(normalized["content"]) == 1

    with pytest.raises(service.RichContentError):
        service.normalize_document({"content": [{"title": "no name"}]})
    with pytest.raises(service.RichContentError):
        service.normalize_document({"content": "nope"})
    with pytest.raises(service.RichContentError):
        service.normalize_document({"content": [], "version": "x"})


def test_gallery_layouts_cover_one_to_six_images():
    urls = [f"https://cdn.example.com/{index}.png" for index in range(1, 7)]
    one = service.build_gallery_widgets(urls[:1])
    two = service.build_gallery_widgets(urls[:2])
    three = service.build_gallery_widgets(urls[:3])
    four = service.build_gallery_widgets(urls[:4])
    six = service.build_gallery_widgets(urls[:6])

    assert [item["type"] for item in one] == ["roll"]
    assert [item["type"] for item in two] == ["tileXL"]
    assert [item["type"] for item in three] == ["tileL"]
    assert [item["type"] for item in four] == ["tileM"]
    assert [item["type"] for item in six] == ["tileM", "tileXL"]
    assert len(six[0]["blocks"]) == 4 and len(six[1]["blocks"]) == 2

    titled = service.build_gallery_widgets(urls[:2], title="Галерея")
    assert titled[0]["widgetName"] == "raTextBlock"
    assert titled[1]["type"] == "tileXL"

    with pytest.raises(service.RichContentError):
        service.build_gallery_widgets([])


# ---------- template storage ----------


def test_template_crud_round_trip(api_client):
    created = api_client.post(
        "/api/rich_content/templates",
        json={"name": "主图模板", "content": _document()},
    )
    assert created.status_code == 200, created.text
    template = created.json()["template"]
    assert template["widgetCount"] == 1
    assert template["content"]["content"][0]["widgetName"] == "raTextBlock"

    listed = api_client.get("/api/rich_content/templates").json()["list"]
    assert [item["id"] for item in listed] == [template["id"]]

    detail = api_client.get(f"/api/rich_content/templates/{template['id']}")
    assert detail.status_code == 200
    assert detail.json()["template"]["name"] == "主图模板"

    updated = api_client.post(
        "/api/rich_content/templates",
        json={
            "id": template["id"],
            "name": "主图模板",
            "content": _document("Обновлено"),
        },
    )
    assert updated.status_code == 200
    assert updated.json()["template"]["content"]["content"][0]["text"]["items"][0][
        "content"
    ] == "Обновлено"

    deleted = api_client.delete(f"/api/rich_content/templates/{template['id']}")
    assert deleted.status_code == 200
    assert api_client.get("/api/rich_content/templates").json()["list"] == []


def test_template_requires_name(api_client):
    response = api_client.post(
        "/api/rich_content/templates", json={"name": "  ", "content": _document()}
    )
    assert response.status_code == 400
    assert "模板名称" in response.json()["detail"]


# ---------- uploads and layout ----------


def test_upload_and_layout(api_client, monkeypatch):
    monkeypatch.setattr(
        service.media_images,
        "save_image",
        lambda data, ext, base_url: f"{base_url}/uploads/fake.{ext}",
    )
    response = api_client.post(
        "/api/rich_content/upload",
        files={"files": ("tiny.png", _png_bytes(), "image/png")},
    )
    assert response.status_code == 200, response.text
    uploaded = response.json()["list"][0]
    assert uploaded["width"] == 8 and uploaded["height"] == 6
    assert uploaded["url"].endswith("/uploads/fake.png")

    layout = api_client.post(
        "/api/rich_content/layout",
        json={"images": [uploaded["url"]] * 3, "title": "Галерея"},
    )
    assert layout.status_code == 200
    assert layout.json()["count"] == 2
    assert layout.json()["content"][1]["type"] == "tileL"


def test_upload_rejects_non_image(api_client):
    response = api_client.post(
        "/api/rich_content/upload",
        files={"files": ("bad.png", b"not an image", "image/png")},
    )
    assert response.status_code == 400
    assert "图片" in response.json()["detail"]


# ---------- AI ----------


def test_ai_generate_maps_rich_blocks(monkeypatch, api_client):
    calls: list[tuple[str, str, dict]] = []

    def fake_generate(content_type, text, params=None):
        calls.append((content_type, text, params or {}))
        return json.dumps(
            {
                "rich_blocks": [
                    {"title": "Преимущества", "text": "Прочный корпус."},
                    {"title": "Уход", "text": "Мыть вручную."},
                ]
            },
            ensure_ascii=False,
        )

    monkeypatch.setattr(service.ai_service, "generate", fake_generate)
    response = api_client.post(
        "/api/rich_content/ai/generate",
        json={"title": "Термос", "description": "Стальной", "language": "ru"},
    )
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["count"] == 2
    assert body["content"][0]["widgetName"] == "raTextBlock"
    assert body["content"][0]["text"]["items"][0]["content"] == "Прочный корпус."
    assert calls[0][0] == "product_optimization"
    assert json.loads(calls[0][1])["outputs"]["rich_blocks"] is True


def test_ai_translate_rewrites_only_text_fields(monkeypatch, api_client):
    def fake_generate(content_type, text, params=None):
        values = json.loads(text)
        return json.dumps([f"RU:{value}" for value in values], ensure_ascii=False)

    monkeypatch.setattr(service.ai_service, "generate", fake_generate)
    document = _document("hello")
    response = api_client.post(
        "/api/rich_content/ai/translate",
        json={"content": document, "language": "ru"},
    )
    assert response.status_code == 200, response.text
    content = response.json()["content"]["content"]
    assert content[0]["text"]["items"][0]["content"] == "RU:hello"
    assert content[0]["title"]["items"][0]["content"] == "RU:Заголовок"
    assert "version" in response.json()["content"]
