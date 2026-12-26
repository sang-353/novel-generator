"""滚动规划只读取当前范围的事实，不改原节拍。"""
import json
from dataclasses import dataclass, replace

from .contracts import PlanAdvice, Texts, VisibleStory


@dataclass(frozen=True)
class Beat:
    """宿主按未来章节顺序传入，每章一个位置。未知来源用 None 占位。

    invalidated_by 给出使前提失效的事实原文或其 value，excludes 给出互斥的作者要求原文。
    两者均精确匹配，不从自由文本猜测否定、人物知情或因果关系。
    """
    advice: PlanAdvice | None
    invalidated_by: Texts = ()
    excludes: Texts = ()

    def __post_init__(self):
        if self.advice is not None and not isinstance(self.advice, PlanAdvice):
            raise ValueError("invalid_advice")
        for items in (self.invalidated_by, self.excludes):
            if type(items) is not tuple or not all(type(t) is str and t.strip() for t in items):
                raise ValueError("invalid_condition")


def _invalidates(text: str, conditions: Texts) -> bool:
    """兼容纯文本与附证据的 JSON 事实，证据原句不作为独立事实。"""
    if text in conditions:
        return True
    if not conditions or not text.lstrip().startswith("{"):
        return False
    try:
        payload = json.loads(text)
    except (ValueError, RecursionError):
        return False
    return isinstance(payload, dict) and payload.get("value") in conditions


def revise_advice(story: VisibleStory, beat: Beat) -> PlanAdvice | None:
    """单章前提检查。保留人工冲突交由作者处理，自动建议失效则撤下。"""
    advice = beat.advice
    if advice is None:
        return None
    if advice.scope != story.memory.scope:
        raise ValueError("scope_mismatch")
    if advice.origin == "completed":
        return advice
    conflict = advice.conflict or any(
        _invalidates(fact.text, beat.invalidated_by)
        for delta in story.memory.evidence
        if delta.status == "complete" and delta.source.refs[0] not in story.memory.gaps
        for fact in delta.facts
    ) or any(text in beat.excludes for text in story.instructions)
    if not conflict:
        return advice
    return replace(advice, conflict=True) if advice.origin == "locked" else None


def derive_advice(story: VisibleStory, beats: tuple[Beat, ...] = (), *,
                  horizon: int = 3, direction: PlanAdvice | None = None) -> tuple[PlanAdvice, ...]:
    """已完成项不占未来章数。返回窗口内有效项及独立卷方向，冲突项供宿主暂停处理。"""
    if type(horizon) is not int or horizon not in (2, 3):
        raise ValueError("invalid_horizon")
    window = []
    for beat in beats:
        if beat.advice is not None and beat.advice.origin == "completed":
            continue
        window.append(beat)
        if len(window) == horizon:
            break
    if direction is not None and direction.origin != "completed":
        window.append(Beat(direction))
    locked = {beat.advice.text for beat in window
              if beat.advice is not None and beat.advice.origin == "locked"}
    conflicts = set()
    for beat in window:
        if beat.advice is not None and beat.advice.origin == "locked":
            opposite = locked.intersection(beat.excludes)
            if opposite:
                conflicts.update(opposite)
                conflicts.add(beat.advice.text)
    result = []
    for beat in window:
        item = revise_advice(story, beat)
        if item is None:
            continue
        if item.origin == "automatic" and locked.intersection(beat.excludes):
            continue
        if item.origin == "locked" and item.text in conflicts:
            item = replace(item, conflict=True)
        result.append(item)
    return tuple(result)
