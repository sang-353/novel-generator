import hashlib
from dataclasses import replace
from unittest.mock import Mock, call

import pytest

from generation_core.contracts import Fact, MemoryDelta, MemoryView, Source
from generation_core.style import select_style_samples
from generation_core.timeline import build_visible_story, profile_key
from tests import generation_samples as s


def snapshot(*texts):
    refs = tuple((f"c{i}", hashlib.sha256(t.encode()).hexdigest()) for i, t in enumerate(texts))
    return replace(s.BRANCH, chapters=refs), dict(zip(refs, texts))


def build(scope, texts, **kwargs):
    return build_visible_story(scope, lambda book, branch, ref: texts[ref],
                               original_ref=scope.chapters[0], **kwargs)


@pytest.mark.parametrize("sep", ["\n", "\n\n"])
def test_cut_before_every_consumer(sep):
    original = sep.join(s.ORIGINAL)
    scope, texts = snapshot(original, "甲回了信。")
    material = build(scope, texts, instructions=("让乙先拆信",))
    assert texts[scope.chapters[0]] == original
    assert material.story.instructions == ("让乙先拆信",)
    assert material.story.refs == scope.chapters
    assert [material.read_visible(r) for r in scope.visible_refs] == ["\n\n".join(s.ORIGINAL[:2]), "甲回了信。"]
    assert "FUTURE_ONLY" not in repr(material)
    assert all("FUTURE_ONLY" not in p.content for p in select_style_samples(material))
    assert build(replace(scope, start_para=0), texts).chapters[0][1] == original
    with pytest.raises(ValueError, match="invalid_start"):
        build(replace(scope, start_para=4), texts)


def test_profile_provenance_and_legacy():
    scope, texts = snapshot("\n".join(s.ORIGINAL))
    key = profile_key(build(scope, texts))
    source = Source(scope, scope.chapters)
    assert build(scope, texts, profile=source, cached_key=key).story.profile == source
    assert build(scope, texts, profile=source).story.profile is None
    assert build(scope, texts, profile={"title": "旧信"}, cached_key=key).story.profile is None
    for other in (replace(scope, book_id=s.OTHER.book_id), replace(scope, branch_id="main"),
                  replace(scope, mode="continuation"), replace(scope, start_para=0)):
        old_key = profile_key(build(other, texts))
        assert old_key != key
        assert build(scope, texts, profile=source, cached_key=old_key).story.profile is None
        assert build(scope, texts, profile=Source(other, other.chapters), cached_key=key).story.profile is None


def test_exclude_target_before_read():
    scope, texts = snapshot("\n".join(s.ORIGINAL), "二", "三", "四", "FIFTH", "SIXTH")
    scope = replace(scope, mode="rewrite", rewrite_at=5)
    reader = Mock(side_effect=lambda book, branch, ref: texts[ref])
    material = build_visible_story(scope, reader, original_ref=scope.chapters[0])
    assert reader.call_args_list == [call(scope.book_id, scope.branch_id, r) for r in scope.chapters[:4]]
    assert material.story.refs == scope.chapters[:4]
    assert material.story.memory.gaps == scope.chapters[:4]
    for ref in scope.chapters[4:]:
        with pytest.raises(ValueError, match="invisible_chapter"):
            material.read_visible(ref)
    assert not build(replace(scope, rewrite_at=1), texts).chapters


def test_memory_rejects_full_archive_lengths_and_stale_scopes():
    original = "\n".join(s.ORIGINAL)
    scope, texts = snapshot(original)
    source = Source(scope, scope.chapters)
    n = len("\n\n".join(s.ORIGINAL[:2]))
    valid = MemoryDelta(source, 0, n, n, "complete", (s.LETTER,))
    memory = MemoryView(scope, (valid,), ())
    assert build(scope, texts, memory=memory).story.memory == memory
    stale = MemoryDelta(source, 0, len(original), len(original), "complete", (Fact("FUTURE_ONLY"),))
    for view in (MemoryView(scope, (stale,), ()), s.VIEW):
        assert build(scope, texts, memory=view).story.memory == MemoryView(scope, (), scope.chapters)


def test_revision_and_archive_checks():
    scope, texts = snapshot("\n".join(s.ORIGINAL), "本分支")
    with pytest.raises(ValueError, match="revision_mismatch"):
        build(scope, {**texts, scope.chapters[1]: "其他分支"})
    with pytest.raises(ValueError, match="invalid_original"):
        build_visible_story(scope, Mock(), original_ref=scope.chapters[1])
    with pytest.raises(ValueError, match="missing_original"):
        build_visible_story(scope, Mock(), original_ref=None)
    assert build(scope, {r: t.replace("\n", "\r\n") for r, t in texts.items()}) == build(scope, texts)


def test_style_ranking_dedup_and_provenance():
    scope, texts = snapshot("旧景\n甲说：“好。”\nFUTURE_ONLY", "甲在雨里说：“走。”\n旧景\n刚写的正文")
    material = build(scope, texts)
    samples = select_style_samples(material, characters=("甲",), scene_terms=("雨",), recent="刚写的正文", limit=5)
    assert [p.content for p in samples] == ["甲在雨里说：“走。”", "甲说：“好。”", "旧景"]
    assert [p.category for p in samples] == ["voice", "voice", "style"]
    assert samples[0].source == Source(scope, scope.chapters[1:])
    assert all(not p.required for p in samples)
    assert select_style_samples(material, limit=0) == ()
    assert len(select_style_samples(material, limit=1, max_chars=2)[0].content) == 2
    with pytest.raises(ValueError, match="invalid_sampling"):
        select_style_samples(material, limit=-1)


def test_title_only_has_no_facts_or_samples():
    scope = replace(s.BRANCH, chapters=(), start_para=0)
    material = build_visible_story(scope, Mock(), original_ref=None, instructions=("保留第一人称",))
    assert material.story.memory.evidence == select_style_samples(material) == ()
    assert material.story.profile is None
    assert material.story.instructions == ("保留第一人称",)
