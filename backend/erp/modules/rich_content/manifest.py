"""Module registration for rich-content editing."""
from __future__ import annotations

from ..contracts import ModuleDefinition
from .router import router

module = ModuleDefinition(
    key="rich_content",
    label="富内容",
    description="Ozon 富内容编辑器、模板库、AI 文案与多图排版",
    router=router,
)
