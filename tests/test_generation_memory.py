"""只用合成章节与模型替身。"""
from dataclasses import replace
from functools import reduce
import json

import pytest

from generation_core.contracts import Source
from generation_core.memory import apply_delta, current_facts, get_memory_view, invalidate_from, progress
from generation_core.memory_extract import extract_delta
from tests import generation_samples as s


def chapter(scope, n):
    return Source(scope, (scope.chapters[n-1],))


def add(view, n, text, *rows):
    services = s.mock_services()
    services.model.return_value = json.dumps(rows)
    return reduce(apply_delta, extract_delta(chapter(view.scope, n), text, services, view), view)


def row(value, kind="event", **extra):
    return dict(value=value, evidence=value, known_by=["甲"], kind=kind, **extra)


def test_tail_gap_repair_and_idempotence():
    scope = replace(s.MAIN, chapters=tuple((f"id{i}", "v1") for i in range(1, 13)))
    view = get_memory_view(scope)
    services = s.mock_services()

    def model(messages):
        part = messages[-1][1]
        if part.endswith("唯一事件06"):
            raise TimeoutError
        return json.dumps([row(part[-6:])]*2 if "唯一事件" in part else [])

    services.model.side_effect = model
    for n in range(1, 13):
        text = ("文"*999 + "\n")*2 + "文"*994 + f"唯一事件{n:02}"
        assert len(text) == 3000
        deltas = extract_delta(chapter(scope, n), text, services, view)
        assert "".join(text[d.start:d.end] for d in deltas) == text
        view = reduce(apply_delta, deltas, view)
    assert progress(view) == 5 and view.gaps == (scope.chapters[5],)
    assert len(current_facts(view)) == 11
    services.model.reset_mock()
    services.model.side_effect = None
    services.model.return_value = json.dumps([row("唯一事件06")])
    text = text[:-2] + "06"
    retry = extract_delta(chapter(scope, 6), text, services, view, limit=20)
    services.model.assert_called_once()
    assert services.model.call_args.args[0][-1][1] == text[2000:]
    view = reduce(apply_delta, retry, view)
    assert progress(view) == 12 and not view.gaps
    assert reduce(apply_delta, retry, view) == view
    assert extract_delta(chapter(scope, 6), text, services, view) == ()
    assert [(src.refs[0], f.known_by, json.loads(f.text)["value"]) for src, f in current_facts(view)] == [
        (ref, ("甲",), f"唯一事件{i:02}") for i, ref in enumerate(scope.chapters, 1)]
    services.store.save_memory.assert_not_called()


def test_long_range_state():
    scope = replace(s.MAIN, chapters=tuple((str(i), "v1") for i in range(1, 81)))
    view = get_memory_view(scope)
    injury = row("左手骨折", "character", subject="甲", field="伤势")
    trait = row("内向", "character", subject="甲", field="性格")
    motive = row("寻医", "character", subject="甲", field="动机")
    for i in range(1, 80):
        view = add(view, i, "左手骨折，内向，寻医", *([injury, trait, motive] if i == 3 else []))
    assert current_facts(view)[0][0] == chapter(scope, 3)
    assert progress(view) == 79
    edited = replace(scope, chapters=scope.chapters[:2] + (("3", "v2"),) + scope.chapters[3:])
    assert not current_facts(invalidate_from(view, edited))
    assert progress(invalidate_from(view, edited)) == 2
    recovered = row("骨折痊愈", "character", subject="甲", field="伤势")
    view = add(view, 80, "骨折痊愈", recovered)
    assert {(src.refs[0][0], json.loads(f.text)["value"]) for src, f in current_facts(view)} == {
        ("3", "内向"), ("3", "寻医"), ("80", "骨折痊愈")}


def test_clues_plans_relationship():
    letter = row("藏信", "clue", clue_id="C", action="open")
    view = add(get_memory_view(s.MAIN), 1, "藏信", letter, row("明天拆信", "plan"))
    view = add(view, 2, "信，因误会疏远", row("信"), row("疏远", "relationship", reason="误会",
                                                       subject="甲乙", field="关系"))
    assert len(current_facts(view)) == 3
    assert json.loads(current_facts(view)[0][1].text)["action"] == "open"
    resolution = row("信已拆开", "clue", clue_id="C", action="resolve")
    bad = add(view, 3, "信", resolution)
    assert progress(bad) == 2 and current_facts(bad) == current_facts(view)
    other = add(view, 3, "信已拆开", dict(resolution, clue_id="D"))
    assert current_facts(other) == current_facts(view)
    done = add(view, 3, "信已拆开", resolution)
    assert json.loads(current_facts(done)[0][1].text)["action"] == "resolve"


@pytest.mark.parametrize("scope,count", [
    (s.OTHER, 0), (s.BRANCH, 0), (replace(s.MAIN, start_para=1), 0), (s.REWRITE, 1), (s.EDITED, 1),
    (replace(s.MAIN, chapters=s.CHAPTERS[:1]+s.CHAPTERS[2:]), 1),
    (replace(s.MAIN, chapters=s.CHAPTERS[:1]+s.CHAPTERS[:0:-1]), 1)])
def test_invalidate_and_restore(scope, count):
    view = reduce(lambda v, i: add(v, i, "甲"), range(1, 4), get_memory_view(s.MAIN))
    changed = get_memory_view(scope, view)
    assert progress(changed) == count
    assert progress(invalidate_from(changed, s.MAIN)) == count
    with pytest.raises(ValueError):
        apply_delta(changed, s.RETRY)


@pytest.mark.parametrize("reply", ["not JSON", "{}", "[null]", '[{"kind":"character"}]'])
def test_failure_cancel_and_partial(reply):
    services = s.mock_services()
    services.model.return_value = reply
    failed, = extract_delta(s.FIRST, s.BODY, services)
    assert failed.status == "failed" and not failed.facts
    partial = apply_delta(s.LEGACY.memory, s.PARTIAL)
    assert progress(partial) == 0 and not current_facts(partial)
    assert apply_delta(partial, s.RETRY) == s.VIEW
    services.check_cancelled.side_effect = RuntimeError("cancel")
    with pytest.raises(RuntimeError, match="cancel"):
        extract_delta(s.FIRST, s.BODY, services)


def test_keyword_is_not_resolution():
    opened = row("密钥", "clue", clue_id="K", action="open")
    view = add(get_memory_view(s.MAIN), 1, "密钥", opened)
    repeated = add(view, 2, "再提密钥", dict(opened, action="resolve"))
    assert current_facts(view) == current_facts(repeated)


def test_out_of_order_missing_middle_and_conflicts():
    services = s.mock_services()
    services.model.return_value = "[]"
    first, middle, last = extract_delta(s.FIRST, "甲乙丙丁戊己", services, limit=2)
    view = reduce(apply_delta, [last, first], s.LEGACY.memory)
    assert progress(view) == 0
    with pytest.raises(ValueError, match="overlapping"):
        apply_delta(view, replace(middle, start=1))
    with pytest.raises(ValueError, match="length"):
        apply_delta(view, replace(middle, chapter_length=7))
    assert extract_delta(s.FIRST, "甲乙丙丁戊己", services, view) == (middle,)
    assert progress(apply_delta(view, middle)) == 1
