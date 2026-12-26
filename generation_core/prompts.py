"""写作片段供预算模块取舍。只有固定规则进入系统消息。"""
from .contracts import ContextPart, PlanAdvice, Source, VisibleStory


def build_writing_parts(story: VisibleStory, advice: tuple[PlanAdvice, ...] = (), *,
                        evidence_parts: tuple[ContextPart, ...] | None = None,
                        viewpoint: str = "", length: str = "", title_format: str = "",
                        fanfic_setting: str = "") -> tuple[ContextPart, ...]:
    """四个格式与设定参数仅接收作者输入。自动材料须有当前范围的来源。"""
    parts = [ContextPart("writing", "system", 100, True,
                         "依据已发生事实续写，区分读者信息和人物所知。人物可以成长或改变选择。"
                         "允许日常和事件余波，无需每章点题、回收伏笔或留下悬念。")]
    for label, value in (("视角", viewpoint), ("篇幅", length), ("标题格式", title_format),
                         ("同人设定", fanfic_setting)):
        if value.strip():
            parts.append(ContextPart("format", "author", 100, True, f"{label}：{value}"))
    for text in story.instructions:
        parts.append(ContextPart("instruction", "author", 100, True, f"作者硬要求：{text}"))
    if evidence_parts is not None:
        if type(evidence_parts) is not tuple:
            raise ValueError("invalid_evidence")
        for part in evidence_parts:
            if not isinstance(part, ContextPart) or not isinstance(part.source, Source):
                raise ValueError("invalid_evidence")
            if part.source.scope != story.memory.scope:
                raise ValueError("scope_mismatch")
            if any(ref in story.memory.gaps for ref in part.source.refs):
                raise ValueError("incomplete_evidence")
            parts.append(part)
    for delta in story.memory.evidence if evidence_parts is None else ():
        if delta.status != "complete" or delta.source.refs[0] in story.memory.gaps:
            continue
        for fact in delta.facts:
            tendency = fact.kind == "character"
            label = "人物倾向（可变化）" if tendency else "已发生事实"
            known = "、".join(fact.known_by) or "未确认"
            parts.append(ContextPart("tendency" if tendency else "fact", delta.source,
                                     50 if tendency else 80, False,
                                     f"{label}：{fact.text}（已确认知情者：{known}）"))
    if story.memory.gaps:
        parts.append(ContextPart("gap", "system", 90, True,
                                 "记忆存在缺口，未提及的事情不能据此判定为未发生。"))
    for item in advice:
        if item.scope != story.memory.scope:
            raise ValueError("scope_mismatch")
        if item.origin == "completed":
            continue
        if item.origin == "locked":
            label = "作者硬要求（存在冲突，待作者确认）" if item.conflict else "作者硬要求"
            parts.append(ContextPart("instruction", "author", 100, True, f"{label}：{item.text}"))
        elif not item.conflict and story.refs:
            parts.append(ContextPart("direction", Source(item.scope, story.refs), 20, False,
                                     f"可选方向（可调整或舍弃）：{item.text}"))
    return tuple(parts)
