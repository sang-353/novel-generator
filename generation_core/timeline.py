"""先核对宿主提供的已提交快照，再向分析、前情和抽样提供同一份可见正文。"""
import hashlib
import json
import re
from dataclasses import dataclass, field
from typing import Callable

from .contracts import ChapterRef, MemoryView, Source, StoryScope, Texts, VisibleStory


@dataclass(frozen=True)
class VisibleMaterial:
    story: VisibleStory
    chapters: tuple[tuple[ChapterRef, str], ...] = field(repr=False)
    original_ref: ChapterRef | None

    def read_visible(self, ref: ChapterRef) -> str:
        for known, text in self.chapters:
            if known == ref:
                return text
        raise ValueError("invisible_chapter")


def profile_key(material: VisibleMaterial) -> str:
    """按完整契约范围隔离。键内不包含书名、正文或人工指令。"""
    s = material.story.memory.scope
    data = ("timeline-v1", s.version, s.book_id, s.branch_id, s.mode, s.chapters,
            s.start_para, s.rewrite_at, material.original_ref)
    return hashlib.sha256(json.dumps(data, separators=(",", ":")).encode()).hexdigest()


def _clip(text: str, endpoint: int) -> str:
    if not endpoint:
        return text
    paragraphs = [p.strip() for p in re.split(r"\n\s*\n", text) if p.strip()]
    if len(paragraphs) <= 1:
        paragraphs = [p.strip() for p in text.split("\n") if p.strip()]
    if endpoint > len(paragraphs):
        raise ValueError("invalid_start")
    return "\n\n".join(paragraphs[:endpoint])


def build_visible_story(
    scope: StoryScope, read_chapter: Callable[[str, str, ChapterRef], str], *,
    original_ref: ChapterRef | None, memory: MemoryView | None = None,
    profile: Source | None = None, cached_key: str | None = None, instructions: Texts = (),
) -> VisibleMaterial:
    """宿主按作品、分支、引用读取已提交章。原作存档为首章，无存档时显式传 None。"""
    if not isinstance(scope, StoryScope) or not callable(read_chapter):
        raise ValueError("invalid_snapshot")
    if original_ref is not None and scope.chapters[:1] != (original_ref,):
        raise ValueError("invalid_original")
    if scope.start_para and original_ref is None:
        raise ValueError("missing_original")

    chapters = []
    for ref in scope.visible_refs:
        raw = read_chapter(scope.book_id, scope.branch_id, ref)
        if type(raw) is not str or not raw.strip():
            raise ValueError("missing_content")
        text = raw.strip().replace("\r\n", "\n").replace("\r", "\n")
        if hashlib.sha256(text.encode()).hexdigest() != ref[1]:
            raise ValueError("revision_mismatch")
        chapters.append((ref, _clip(text, scope.start_para) if ref == original_ref else text))

    lengths = {ref: len(text) for ref, text in chapters}
    if (not isinstance(memory, MemoryView) or memory.scope != scope
            or any(d.chapter_length != lengths[d.source.refs[0]] for d in memory.evidence)):
        memory = MemoryView(scope, (), scope.visible_refs)
    visible = VisibleMaterial(VisibleStory(memory, None, instructions), tuple(chapters), original_ref)
    if (isinstance(profile, Source) and profile.scope == scope
            and cached_key == profile_key(visible)):
        return VisibleMaterial(VisibleStory(memory, profile, instructions), visible.chapters, original_ref)
    return visible
