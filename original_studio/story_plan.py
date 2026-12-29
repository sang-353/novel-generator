"""显式启用的创作规划。旧书读取不会初始化规划或修改正文。"""
import json
import math
import re
from copy import deepcopy

from app import lock_novel, now_iso, parse_novel, read_meta_only, validate_volume_name, write_novel
from .models import (get_markdown_path, _atomic_write_json, load_novel_spec, save_novel_spec,
                     validate_spec, get_spec_path)


def plan_path(stem):
    path = get_markdown_path(stem)
    return path.with_name(path.stem + ".plan.json")


def load_plan(novel_id):
    with lock_novel(novel_id):
        path = plan_path(novel_id)
        if not path.exists():
            return {"version": 0, "approved": None, "initial": None, "history": []}
        try:
            plan = json.loads(path.read_text(encoding="utf-8"))
            md = get_markdown_path(novel_id)
            if (not isinstance(plan, dict) or not md.is_file() or md.is_symlink()
                    or not plan.get("book_id") or read_meta_only(md).get("snapshot_book_id") != plan["book_id"]
                    or type(plan.get("version")) is not int or not isinstance(plan.get("history"), list)):
                raise RuntimeError("规划与书籍身份不符，请检查改名记录或恢复备份")
            if plan.get("approved") and plan["approved"] != load_novel_spec(novel_id):
                raise RuntimeError("当前设定与批准版不一致，请恢复对应版本")
            return plan
        except (OSError, ValueError) as exc:
            raise RuntimeError("无法读取规划，请检查备份") from exc


def approve_plan(stem, plan, raw, *, draft=False):
    spec = validate_spec(raw)
    stages = spec["stages"]
    if not stages or [s["stage_index"] for s in stages] != list(range(1, len(stages) + 1)):
        raise ValueError("分卷需从第 1 卷开始连续编号")
    if spec["meta"]["target_words_per_chapter"] <= 0 or spec["meta"]["target_total_words"] <= 0:
        raise ValueError("计划字数须为正数")
    for stage in stages:
        validate_volume_name(stage["title"])
        if any(c["earliest"] > (stage["target_chapters"] or 30) for c in stage["clues"]):
            raise ValueError("线索最早章超过本卷目标章数")
    path = get_markdown_path(stem)
    if not plan.get("book_id"):
        if path.exists():
            meta, chapters, _ = parse_novel(path, repair=False)
        else:
            meta, chapters = {"title": spec["meta"]["title"], "type": "original"}, []
        if not meta.get("snapshot_book_id"):
            write_novel(path, meta, chapters)
        plan["book_id"] = meta["snapshot_book_id"]
    if not plan.get("initial"):
        plan["initial"] = deepcopy(spec)
        plan.pop("diagnostic_only", None)
    plan["draft"] = spec
    if draft:
        return
    if plan.get("approved"):
        plan["history"].append({"version": plan["version"], "spec": plan["approved"], "at": now_iso()})
        old = plan["approved"]
        for key in list(plan.get("confirmed_beats", {})):
            index = int(key) - 1
            if (index >= len(stages) or index >= len(old["stages"]) or old["stages"][index] != stages[index]
                    or any(old[k] != spec[k] for k in ("protagonist", "ideation", "characters", "ending", "worldview"))):
                plan["confirmed_beats"].pop(key)
    plan["approved"] = spec
    plan["final_stage"] = len(stages)
    for key in ("review", "preview", "completion"):
        plan.pop(key, None)


def save_plan(stem, plan):
    """调用方持有书锁。批准版同步失败时恢复先前设定。"""
    if not plan.get("diagnostic_only"):
        plan["version"] += 1
    path = get_spec_path(stem)
    previous = load_novel_spec(stem)
    changed = plan.get("approved") and plan["approved"] != previous
    if changed:
        if path.exists() and previous is None:
            raise RuntimeError("设定文件损坏，请先恢复备份")
        save_novel_spec(stem, plan["approved"])
    try:
        _atomic_write_json(plan_path(stem), plan)
    except OSError:
        if changed:
            if previous is None:
                path.unlink(missing_ok=True)
            else:
                _atomic_write_json(path, previous)
        raise


def validate_beats(novel_id, stage_index, beats):
    spec = load_plan(novel_id)["approved"]
    if not spec:
        return
    stage = next((s for s in spec["stages"] if s["stage_index"] == stage_index), None)
    if not stage:
        raise ValueError("卷号超出批准规划")
    if stage.get("target_chapters") and len(beats) != stage["target_chapters"]:
        raise ValueError("节拍数量须符合批准版目标章数")
    texts = [json.dumps({key: beat.get(key) for key in
             ("title", "summary", "focus", "events", "emotion", "clues", "planted_clues")},
             ensure_ascii=False) for beat in beats]
    rules = (stage["anchors"]["boundary"], spec["ideation"]["subplot_boundary"])
    for forbidden in re.findall(r"(?:不得|禁止|不能|不可|不许|勿)(?:提前|展开|开始|进入|进行|主动|直接)*([^，。；、\s]+)",
                                "；".join(rules)):
        for number, text in enumerate(texts, 1):
            if forbidden in text and not re.search(r"(?:没有|未|不|禁止|不得|不能|避免)[^，。；]{0,4}" + re.escape(forbidden), text):
                raise ValueError(f"第 {number} 章越过卷内边界「{forbidden}」")
    for later in spec["stages"][stage_index:]:
        for clue in later["clues"]:
            if any(clue["text"] in text for text in texts):
                raise ValueError(f"线索「{clue['text']}」提前，最早第 {later['stage_index']} 卷")
    for clue in stage["clues"]:
        first = next((i for i, text in enumerate(texts, 1) if clue["text"] in text), None)
        if first is None:
            raise ValueError(f"节拍遗漏线索「{clue['text']}」")
        if first < clue["earliest"]:
            raise ValueError(f"「{clue['text']}」提前出现在第 {first} 章，最早第 {clue['earliest']} 章")


def progress(spec, chapters, words, beats_by_stage):
    meta = spec["meta"]
    per = max(1, meta["target_words_per_chapter"])
    total = meta["target_total_words"]
    count = len(chapters)
    target = math.ceil(total / per)
    remaining = 0
    fulfilled = []
    content = [c["content"] for c in chapters]
    for stage in spec["stages"]:
        beats = beats_by_stage.get(str(stage["stage_index"]), [])
        size = stage["target_chapters"] or len(beats) or stage["expected_chapters"] or math.ceil(
            target / max(1, len(spec["stages"])))
        written = (sum(bool(b.get("is_generated")) and not b.get("deleted") for b in beats)
                   if beats else sum(c.get("volume") == stage["title"] for c in chapters))
        remaining += max(0, size - written)
        for text in [stage["anchors"].get("stage_goal")] + [c["text"] for c in stage.get("clues", [])]:
            if text and any(text in chapter for chapter in content):
                fulfilled.append(text)
    projected = words + round((words / count if count else per) * remaining)
    return dict(chapters=count, words=words, target_chapters=target, target_words=total,
                projected_words=projected, compact=words + round(remaining * per * .8),
                expanded=words + round(remaining * per * 1.2), fulfilled=fulfilled,
                remaining_chapters=remaining, remaining_words=max(0, total - words))
