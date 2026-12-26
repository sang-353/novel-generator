"""从已经校验过的作品快照构建写作上下文。宿主负责锁、取消和模型请求。"""
import json
import re
from dataclasses import replace

from .budget import build_messages, measure_usage
from .context import collect_recent, rank_evidence
from .contracts import ContextPart, PlanAdvice, StoryScope
from .memory import current_facts
from .planner import Beat, derive_advice
from .prompts import build_writing_parts
from .style import select_style_samples
from .timeline import build_visible_story


def snapshot(meta, chapters, mode, revision, *, rewrite_at=None, store=None):
    ids = meta["snapshot_chapters"]
    refs = tuple((ids[str(i)], revision(ch)) for i, ch in enumerate(chapters))
    start = int((meta.get("job_payload") or {}).get("start_para") or 0)
    scope = StoryScope(meta["snapshot_book_id"], "main", mode, refs, start, rewrite_at)
    view = store.load_memory(scope) if store else None
    content = {ref: ch["content"] for ref, ch in zip(refs, chapters)}
    original = refs[0] if refs and meta.get("original_count") and start else None
    return build_visible_story(scope, lambda book, branch, ref: content[ref],
                               original_ref=original, memory=view)


def _estimate(text):
    # 保守估算中英文混排，留出消息封装余量，不作为供应商账单。
    return len(re.findall(r"[a-zA-Z0-9]{1,3}|.", text, re.S))


def compose(material, system, task, *, author=(), direction="", hint="", characters=(),
            style="", retry="", sofar="", invalidated_by=(), locked=False, upcoming=()):
    story = material.story
    view = story.memory
    scope = view.scope
    recent = collect_recent(scope, material.read_visible, max_chars=4800)
    tail = "".join(p.content for p in recent)
    focus = "\n".join((tail[-1800:], direction, hint, *author))
    people = {n for n in characters if n}
    projected = current_facts(view)
    for _, fact in projected:
        people.update(n for n in fact.known_by if n in focus)
        if fact.kind in ("character", "relationship"):
            try:
                data = json.loads(fact.text)
                name = data.get("subject") if isinstance(data, dict) else None
                if isinstance(name, str) and name and name in focus:
                    people.add(name)
            except ValueError:
                pass
    topics = set(re.findall(r"[\w\u4e00-\u9fff]{2,8}", hint + " " + direction))
    linked = [f.clue_id for _, f in projected if f.clue_id and f.clue_id in focus]
    ranked = rank_evidence(view, characters=people, topics=topics, clue_ids=linked, current=projected)
    beats = ()
    if direction:
        plan = PlanAdvice(scope, direction, "locked" if locked else "automatic")
        beats = (Beat(plan, tuple(invalidated_by)),)
    for item in upcoming[:2]:
        # 仅以自动建议作远景。人工节拍在轮到该章时才作为要求。
        summary = item.get("summary")
        if not item.get("automatic") or not summary or item.get("is_generated") or item.get("deleted"):
            beats += (Beat(None),)
            continue
        text = f"后续章节备选方向，本章不必实现：{summary}"
        beats += (Beat(PlanAdvice(scope, text, "automatic"), tuple(item.get("invalidated_by") or ())),)
    advice = derive_advice(story, beats)
    if any(a.conflict for a in advice):
        raise ValueError("作者指定的情节与已发生事实冲突，请核对后再生成")
    parts = [ContextPart("system", "system", 100, True, system),
             ContextPart("task", "author", 100, True, task)]
    # 固定写作提示作为创作说明，保留宿主既有首条 system 消息。
    for part in build_writing_parts(replace(story, instructions=tuple(author)), advice, evidence_parts=ranked):
        if part.source == "system":
            parts[1] = replace(parts[1], content=parts[1].content + "\n" + part.content)
        else:
            parts.append(part)
    if direction and not story.refs and not locked:
        parts[1] = replace(parts[1], content=parts[1].content + "\n开篇方向仅供参考：" + direction)
    if style:
        parts.append(ContextPart("style", "author", 35, False, "文风参考：" + style))
    for sample in select_style_samples(material, characters=tuple(people), recent=tail, limit=2):
        parts.append(replace(sample, content="语言示例（仅供参考）：" + sample.content))
    parts.extend(recent)
    bundle = build_messages(scope, parts, window=17000, output=8000, margin=1000,
                            count_tokens=_estimate, sofar=sofar, retry=retry)
    messages = []
    for role, content in bundle.messages:
        if messages and messages[-1]["role"] == role:
            messages[-1]["content"] += "\n\n" + content
        else:
            messages.append({"role": role, "content": content})
    return messages, measure_usage(bundle)
