"""输入为宿主已按来源裁界的完整章，输出仅本次新增或重试的分块。"""
import json

from .contracts import Fact, MemoryDelta, MemoryView, Services, Source

_PROMPT = """只返回 JSON 数组，每项为已发生事实。kind 为 event、character、relationship、clue。
value 是事实，evidence 必须是本段逐字证据，known_by 为明确知情者数组，未知填 []。
人物和关系还需 subject（稳定姓名或关系双方）、field（稳定特征名、当前动机、伤势等单一字段），
关系变化须给出 reason。伏笔需 clue_id 和 action（open 或 resolve），仅明确兑现时可 resolve，
evidence 必须展示兑现过程，禁止仅引用关键词。忽略未来计划和缺失字段，无事实返回 []。"""


def _facts(reply, text):
    rows = json.loads(reply)
    if isinstance(rows, dict):
        rows = rows.get("facts")
    if not isinstance(rows, list):
        raise ValueError("invalid_response")
    valid = False
    for row in rows:
        if not isinstance(row, dict):
            continue
        kind = row.get("kind")
        if kind not in ("event", "character", "relationship", "clue"):
            continue
        keys = ["value", "evidence"]
        if kind in ("character", "relationship"):
            keys += ["subject", "field"]
        if kind == "relationship":
            keys.append("reason")
        if kind == "clue":
            keys.append("action")
            if row.get("action") not in ("open", "resolve"):
                continue
        data = {k: row[k].strip() for k in keys if isinstance(row.get(k), str) and row[k].strip()}
        if len(data) != len(keys) or data["evidence"] not in text:
            continue
        known = row.get("known_by", [])
        if not isinstance(known, list) or not all(isinstance(name, str) and name.strip() for name in known):
            continue
        clue_id = row.get("clue_id") if kind == "clue" else ""
        if kind == "clue" and not (isinstance(clue_id, str) and clue_id.strip()):
            continue
        valid = True
        yield Fact(json.dumps(data, ensure_ascii=False), tuple(known), kind, clue_id)
    if rows and not valid:
        raise ValueError("missing_evidence")


def _spans(text, limit):
    start = 0
    while start < len(text):
        end = min(start + limit, len(text))
        if end < len(text):
            end = text.rfind("\n", start, end) + 1 or end
        yield start, end
        start = end


def extract_delta(source: Source, text: str, services: Services, previous: MemoryView | None = None,
                  *, limit: int = 1500) -> tuple[MemoryDelta, ...]:
    """按段分块，超长段硬切。失败保留区间，重试沿用原分块。"""
    if len(source.refs) != 1 or not text or type(limit) is not int or limit < 1:
        raise ValueError("invalid_chapter")
    if previous and previous.scope != source.scope:
        raise ValueError("scope_mismatch")
    old = [d for d in previous.evidence if d.source == source] if previous else []
    if any(d.chapter_length != len(text) for d in old):
        raise ValueError("length_mismatch")
    spans = {(d.start, d.end): d.status for d in old}
    result = []
    start = 0
    pending = []
    for (a, b), status in sorted(spans.items()):
        pending.extend((start+i, start+j) for i, j in _spans(text[start:a], limit))
        if status == "failed" or (status == "partial" and b-a == len(text)):
            pending.append((a, b))
        start = b
    pending.extend((start+i, start+j) for i, j in _spans(text[start:], limit))
    for a, b in pending:
        services.check_cancelled()
        part = text[a:b]
        try:
            reply = services.model((("system", _PROMPT), ("user", part)))
            facts = tuple(dict.fromkeys(_facts(reply, part)))
            status = "complete" if b-a == len(text) else "partial"
        except Exception:
            facts, status = (), "failed"
        services.check_cancelled()
        result.append(MemoryDelta(source, a, b, len(text), status, facts))
    return tuple(result)
