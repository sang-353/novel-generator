"""纯函数记忆更新。保留原始证据，当前人物状态单独投影。"""
from dataclasses import replace
import json

from .contracts import MemoryDelta, MemoryView, Source, StoryScope


def get_memory_view(scope: StoryScope, previous: MemoryView | None = None) -> MemoryView:
    return invalidate_from(previous, scope) if previous else MemoryView(scope, (), scope.visible_refs)


def invalidate_from(view: MemoryView, scope: StoryScope) -> MemoryView:
    old = view.scope
    if (old.book_id, old.branch_id, old.start_para) != (scope.book_id, scope.branch_id, scope.start_para):
        return get_memory_view(scope)
    prefix = set()
    for a, b in zip(old.visible_refs, scope.visible_refs):
        if a != b:
            break
        prefix.add(a)
    kept = tuple(replace(d, source=Source(scope, d.source.refs)) for d in view.evidence
                 if d.source.refs[0] in prefix)
    gaps = tuple(r for r in scope.visible_refs if r not in prefix or r in view.gaps)
    return MemoryView(scope, kept, gaps)


def progress(view: MemoryView) -> int:
    gaps = set(view.gaps)
    return next((i for i, r in enumerate(view.scope.visible_refs) if r in gaps), len(view.scope.visible_refs))


def apply_delta(view: MemoryView, delta: MemoryDelta) -> MemoryView:
    """相同区间以首次成功为准。完整章直接替代未完成分块。"""
    if delta.source.scope != view.scope:
        raise ValueError("scope_mismatch")
    ref = delta.source.refs[0]
    chunks = [d for d in view.evidence if d.source == delta.source]
    if any(d.chapter_length != delta.chapter_length for d in chunks):
        raise ValueError("length_mismatch")
    if ref not in view.gaps:
        return view
    if delta.status == "complete":
        chunks = [delta]
    else:
        for d in chunks:
            if (d.start, d.end) == (delta.start, delta.end):
                if d.status != "failed":
                    return view
                chunks.remove(d)
                break
            if d.start < delta.end and delta.start < d.end:
                raise ValueError("overlapping_chunks")
        chunks.append(delta)
        chunks.sort(key=lambda d: d.start)
        if (len(chunks) > 1 and all(d.status == "partial" for d in chunks)
                and sum(d.end - d.start for d in chunks) == delta.chapter_length):
            facts = tuple(dict.fromkeys(f for d in chunks for f in d.facts))
            chunks = [replace(delta, start=0, end=delta.chapter_length, facts=facts, status="complete")]
    order = {r: i for i, r in enumerate(view.scope.visible_refs)}
    records = [d for d in view.evidence if d.source != delta.source] + chunks
    records.sort(key=lambda d: order[d.source.refs[0]])
    gaps = tuple(r for r in view.gaps if r != ref or chunks[0].status != "complete")
    return MemoryView(view.scope, tuple(records), gaps)


def current_facts(view: MemoryView):
    """仅投影完整章，按稳定字段更新，保留对应来源。未知格式作为历史事实。"""
    result = {}
    for d in view.evidence:
        if d.status != "complete" or d.source.refs[0] in view.gaps:
            continue
        for f in d.facts:
            key = (d.source, f)
            try:
                data = json.loads(f.text)
            except ValueError:
                data = None
            if isinstance(data, dict) and data.get("evidence") and data.get("value"):
                if f.kind == "clue":
                    key = ("clue", f.clue_id)
                    if data.get("action") == "resolve":
                        if key not in result:
                            continue
                        opened = json.loads(result[key][1].text)
                        if data["evidence"] in (f.clue_id, opened["value"], opened["evidence"]):
                            continue
                    elif data.get("action") != "open":
                        continue
                elif f.kind in ("character", "relationship") and all(
                        isinstance(data.get(k), str) and data[k].strip() for k in ("subject", "field")):
                    key = (f.kind, data["subject"], data["field"])
            result[key] = (d.source, f)
    return tuple(result.values())
