"""从已裁界正文选短例。片段只作语言示范，不产生剧情事实。"""
import re

from .contracts import ContextPart, Source, Texts
from .timeline import VisibleMaterial


def select_style_samples(
    material: VisibleMaterial, *, characters: Texts = (), scene_terms: Texts = (),
    recent: str = "", limit: int = 3, max_chars: int = 120,
) -> tuple[ContextPart, ...]:
    """按人物、场景命中数排序。同分时优先较近章节，去除近期正文与重复片段。"""
    if (type(limit) is not int or limit < 0 or type(max_chars) is not int or max_chars < 1
            or type(recent) is not str or any(type(group) is not tuple or any(
                type(word) is not str or not word.strip() for word in group)
                for group in (characters, scene_terms))):
        raise ValueError("invalid_sampling")
    if not limit:
        return ()
    candidates = []
    recent_compact = "".join(recent.split())
    for ref, text in reversed(material.chapters):
        for line in text.splitlines():
            sample = line.strip()[:max_chars].rstrip()
            compact = "".join(sample.split())
            if not compact or compact in recent_compact or (recent_compact and recent_compact in compact):
                continue
            actor = any(name in sample for name in characters)
            voice = actor and bool(re.search(r'[“「『"]', sample))
            score = (actor, sum(term in sample for term in set(scene_terms)), voice)
            candidates.append((score, ref, sample, compact))
    selected = []
    seen = set()
    scope = material.story.memory.scope
    for score, ref, sample, compact in sorted(candidates, key=lambda c: c[0], reverse=True):
        if compact in seen:
            continue
        seen.add(compact)
        category = "voice" if score[2] else "style"
        selected.append(ContextPart(category, Source(scope, (ref,)), 1, False, sample))
        if len(selected) == limit:
            break
    return tuple(selected)
