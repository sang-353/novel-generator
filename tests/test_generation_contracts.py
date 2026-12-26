"""阶段一只验证数据契约，不假设四组已经实现生成策略。"""
from dataclasses import FrozenInstanceError, replace

import pytest

from generation_core.contracts import CONTRACT_VERSION, Fact, MemoryView, Source, VisibleStory
from tests import generation_samples as s


def test_frozen_contract_and_order():
    assert s.MAIN.version == CONTRACT_VERSION == 1
    assert s.STORY.refs == s.CHAPTERS
    assert s.STORY.instructions == ("保留第一人称",)
    with pytest.raises(FrozenInstanceError):
        s.MAIN.branch_id = "other"
    assert replace(s.MAIN, chapters=s.CHAPTERS[::-1]).visible_refs == s.CHAPTERS[::-1]


@pytest.mark.parametrize("fields", [
    {"version": 2}, {"version": True}, {"branch_id": " "}, {"book_id": ""},
    {"mode": "unsupported"}, {"chapters": (("a", ""),)},
    {"chapters": (("a", "v1"), ("a", "v2"))}, {"chapters": list(s.CHAPTERS)},
    {"start_para": -1}, {"start_para": True}, {"rewrite_at": 1},
    {"mode": "rewrite"}, {"mode": "rewrite", "rewrite_at": 0},
    {"mode": "rewrite", "rewrite_at": 4},
])
def test_invalid_scope(fields):
    with pytest.raises(ValueError):
        replace(s.MAIN, **fields)


def test_visible_references_and_cutoff():
    assert s.MAIN.start_para == 0
    assert s.ORIGINAL[:s.BRANCH.start_para] == ("甲收到信。", "乙还不知情。")
    assert s.REWRITE.visible_refs == s.CHAPTERS[:1]
    assert replace(s.REWRITE, rewrite_at=1).visible_refs == ()
    for refs in ((), s.CHAPTERS[1:2], s.CHAPTERS[2:], (("c1", "old"),)):
        with pytest.raises(ValueError, match="invalid_source"):
            Source(s.REWRITE, refs)


@pytest.mark.parametrize("scope", [
    s.OTHER, s.BRANCH, s.EDITED, s.REWRITE, replace(s.MAIN, start_para=2),
    replace(s.MAIN, branch_id="branch"), replace(s.MAIN, chapters=s.CHAPTERS[::-1]),
])
def test_material_cannot_cross_scope(scope):
    assert s.BOOKS[0][1] == s.BOOKS[1][1]
    foreign = Source(scope, scope.visible_refs[:1])
    with pytest.raises(ValueError, match="scope_mismatch"):
        replace(s.STORY, profile=foreign)
    with pytest.raises(ValueError, match="scope_mismatch"):
        replace(s.VIEW, evidence=(replace(s.RETRY, source=foreign),))
    with pytest.raises(ValueError, match="scope_mismatch"):
        replace(s.PROMPT, parts=(replace(s.PART, source=foreign),))


def test_legacy_and_retry_evidence():
    assert s.LEGACY.profile is None
    assert s.LEGACY.memory.gaps == s.CHAPTERS
    assert s.VIEW.gaps == s.CHAPTERS[1:]
    assert s.RETRY.facts[0].known_by == ("甲",)
    assert s.RETRY.facts[0].clue_id == "letter"
    assert s.RETRY.end == len(s.BODY)
    assert VisibleStory(MemoryView(s.REWRITE, (), s.CHAPTERS[:1])).refs == s.CHAPTERS[:1]
    for delta in (s.FAILED, s.PARTIAL):
        assert MemoryView(s.MAIN, (delta,), s.CHAPTERS).gaps == s.CHAPTERS
        with pytest.raises(ValueError, match="unreported_gap"):
            replace(s.VIEW, evidence=(delta,))
    with pytest.raises(ValueError, match="invalid_gap"):
        replace(s.VIEW, gaps=(("c2", "old"),))


@pytest.mark.parametrize("fields", [
    {"start": -1}, {"end": 0}, {"start": 1}, {"end": 2}, {"chapter_length": 1}, {"status": "unknown"}, {"status": "failed"},
    {"source": Source(s.MAIN, s.CHAPTERS)}, {"facts": ["bad"]},
])
def test_invalid_delta(fields):
    with pytest.raises(ValueError):
        replace(s.RETRY, **fields)


def test_fact_and_plan_categories():
    assert Fact("两人决裂", kind="relationship").known_by == ()
    with pytest.raises(ValueError):
        Fact("线索缺少标识", kind="clue")
    assert tuple(b.origin for b in s.BEATS) == ("completed", "locked", "automatic")
    assert replace(s.BEATS[1], conflict=True).conflict
    with pytest.raises(ValueError):
        replace(s.BEATS[0], origin="unknown")


@pytest.mark.parametrize("fields", [
    {"tokens": (-1,)}, {"input_limit": 1}, {"tokens": (True,)}, {"tokens": ()},
    {"measurement": "unknown"}, {"messages": (("tool", "secret"),)},
    {"messages": ()}, {"dropped": (("reason",),)},
])
def test_invalid_prompt(fields):
    with pytest.raises(ValueError):
        replace(s.PROMPT, **fields)


def test_mock_services_and_privacy():
    services = s.mock_services()
    assert services.store.load_memory(s.MAIN) is None
    assert services.model(s.PROMPT.messages) == "合成正文"
    assert services.count_tokens(s.PART.content) == sum(s.PROMPT.tokens)
    assert s.PROMPT.measurement == "estimated"
    assert replace(s.PROMPT, measurement="exact").measurement == "exact"
    assert s.LETTER.text not in repr(s.PROMPT)
    assert s.LETTER.text not in repr(s.STORY)
    assert s.BEATS[0].text not in repr(s.BEATS)
    services.check_cancelled.side_effect = InterruptedError
    with pytest.raises(InterruptedError):
        services.check_cancelled()
    s.mock_services().model.assert_not_called()
    with pytest.raises(ValueError, match="invalid_services"):
        replace(services, store=None)
