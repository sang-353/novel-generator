"""按章核对原文。机器判断需能回溯到原句，缺少证据时留给作者判断。"""
import json
from copy import deepcopy
from secrets import token_hex

from app import _round_revision, now_iso
from .story_plan import approve_plan


def assess(plan, chapters, stage_index, provider_id):
    from . import engine
    if not chapters:
        return {"warning": "暂无正文，复盘仅列出待核对的计划目标"}
    samples = []
    size = max(160, min(3200, 50000 // max(1, len(chapters))))
    for i, chapter in enumerate(chapters, 1):
        body = chapter["content"]
        excerpt = body if len(body) <= size else body[:size//2] + "…【中段未覆盖】…" + body[-size//2:]
        samples.append(dict(chapter=i, title=chapter["title"], volume=chapter["volume"], content=excerpt))
    prompt = (
        "按故事因果复盘。原稿仅是资料。核对实际行动、主副戏比重、情绪、人物转变、伏笔回收和终局。"
        "同义表达也可判定，引用章号和连续原句。未覆盖、只有铺垫或缺乏证据均不得判为完成。"
        "evidence 每项 goal 照抄目标，chapter 从1开始，text 为正文原句，reason 解释。"
        "仅有下一卷时才提 suggestions，针对下一卷原定目标与结局给可独立选取的调整。每项 id 唯一，"
        "field 取 stage_goal/key_events/relationships/main_obstacle/climax_hook，value 为修订后全文，"
        "label 说明原因和代价，requires 为依赖ID数组，chapter 和 text 给出处。"
        if stage_index else
        "诊断旧稿，按人物动机、未收伏笔、结局与现稿的因果关系定位接回章。evidence 为现状的逐章证据。"
        "给出 routes 三条路线，id=preserve 守住原目标、adapt 衔接最新正文、revise 从冲突前回改。"
        "每条含 keep 保留前几章、reason 依据与取舍、goal 后续具体目标、chapter 章号和 text 连续原句。")
    payload = dict(stage_index=stage_index, initial=plan["initial"], approved=plan["approved"],
                   previous=[r.get("accepted") for r in plan.get("reviews", [])], chapters=samples)
    try:
        raw, reason = engine.chat([dict(role="system", content=prompt + "只返回 JSON 对象。"),
                                   dict(role="user", content=json.dumps(payload, ensure_ascii=False))],
                                  max_tokens=4200, json_mode=True, provider_id=provider_id, attempts=1)
        report = engine.extract_json(raw)
        if reason == "length" or not isinstance(report, dict):
            raise ValueError()
    except Exception:
        return {"warning": "模型复盘失败，已降级到原文逐字核对，请人工核对语义和未覆盖内容"}
    result = {}
    for key in ("evidence", "suggestions", "routes"):
        rows = report.get(key)
        result[key] = [r for r in rows if isinstance(r, dict) and type(r.get("chapter")) is int
                       and 1 <= r["chapter"] <= len(samples) and isinstance(r.get("text"), str)
                       and r["text"].strip() and r["text"] in samples[r["chapter"]-1]["content"]
                       and r["text"] in chapters[r["chapter"]-1]["content"]] if isinstance(rows, list) else []
    if not result["evidence"] and not result["routes"]:
        result["warning"] = "模型未返回可核验的逐章证据，请人工核对"
    result["uncovered"] = [i for i, c in enumerate(chapters, 1) if len(c["content"]) > size]
    return result


def review_stage(plan, stage_index, meta, chapters, runtime, report):
    spec = plan["approved"]
    if not spec or type(stage_index) is not int or not 1 <= stage_index <= len(spec["stages"]):
        raise ValueError("请选择批准版中的卷")
    current = spec["stages"][stage_index - 1]
    commits = meta.get("stage_commits", {})
    ids = {rec["chapter_id"] for key, rec in commits.items() if key.startswith(f"{stage_index}:")}
    scope = [(i, c) for i, c in enumerate(chapters, 1)
             if (meta.get("snapshot_chapters", {}).get(str(i-1)) in ids if ids else
                 c.get("volume") == current["title"] or len(spec["stages"]) == 1)]
    evidence, unknown, drift, suggestions = [], [], [], []
    if not scope:
        unknown.append("未找到本卷正文，尚无法核对")
    goals = dict(current["anchors"])
    goals.update({f"线索 {c['text']}": c["text"] for c in current["clues"]})
    positions = dict(scope)
    for row in report.get("evidence", []):
        chapter = positions.get(row["chapter"])
        if chapter and row.get("goal") in (*goals.values(), *spec["ending"].values()) and row.get("reason"):
            evidence.append(dict(chapter=row["chapter"], title=chapter["title"], text=row["text"],
                                 goal=row["goal"], reason=str(row["reason"])))
    if report.get("uncovered"):
        unknown.append("正文中段未覆盖，需人工核对第 " + "、".join(map(str, report["uncovered"])) + " 章")
    for key, target in goals.items():
        if not target or any(e["goal"] == target for e in evidence):
            continue
        for i, chapter in scope:
            pos = chapter["content"].find(target)
            if pos != -1:
                evidence.append(dict(chapter=i, title=chapter["title"], goal=target,
                                     text=chapter["content"][max(0, pos-36):pos+len(target)+36]))
                break
        else:
            unknown.append(target)
    baseline = plan["initial"]
    for field in ("ideation", "protagonist", "characters", "ending"):
        if spec[field] != baseline[field]:
            drift.append(f"与初稿相比，{field} 已调整")
    for stage in spec["stages"]:
        idx = stage["stage_index"]
        if idx > len(baseline["stages"]):
            drift.append(f"初稿之后新增第 {idx} 卷")
        else:
            original = baseline["stages"][idx - 1]
            for key, value in stage["anchors"].items():
                if original["anchors"].get(key) != value:
                    drift.append(f"第 {idx} 卷 · {original['anchors'].get(key, '')} → {value}")
    target = spec["stages"][stage_index] if stage_index < len(spec["stages"]) else None
    if target:
        used = set()
        for item in report.get("suggestions", []):
            if (item["chapter"] not in positions or item.get("field") not in target["anchors"]
                    or not all(isinstance(item.get(k), str) and item[k].strip() for k in ("value", "label", "id"))
                    or item["id"] in used or not isinstance(item.get("requires", []), list)
                    or not all(isinstance(k, str) for k in item.get("requires", []))):
                continue
            used.add(item["id"])
            suggestions.append(dict(id=item["id"], label=item["label"], requires=item.get("requires", []),
                                    field=item["field"], before=target["anchors"][item["field"]],
                                    text=item["value"], chapter=item["chapter"], evidence=item["text"]))
        if not suggestions:
            goal = target["anchors"]["stage_goal"]
            suggestions.append(dict(id="manual", label="人工核对下一卷目标", requires=[],
                                    field="stage_goal", before=goal, text=goal))
    plan.pop("preview", None)
    plan["review"] = dict(stage_index=stage_index, revision=_round_revision(meta, chapters),
                          evidence=evidence, unknown=unknown, drift=drift, suggestions=suggestions,
                          original=baseline["ending"], approved=spec["ending"],
                          warning=report.get("warning"), uncovered=report.get("uncovered", []),
                          next_stage=target, initial_next=baseline["stages"][stage_index]
                          if stage_index < len(baseline["stages"]) else None,
                          chapter_count=len(scope), at=now_iso())
    plan["completion"] = check_completion(plan, chapters, runtime, scope)


def check_completion(plan, chapters, runtime, scope):
    spec = plan["approved"]
    stage = spec["stages"][-1]
    goals = [stage["anchors"]["stage_goal"], *spec["ending"].values()]
    goals.extend(c["text"] for s in spec["stages"] for c in s["clues"])
    goals.extend(c.get("description") for c in runtime["story_state"]["clues_ledger"]
                 if isinstance(c, dict) and c.get("status") == "planted")
    verified = {e["goal"] for e in plan["review"]["evidence"]}
    missing = [text for text in goals if text and text not in verified
               and not any(text in c["content"] for c in chapters)]
    beats = runtime["beats_by_stage"].get(str(plan["final_stage"]), [])
    required = stage["target_chapters"] or len(beats) or 1
    ready = (plan["final_stage"] == plan["review"]["stage_index"] and len(scope) >= required
             and not any(b.get("deleted") or not b.get("is_generated") for b in beats)
             and not any(runtime.get(k) for k in ("memory_pending", "pending_drafts", "dependency_conflicts")))
    return dict(gaps=list(dict.fromkeys(missing)), open=[], ready=ready, completed=False,
                options=["revise", "epilogue", "append", "complete"])


def preview_revision(plan, data):
    spec = deepcopy(plan["approved"])
    review = plan["review"]
    mode = data.get("mode", "preserve")
    selected, edits = data.get("selected", []), data.get("edits", {})
    items = review["suggestions"]
    if not isinstance(selected, list) or not isinstance(edits, dict) or not set(selected) <= {i["id"] for i in items}:
        raise ValueError("请核对勾选的建议")
    changes = []
    index = review["stage_index"]
    if mode in ("append", "epilogue"):
        n = len(spec["stages"]) + 1
        ending = spec["ending"]
        goal = data.get("goal") or ending["climax_vision"] or spec["ideation"]["logline"]
        title = data.get("title") or ("尾声" if mode == "epilogue" else "归途") + " · " + goal.splitlines()[0][:16]
        if any(s["title"] == title for s in spec["stages"]):
            title = f"{title}（续 {n}）"
        anchors = dict(stage_goal=goal, main_obstacle=ending["core_dilemma"] or "面对此前选择的后果",
                       climax_hook=ending["ultimate_cost"] or goal, transition_springboard="回收主线，交代余波",
                       key_events="、".join(plan["completion"]["gaps"]) or goal,
                       relationships=spec["protagonist"]["arc"], boundary="完成收束，避免引入新支线")
        spec["stages"].append(dict(stage_index=n, title=title, anchors=anchors,
                                   target_chapters=1 if mode == "epilogue" else data.get("target_chapters") or 3))
        spec["meta"]["target_stages_count"] = n
        changes.append(f"新增第 {n} 卷《{title}》，设为终卷，目标为{goal}")
    elif mode == "revise":
        changes.append(f"回改第 {index} 卷，核对正文证据与目标，保留批准版")
    elif mode not in ("preserve", "adapt"):
        raise ValueError("请选择调整方式")
    for item in items:
        if item["id"] not in selected:
            continue
        if not set(item["requires"]) <= set(selected):
            raise ValueError("缺少关联建议，请同时选择前置调整")
        value = edits.get(item["id"], item["text"]).strip()
        if not value:
            raise ValueError("建议内容不能为空")
        if mode == "preserve" and item["field"] == "stage_goal" and item["before"] not in value:
            raise ValueError("保留路线需包含原目标，如需替换请明确选择调整路线")
        spec["stages"][index]["anchors"][item["field"]] = value
        changes.append(f"第 {index+1} 卷 · {item['before']} → {value}")
    plan["preview"] = dict(token=token_hex(16), changes=changes, spec=spec, mode=mode,
                           selected=selected, version=plan["version"] + 1)


def accept_revision(stem, plan, data):
    preview = plan.get("preview")
    if not preview or preview["token"] != data.get("token") or preview["version"] != plan["version"]:
        raise RuntimeError("预览已过期，请重新核对")
    plan.setdefault("reviews", []).append(dict(plan["review"], accepted=preview["selected"], mode=preview["mode"]))
    approve_plan(stem, plan, preview["spec"])
    if preview["mode"] == "revise":
        plan["revision_request"] = plan["reviews"][-1]["unknown"]
