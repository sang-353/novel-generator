"""D 组独立验收，计量器和输入均为合成样例。"""
from dataclasses import replace

import pytest

from generation_core.budget import build_messages, measure_usage
from generation_core.context import collect_recent, rank_evidence
from generation_core.contracts import ContextPart, Fact, MemoryView, Source
from tests import generation_samples as s


def build(parts, **kwargs):
    options = dict(window=9100, output=1000, margin=100, count_tokens=len)
    options.update(kwargs)
    return build_messages(s.MAIN, parts, **options)


@pytest.mark.parametrize("size", [10, 100, 1000])
def test_long_book_constant_budget(size):
    refs = tuple((str(i), "v1") for i in range(size))
    scope = replace(s.MAIN, chapters=refs)
    deltas = tuple(replace(s.RETRY, source=Source(scope, (ref,)),
                           facts=(s.LETTER if i == 2 else Fact(f"闲人{i}"),))
                   for i, ref in enumerate(refs))
    view = MemoryView(scope, deltas, ())
    ranked = rank_evidence(view, characters=("甲",))
    assert len(ranked) == 1 and ranked[0].source.refs == (refs[2],)
    calls = []

    def read(ref):
        calls.append(ref)
        return "雪" * 2996 + ("最后灯火" if ref == refs[-1] else "之前灯火")

    recent = collect_recent(scope, read, max_chars=9000)
    assert calls == list(reversed(refs[-3:]))
    bundle = build_messages(scope, ranked + recent, window=9100, output=1000,
                            margin=100, count_tokens=s.mock_services().count_tokens)
    text = "".join(body for _, body in bundle.messages)
    assert text.endswith("最后灯火") and "旧信" in text and "闲人" not in text
    assert "已确认知情者：甲" in text
    assert sum(bundle.tokens) <= bundle.input_limit == 8000
    assert sum(bundle.tokens) == 3 + sum(4 + len(r) + len(t) for r, t in bundle.messages)


def test_rank_relevance_projection_and_absent_evidence():
    facts = (s.LETTER, Fact("甲信任乙", kind="relationship"), Fact("北城有雾"), Fact("丙离开"))
    view = replace(s.VIEW, evidence=(replace(s.RETRY, facts=facts),))
    parts = rank_evidence(view, characters=("甲",), places=("北城",), clue_ids=("letter",))
    assert [p.category for p in parts] == ["clue", "relationship", "event"]
    assert rank_evidence(view, topics=("旧信",), current=()) == ()
    projected = ((s.FIRST, s.LETTER),)
    assert rank_evidence(view, characters=("甲",), places=("北城",), clue_ids=("letter",),
                         current=projected) == parts[:1]
    assert rank_evidence(view, topics=("旧信",), current=projected) == (replace(parts[0], priority=65),)
    assert not rank_evidence(replace(view, gaps=s.CHAPTERS), characters=("甲",))
    with pytest.raises(ValueError, match="invalid_evidence"):
        rank_evidence(view, current=((s.FIRST, Fact("编造")),))


def test_recent_order_and_rewrite():
    bodies = dict(zip(s.CHAPTERS, ("ABCDEFG", "123", "尾声")))
    parts = collect_recent(s.MAIN, bodies.get, max_chars=7, tail_chars=1)
    assert [p.content for p in parts] == ["FG", "123", "尾", "声"]
    assert [p.required for p in parts] == [False, False, False, True]
    assert collect_recent(s.REWRITE, bodies.get, max_chars=4)[0].content == "DEFG"
    with pytest.raises(ValueError):
        collect_recent(s.MAIN, bodies.get, max_chars=0)


def test_retry_and_sofar_are_mandatory():
    rule = ContextPart("writing", "system", 60, True, "创作")
    style = ContextPart("style", s.FIRST, 5, False, "空" * 200)
    bundle = build((s.PART, style, rule, s.PART), window=1200, retry="避免雷同", sofar="未完")
    assert bundle.messages[:2] == (("system", "创作"), ("user", s.LETTER.text))
    assert bundle.messages[2:4] == (("user", "避免雷同"), ("assistant", "未完"))
    assert bundle.messages[-1][0] == "user"
    assert set(bundle.dropped) == {("clue", "duplicate"), ("style", "budget")}
    with pytest.raises(ValueError, match="required_over_budget"):
        build((rule,), window=1200, sofar="甲" * 99)


def test_exact_and_measured_are_distinct():
    bundle = build((s.PART,), count_messages=lambda msgs: 12 + sum(len(m[1]) for m in msgs))
    assert bundle.measurement == "exact"
    assert sum(bundle.tokens) == len(s.LETTER.text) + 12
    assert measure_usage(bundle)["actual_input"] is None
    info = measure_usage(bundle, {"prompt_tokens": 44, "completion_tokens": 23, "text": "secret"})
    assert (info["actual_input"], info["actual_output"]) == (44, 23)
    assert info["by_category"] == {"clue": sum(bundle.tokens)}
    assert "secret" not in str(info) and s.LETTER.text not in str(info)


@pytest.mark.parametrize("options", [{"window": 1100}, {"output": 0}, {"margin": -1},
                                     {"count_tokens": lambda _: -1}, {"count_messages": lambda _: True}])
def test_bad_budget(options):
    with pytest.raises(ValueError):
        build((s.PART,), **options)


def test_foreign_optional_part_rejected_even_if_over_budget():
    foreign = Source(s.OTHER, s.CHAPTERS[:1])
    with pytest.raises(ValueError, match="scope_mismatch"):
        build((s.PART, replace(s.PART, source=foreign, required=False, content="X" * 9000)))
