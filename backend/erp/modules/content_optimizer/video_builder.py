"""Merge 1–8 original gallery images into a bounded H.264 MP4."""
from __future__ import annotations

import io
import os
import shutil
import subprocess
import tempfile
from pathlib import Path

from PIL import Image, ImageOps

from ..media import images as storage

VIDEO_ERROR = "视频合成不可用"

PRESETS = {
    "9:16": (720, 1280),
    "1:1": (1080, 1080),
    "16:9": (1280, 720),
}

FPS = 24
DEFAULT_DURATION = 10  # 秒


class VideoBuildError(ValueError):
    pass


def _load_frame_images(image_urls: list[str], size: tuple[int, int],
                       max_images: int = 8) -> list[Image.Image]:
    out = []
    for url in dict.fromkeys(image_urls[:max_images]):
        if not storage.is_public_media_url(url):
            continue
        try:
            raw = storage.fetch_image_bytes(url)
            with Image.open(io.BytesIO(raw or b"")) as img:
                if img.width * img.height > 25_000_000:
                    continue
                frame = ImageOps.contain(ImageOps.exif_transpose(img).convert("RGB"), size)
                canvas = Image.new("RGB", size, "white")
                canvas.paste(frame, ((size[0] - frame.width)//2, (size[1] - frame.height)//2))
                out.append(canvas)
        except (OSError, ValueError, Image.DecompressionBombError):
            continue
    if not out:
        raise VideoBuildError("没有可读取的商品原图。")
    return out


def _cover_fit(img: Image.Image, size: tuple[int, int]) -> Image.Image:
    tw, th = size
    scale = max(tw / img.width, th / img.height)
    nw, nh = round(img.width * scale), round(img.height * scale)
    img = img.resize((nw, nh), Image.LANCZOS)
    left, top = (nw - tw) // 2, (nh - th) // 2
    return img.crop((left, top, left + tw, top + th))


def build_slideshow_video(image_urls: list[str], *, preset: str = "9:16",
                          duration: int = DEFAULT_DURATION, music_path: str | None = None) -> bytes:
    """Render a gentle zoom with no batch of uncompressed frames held in RAM."""
    ffmpeg = shutil.which("ffmpeg")
    if not ffmpeg:
        raise VideoBuildError("未找到 ffmpeg。")
    width, height = PRESETS.get(preset, PRESETS["9:16"])
    duration = duration if 5 <= duration <= 30 else DEFAULT_DURATION
    frames = _load_frame_images(image_urls, (width, height))
    count = max(FPS, duration * FPS // len(frames))
    with tempfile.TemporaryDirectory(prefix="ozon_slides_") as tmp:
        folder = Path(tmp)
        cmd = [ffmpeg, "-hide_banner", "-loglevel", "error", "-nostdin", "-filter_complex_threads", "1"]
        filters = []
        for index, frame in enumerate(frames):
            source = folder / f"frame-{index}.jpg"
            frame.save(source, quality=91)
            cmd.extend(("-i", str(source)))
            center = "x='iw/2-iw/zoom/2':y='ih/2-ih/zoom/2'"
            filters.append(f"[{index}:v]zoompan=z='1+on/{count}*0.015':{center}:d={count}:s={width}x{height}:fps={FPS},scale=in_range=pc:out_range=tv,format=yuv420p,setsar=1[v{index}]")
        filters.append("".join(f"[v{i}]" for i in range(len(frames))) + f"concat=n={len(frames)}:v=1:a=0[out]")
        output = folder / "slideshow.mp4"
        cmd.extend(("-filter_complex", ";".join(filters), "-map", "[out]", "-an",
                    "-c:v", "libx264", "-threads", "2", "-preset", "veryfast", "-crf", "23",
                    "-pix_fmt", "yuv420p", "-color_range", "tv", "-movflags", "+faststart", str(output)))
        try:
            proc = subprocess.run(cmd, capture_output=True, timeout=90, check=False)
        except subprocess.TimeoutExpired as exc:
            raise VideoBuildError("FFmpeg 合成超时。") from exc
        if proc.returncode or not output.is_file() or not 0 < output.stat().st_size <= 30 * 1024 * 1024:
            raise VideoBuildError("FFmpeg 未产出可用的 H.264 MP4。")
        data = output.read_bytes()
    return _mux_audio(data, music_path) if music_path and os.path.isfile(music_path) else data


def _mux_audio(video_bytes: bytes, audio_path: str) -> bytes:
    """有 ffmpeg 可执行文件时合并音轨；否则原样返回。"""
    ffmpeg = shutil.which("ffmpeg")
    if not ffmpeg:
        print("[video_builder] 未找到 ffmpeg，跳过音轨")
        return video_bytes
    with tempfile.TemporaryDirectory(prefix="ozon_mux_") as tmp:
        vp = os.path.join(tmp, "v.mp4")
        ap = audio_path
        op = os.path.join(tmp, "m.mp4")
        with open(vp, "wb") as fh:
            fh.write(video_bytes)
        proc = subprocess.run(  # noqa: S603
            [ffmpeg, "-y", "-i", vp, "-i", ap, "-c:v", "copy", "-c:a", "aac",
             "-shortest", op],
            capture_output=True, timeout=120,
        )
        if proc.returncode != 0 or not os.path.isfile(op):
            print(f"[video_builder] 音轨合并失败: {proc.stderr[-200:]!r}")
            return video_bytes
        with open(op, "rb") as fh:
            return fh.read()


def upload_video_to_ozon(data: bytes, filename: str = "slideshow.mp4") -> str:
    """上传 MP4 到可公开访问的 URL（复用 media/images.py save_image 存储通道）。

    返回直链 URL。Ozon 属性 21841 要求公开可下载的视频直链。
    """
    from ..media import images as images_service
    url = images_service.save_image(data, "mp4")
    if not images_service.is_public_media_url(url):
        raise VideoBuildError("视频上传没有返回公网直链；请检查素材托管配置。")
    return url
