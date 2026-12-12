"""生图能力：把现有 media.ai_image 包成可探测的 Capability Port。"""
from .port import ImageGenerationPort, image_generation_port

__all__ = ["ImageGenerationPort", "image_generation_port"]
