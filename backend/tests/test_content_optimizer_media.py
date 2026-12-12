"""content_optimizer 第 4 步：rich_content_ai / video_builder 单测。"""
from __future__ import annotations

import json

import pytest

from erp.modules.content_optimizer import rich_content_ai, service


def test_parse_blocks_markdown_fenced():
    raw = '```json\n[{"title":"Преимущества","text":"Плотный джут"},{"title":"Материал","text":"Натуральный"}]\n```'
    blocks = rich_content_ai._parse_blocks(raw)
    assert blocks and len(blocks) == 2
    assert blocks[0]["title"] == "Преимущества"


def test_parse_blocks_rejects_short():
    assert rich_content_ai._parse_blocks('{"title":"x"}') is None
    assert rich_content_ai._parse_blocks("[{ no json") is None
    assert rich_content_ai._parse_blocks("") is None


def test_generate_rich_content_mock_ai(monkeypatch):
    from erp.shared import ai_service
    monkeypatch.setattr(ai_service, "generate", lambda *a, **k: json.dumps(
        [{"title": "Каталог", "text": "Овальная кровать для кошки из джута"},
         {"title": "Размеры", "text": "47x33 см, подушка съёмная"},
         {"title": "Уход", "text": "Чистить щёткой"}], ensure_ascii=False))
    rich = rich_content_ai.ai_generate_rich_content(
        "Кровать для кошки", "старое описание", [{"value": "джут"}], ["https://img/a.jpg"])
    assert rich and rich["version"] == "0.3"
    names = [w["widgetName"] for w in rich["content"]]
    assert "raImageList" in names and names.count("raTextBlock") == 3


def test_sync_rich_content_replaces_11254():
    attrs = [{"id": "85", "values": [{"value": "IKEA"}]},
             {"id": "11254", "values": [{"value": "old"}]}]
    out = rich_content_ai.sync_rich_content(attrs, {"version": "0.3", "content": []})
    target = [a for a in out if str(a["id"]) == "11254"][0]
    assert json.loads(target["values"][0]["value"])["version"] == "0.3"
    assert len(out) == 2  # 替换不新增


def test_product_images_extraction():
    info = {"primary_image": "https://cdn/a.jpg",
            "media_files": [{"url": "https://cdn/b.jpg"}, {"url": ""}, "bad"]}
    assert service._product_images(info) == ["https://cdn/a.jpg", "https://cdn/b.jpg"]
    assert service._product_images({}) == []


def test_video_builder_cover_fit():
    pytest.importorskip("PIL")
    from PIL import Image
    from erp.modules.content_optimizer.video_builder import _cover_fit
    img = Image.new("RGB", (400, 300), (10, 20, 30))
    fitted = _cover_fit(img, (100, 100))
    assert fitted.size == (100, 100)


def test_video_builder_preset_validation():
    from erp.modules.content_optimizer.video_builder import VideoBuildError, build_slideshow_video
    with pytest.raises(VideoBuildError):
        build_slideshow_video([])  # 无素材直接报错

def _sample_png(seed=0):
    import io
    from PIL import Image, ImageDraw
    image = Image.new("RGB", (140, 180), (140, 100 + seed * 10, 25))
    ImageDraw.Draw(image).rectangle((20, 30, 75, 100), fill="white")
    with io.BytesIO() as buf:
        image.save(buf, "PNG")
        return buf.getvalue()


def test_reference_edits_use_configured_model_and_bytes(monkeypatch, db_session):
    import base64
    import io
    import json
    import urllib.error
    from types import SimpleNamespace
    import pytest
    from erp.capabilities.image_generation.port import image_generation_port
    from erp.capabilities import CapabilityError
    from erp.modules.media import ai_image

    reference, generated = _sample_png(), _sample_png(1)
    saved = []
    monkeypatch.setattr(ai_image.ai_config, "get_ai_config", lambda purpose: {
        "api_key": "fixture", "base_url": "https://images.example.test/v1", "model": "assigned-image-model"})
    monkeypatch.setattr(ai_image.service, "save_upload", lambda session, data, *a, **kw:
                        saved.append(data) or SimpleNamespace(id=19))
    monkeypatch.setattr(ai_image.service, "asset_dict", lambda _: {"url": "/api/media/files/fixture.png"})
    calls = []

    def request(req, **kw):
        calls.append(req.full_url)
        assert req.get_header("Content-type").startswith("multipart/form-data; boundary=")
        assert b'name="image"; filename="reference.png"' in req.data and reference in req.data
        assert b'name="model"\r\n\r\nassigned-image-model' in req.data
        return io.BytesIO(json.dumps({"data": [{"b64_json": base64.b64encode(generated).decode()}]}).encode())

    monkeypatch.setattr(ai_image.urllib.request, "build_opener", lambda *a: SimpleNamespace(open=request))
    monkeypatch.setattr(ai_image.urllib.request, "urlopen", lambda *a, **kw: pytest.fail("unexpected text-only fallback"))
    result = image_generation_port.generate(db_session, "Reference background", reference_image=reference)
    assert result["model"] == "assigned-image-model" and len(result["assets"]) == 1
    assert calls == ["https://images.example.test/v1/images/edits"] and saved == [generated]

    def rejected(req, **kw):
        calls.append(req.full_url)
        raise urllib.error.HTTPError(req.full_url, 404, "no edits", {}, None)

    monkeypatch.setattr(ai_image.urllib.request, "build_opener", lambda *a: SimpleNamespace(open=rejected))
    with pytest.raises(CapabilityError, match="/images/edits"):
        image_generation_port.generate(db_session, "Reference background", reference_image=reference)
    assert calls == ["https://images.example.test/v1/images/edits"] * 2


def test_ai_gallery_counts_distinct_images_and_never_replaces_original(monkeypatch, db_session):
    from erp.modules.content_optimizer import media_plan
    original = "https://ir.example.test/primary.png"
    raw = {original: _sample_png()}
    observed = []
    writes = []
    monkeypatch.setattr(media_plan.storage, "has_public_hosting", lambda: True)
    monkeypatch.setattr(media_plan.storage, "fetch_image_bytes", raw.get)
    monkeypatch.setattr(media_plan.storage, "save_image", lambda img, ext:
                        writes.append(img) or f"https://files.example.test/v{len(writes)}.jpg")

    def generate(session, prompt, *, count, size, reference_image):
        assert reference_image == raw[original]
        observed.append(count)
        urls = [original]  # An exact visual duplicate in each result must stay out of the gallery.
        for _ in range(count - 1):
            url = f"/uploads/test-{len(raw)}.png"
            raw[url] = _sample_png(len(raw))
            urls.append(url)
        return {"assets": [{"url": url} for url in urls], "model": "images"}

    monkeypatch.setattr(media_plan.image_generation_port, "generate", generate)
    monkeypatch.setattr(media_plan.image_process_port, "process", lambda data, opts, **kw: data)
    plan = media_plan.image_status({"completeImageSet": True}, 1)
    result = media_plan.prepare_images(db_session, plan, [original])
    assert observed == [4, 3] and len(result) == 5 and len(writes) == 5
    assert original not in result and plan["generatedCount"] == 5 and plan["status"] == "generated"
    assert media_plan.image_status({"completeImageSet": True}, 0)["status"] == "skipped"
    assert media_plan.image_status({"completeImageSet": True}, 4)["status"] == "skipped"


def test_single_original_real_mp4(monkeypatch, tmp_path):
    import json
    import shutil
    import subprocess
    import pytest
    from erp.modules.content_optimizer import video_builder
    ffprobe = shutil.which("ffprobe")
    if not ffprobe or not shutil.which("ffmpeg"):
        pytest.skip("ffmpeg and ffprobe are required")
    monkeypatch.setattr(video_builder.storage, "fetch_image_bytes", lambda _url: _sample_png())
    path = tmp_path / "video.mp4"
    path.write_bytes(video_builder.build_slideshow_video(["https://ir.example.test/primary.png"], duration=5))
    result = json.loads(subprocess.check_output([ffprobe, "-v", "error", "-show_streams", "-of", "json", str(path)]))
    (track,) = result["streams"]
    assert (track["codec_name"], track["width"], track["height"], track["pix_fmt"]) == ("h264", 720, 1280, "yuv420p")
    assert track["avg_frame_rate"] == "24/1" and float(track["duration"]) == 5


def test_confirm_content_separately_for_cdn_migration_video_and_rich():
    from erp.modules.content_optimizer import media_plan
    new_img = "https://uploads.example.test/new.jpg"
    clip = "https://uploads.example.test/clip.mp4"
    state = {"images": {"status": "submitted", "beforeSubmitCount": 1, "submittedUrls": [new_img]},
             "video": {"status": "submitted", "submittedUrl": clip},
             "richContent": {"status": "submitted", "digest": media_plan.rich_digest('{"content":[],"version":0.3}')}}
    snapshot = {"attributes": [{"id": 11254, "values": [{"value": '{ "version": 0.3, "content": [] }'}]}],
                "complex_attributes": [{"id": 21845, "values": [{"value": clip}]}]}
    media_plan.observe(state, {"images": ["https://ir.example.test/1.jpg", "https://ir.example.test/2.jpg"]}, snapshot)
    assert state["images"]["status"] == "count_observed" and state["images"]["verifiedCount"] == 0
    assert state["video"]["status"] == "pending_readback" and state["video"]["verifiedPlacements"] == [21845]
    assert state["richContent"]["status"] == "verified"
    snapshot["complex_attributes"].append({"id": 21841, "complex_id": 100001, "values": [{"value": clip}]})
    media_plan.observe(state, {"images": ["https://ir.example.test/1.jpg", new_img]}, snapshot)
    assert state["video"]["status"] == "verified" and state["images"]["status"] == "verified"
