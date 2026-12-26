"""合成人物、事实和节拍，无需模型或存储。"""
from dataclasses import replace

import pytest

from generation_core.contracts import Fact, PlanAdvice
from generation_core.planner import Beat, derive_advice, revise_advice
from generation_core.prompts import build_writing_parts
from tests import generation_samples as s


CONFESSION = Fact("甲已向乙坦白", ("甲", "乙"))
TENDENCY = Fact("乙通常回避冲突", kind="character")
DELTA = replace(s.RETRY, facts=(CONFESSION, TENDENCY))
STORY = replace(s.STORY, memory=replace(s.VIEW, evidence=(DELTA,)))
FIGHT = PlanAdvice(s.MAIN, "乙因甲一直隐瞒而争执", "automatic")
DIRECTION = PlanAdvice(s.MAIN, "本卷重建信任", "automatic")


def test_confession_removes_only_automatic_dispute():
    beat = Beat(FIGHT, (CONFESSION.text,))
    assert derive_advice(s.STORY, (beat,)) == (FIGHT,)
    assert derive_advice(STORY, (beat,), direction=DIRECTION) == (DIRECTION,)
    assert beat == Beat(PlanAdvice(s.MAIN, "乙因甲一直隐瞒而争执", "automatic"), (CONFESSION.text,))
    assert not FIGHT.conflict


def test_author_dispute_retained_with_conflict():
    locked = replace(FIGHT, origin="locked")
    result = derive_advice(STORY, (Beat(locked, (CONFESSION.text,)),))
    assert result == (replace(locked, conflict=True),)
    part = build_writing_parts(STORY, result)[-1]
    assert part.required and part.source == "author"
    assert "冲突" in part.content and locked.text in part.content
    assert not locked.conflict


def test_author_conflicts_are_symmetric():
    left, right = s.BEATS[1], replace(FIGHT, origin="locked")
    result = derive_advice(STORY, (Beat(left, excludes=(right.text,)), Beat(right)))
    assert result == tuple(replace(item, conflict=True) for item in (left, right))
    assert revise_advice(STORY, Beat(left, excludes=STORY.instructions)).conflict
    assert derive_advice(STORY, (Beat(FIGHT, excludes=(left.text,)), Beat(left))) == (left,)


def test_window_preserves_unknown_position_and_excludes_completed():
    done = Beat(s.BEATS[0], (CONFESSION.text,))
    assert revise_advice(STORY, done) is s.BEATS[0]
    beats = (done, Beat(None), Beat(FIGHT), Beat(DIRECTION), Beat(s.BEATS[2]))
    assert derive_advice(STORY, beats, horizon=2) == (FIGHT,)
    assert derive_advice(STORY, beats) == (FIGHT, DIRECTION)
    with pytest.raises(ValueError, match="invalid_horizon"):
        derive_advice(STORY, beats, horizon=4)


@pytest.mark.parametrize("scope", (s.OTHER, s.BRANCH, s.EDITED, s.REWRITE))
def test_rejects_stale_advice(scope):
    foreign = replace(FIGHT, scope=scope)
    with pytest.raises(ValueError, match="scope_mismatch"):
        derive_advice(STORY, (Beat(foreign),))
    with pytest.raises(ValueError, match="scope_mismatch"):
        build_writing_parts(STORY, (foreign,))


def test_writing_categories_and_sources():
    parts = build_writing_parts(STORY, s.BEATS, viewpoint="第一人称", length="2000字",
                                title_format="第N章 标题", fanfic_setting="保留原作地名")
    assert len([p for p in parts if p.category == "format" and p.required]) == 4
    by_kind = {p.category: p for p in parts}
    assert by_kind["fact"].source == s.FIRST and "甲、乙" in by_kind["fact"].content
    assert by_kind["tendency"].source == s.FIRST and "未确认" in by_kind["tendency"].content
    assert by_kind["instruction"].required and by_kind["instruction"].source == "author"
    assert not by_kind["direction"].required and by_kind["direction"].source.scope == s.MAIN
    assert not any(s.BEATS[0].text in p.content for p in parts)
    assert not any(CONFESSION.text in p.content for p in parts if p.source == "system")
    assert any(STORY.instructions[0] in p.content for p in parts)


def test_no_advice_and_missing_evidence():
    parts = build_writing_parts(s.LEGACY)
    assert {p.category for p in parts} == {"writing", "gap"}
    assert "日常" in parts[0].content and "无需每章" in parts[0].content
    assert all(p.required for p in parts)
    assert build_writing_parts(s.LEGACY, (replace(FIGHT, conflict=True),)) == parts


def test_invalid_conditions():
    with pytest.raises(ValueError, match="invalid_condition"):
        Beat(FIGHT, "错误的单个字符串")


def test_selected_evidence_replaces_default_even_when_empty():
    parts = build_writing_parts(s.STORY, evidence_parts=(s.PART,))
    assert [p for p in parts if isinstance(p.source, s.Source)] == [s.PART]
    assert not any(isinstance(p.source, s.Source)
                   for p in build_writing_parts(s.STORY, evidence_parts=()))


def test_selected_evidence_rejects_wrong_sources():
    for source, error in (("author", "invalid_evidence"), ("system", "invalid_evidence"),
                          (s.Source(s.OTHER, s.FIRST.refs), "scope_mismatch"),
                          (s.Source(s.MAIN, s.CHAPTERS[1:]), "incomplete_evidence")):
        with pytest.raises(ValueError, match=error):
            build_writing_parts(s.STORY, evidence_parts=(replace(s.PART, source=source),))


@pytest.mark.parametrize("status", ("complete", "partial"))
def test_incomplete_chapter_is_not_used_as_fact(status):
    memory = replace(s.VIEW, evidence=(replace(DELTA, status=status),), gaps=s.CHAPTERS)
    story = replace(STORY, memory=memory)
    assert not any(p.category in ("fact", "tendency") for p in build_writing_parts(story))
    assert revise_advice(story, Beat(FIGHT, (CONFESSION.text,))) == FIGHT


def test_json_fact_supports_value_and_original_but_not_evidence():
    raw = '{"value":"甲已向乙坦白","evidence":"乙说我听见了"}'
    delta = replace(DELTA, facts=(Fact(raw), Fact("{损坏的记录")))
    story = replace(STORY, memory=replace(s.VIEW, evidence=(delta,)))
    assert revise_advice(story, Beat(FIGHT, (CONFESSION.text,))) is None
    assert revise_advice(story, Beat(FIGHT, (raw,))) is None
    assert revise_advice(story, Beat(FIGHT, ("乙说我听见了",))) == FIGHT
