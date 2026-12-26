"""只使用宿主已裁界的记忆与正文，绝不打开作品文件。"""
from collections.abc import Callable, Iterable

from .contracts import ChapterRef, ContextPart, MemoryView, Source, StoryScope


def rank_evidence(view: MemoryView, *, characters: Iterable[str] = (), places=(),
                  topics=(), clue_ids=(), current=None) -> tuple[ContextPart, ...]:
    """按关联度、章序排序。只取完整且有效的事实，不推断角色知情。"""
    people, clues = set(characters), set(clue_ids)
    terms = set(places) | set(topics)
    positions = {ref: i for i, ref in enumerate(view.scope.visible_refs)}
    gaps = set(view.gaps)
    best = {}
    # 宿主可传入 A 组投影的有效事实，避免把历史状态当作现状。
    valid = {(d.source.refs[0], f): d.source for d in view.evidence
             if d.status == "complete" and d.source.refs[0] not in gaps for f in d.facts}
    if current is None:
        current = ((src, fact) for (_, fact), src in valid.items())
    for source, fact in current:
        ref = source.refs[0]
        if valid.get((ref, fact)) != source:
            raise ValueError("invalid_evidence")
        known = people.intersection(fact.known_by)
        involved = {p for p in people if p and p in fact.text} | known
        hits = sum(1 for term in terms if term and term in fact.text)
        linked = bool(fact.clue_id and fact.clue_id in clues)
        if not (involved or hits or linked):
            continue
        score = 60 + 10 * len(involved) + 5 * hits + 20 * linked
        if fact.kind in ("character", "relationship"):
            score += 4
        names = "、".join(sorted(fact.known_by)) or "未确认"
        label = "人物倾向与状态" if fact.kind == "character" else "已记录事实"
        content = f"{label}：{fact.text}（已确认知情者：{names}）"
        key = fact.kind, fact.clue_id, content
        part = ContextPart(fact.kind, source, score, False, content)
        if key not in best or best[key][0] < positions[ref]:
            best[key] = positions[ref], part
    ranked = sorted(best.values(), key=lambda row: (row[1].priority, row[0]), reverse=True)
    return tuple(part for _, part in ranked)


def collect_recent(scope: StoryScope, read_visible: Callable[[ChapterRef], str], *,
                   max_chars: int, tail_chars: int = 500) -> tuple[ContextPart, ...]:
    """倒序按需读取，返回正序片段。最后一段单独保留，较早内容可裁掉。"""
    if any(type(n) is not int or n <= 0 for n in (max_chars, tail_chars)):
        raise ValueError("invalid_window")
    remaining = max_chars
    parts = []
    for ref in reversed(scope.visible_refs):
        body = read_visible(ref)
        if not isinstance(body, str):
            raise ValueError("invalid_body")
        text = body.rstrip()[-remaining:]
        if not text.strip():
            continue
        remaining -= len(text)
        source = Source(scope, (ref,))
        if not parts:
            parts.append(ContextPart("tail", source, 100, True, text[-tail_chars:]))
            text = text[:-tail_chars]
        if text.strip():
            parts.append(ContextPart("recent", source, -len(parts), False, text))
        if not remaining:
            break
    return tuple(reversed(parts))
