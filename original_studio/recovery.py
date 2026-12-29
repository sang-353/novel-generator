"""旧稿诊断与分支。分支复制正文并重新分配身份与记忆来源。"""
from copy import deepcopy
import json

import app
from .models import (get_markdown_path, get_runtime_path, get_spec_path, load_novel_spec,
                     load_novel_runtime, save_novel_runtime)
from .story_plan import approve_plan, load_plan, plan_path, save_plan


def diagnose(stem, meta, chapters, assessment=None):
    assessment = assessment or {}
    routes = [
        ("preserve", "守住原目标", "延续主题与结局，先补齐已有承诺", "需处理已发生的偏移"),
        ("adapt", "顺应现稿", "沿末章事实重新设置下一卷起点", "需重新核对终局和人物动机"),
        ("revise", "回改前文", "定位目标缺失的章节后在副本中修改", "改写后需复核依赖与记忆"),
    ]
    volumes = list(dict.fromkeys(c["volume"] for c in chapters))
    tail = chapters[-1]["content"][-180:] if chapters else ""
    spec = load_novel_spec(stem)
    goals = [s["anchors"]["stage_goal"] for s in spec["stages"]] if spec else []
    missing = [g for g in goals if g and not any(g in c["content"] for c in chapters)]
    choices = []
    for key, label, benefit, cost in routes:
        row = next((r for r in assessment.get("routes", []) if r.get("id") == key
                    and type(r.get("keep")) is int and 0 <= r["keep"] <= len(chapters)
                    and all(isinstance(r.get(k), str) and r[k].strip() for k in ("reason", "goal"))), {})
        keep = row.get("keep", len(chapters))
        choices.append(dict(id=key, label=label, benefit=benefit, cost=cost, keep=keep,
                            discard=len(chapters) - keep, calls=keep,
                            reason=row.get("reason", "未获得可靠接回位置，保留全部正文"),
                            goal=row.get("goal", ""), chapter=row.get("chapter"), text=row.get("text")))
    return dict(revision=app._round_revision(meta, chapters), chapters=len(chapters), volumes=volumes,
                evidence=assessment.get("evidence") or ([dict(chapter=len(chapters), title=chapters[-1]["title"],
                                                               goal="末章现状", text=tail)] if tail else []),
                warning=assessment.get("warning"), uncovered=assessment.get("uncovered", []),
                unknown=missing or ([] if spec else ["无可核对的批准规划"]),
                routes=choices)


def rebuild_memory(path, meta, chapters, owner, provider_id, manual=None):
    revision = app._manuscript_revision(path)
    indices = range(len(chapters))
    options = {}
    if manual is not None:
        pending = load_novel_runtime(path.stem).get("memory_pending")
        index = manual.get("index")
        if not pending or type(index) is not int or index != pending["index"] or not 0 <= index < len(chapters):
            raise RuntimeError("待补记忆的章节已变化，请重新核对")
        if chapters[index]["title"] != pending.get("title"):
            raise RuntimeError("待补记忆的章节已变更")
        facts = []
        for key in ("facts", "relationships", "clues"):
            text = (manual.get(key) or "").strip()
            if not text:
                continue
            if text not in chapters[index]["content"]:
                raise ValueError("请粘贴当前正文中连续的原句作为证据")
            facts.append(dict(kind="event", value=text, evidence=text))
        if not facts:
            raise ValueError("请至少提供一条正文证据")
        options["model"] = lambda _: json.dumps(facts, ensure_ascii=False)
        indices = [index]
    if not meta.get("snapshot_book_id"):
        app.ensure_identities(meta, chapters)
        app.write_novel(path, meta, chapters)
        revision = app._manuscript_revision(path)
    failed = []
    for index in indices:
        for attempt in range(2):
            try:
                if app._remember_chapter(path, meta, chapters, revision, {"id": owner}, provider_id, index, **options):
                    break
            except (ValueError, OSError, RuntimeError):
                if revision != app._manuscript_revision(path):
                    raise RuntimeError("正文已变化，已停止重建")
        else:
            failed.append(index + 1)
    return dict(chapters=len(chapters), missing=failed, rebuilt=len(indices)-len(failed))


def fork_book(stem, plan, meta, chapters, title, route):
    report = plan.get("diagnosis")
    if not report and not plan.get("book_id"):
        report = diagnose(stem, meta, chapters)
    if not report or report["revision"] != app._round_revision(meta, chapters):
        raise RuntimeError("请基于当前正文重新诊断")
    if route not in {r["id"] for r in report["routes"]}:
        raise ValueError("请选择诊断路线")
    selected = next(r for r in report["routes"] if r["id"] == route)
    chapters = chapters[:selected["keep"]]
    if not isinstance(title, str) or not title or app.sanitize_filename(title) != title:
        raise ValueError("请指定有效的新书名")
    target = get_markdown_path(title)
    with app.lock_novel(title):
        if app._bundle_occupied(target.parent, title) or app.book_busy(title):
            raise RuntimeError("副本书名已存在或正在使用")
        spec = deepcopy(plan["approved"] or load_novel_spec(stem))
        if not spec:
            spec = dict(meta=dict(title=title, genre=meta.get("genre") or "待确认"),
                        ideation=dict(logline=chapters[-1]["content"][-80:] if chapters else title),
                        protagonist=dict(name="待确认"), ending={},
                        stages=[dict(title=v) for v in report["volumes"]] or [dict(title="起点")])
        spec["meta"]["title"] = title
        if selected.get("goal") or route == "adapt" and chapters:
            next_index = len(spec["stages"]) + 1
            goal = selected["goal"] or "承接：" + chapters[-1]["content"][-120:]
            spec["stages"].append(dict(title="余波 · " + goal.splitlines()[0][:20], stage_index=next_index,
                                       anchors=dict(stage_goal=goal)))
            spec["meta"]["target_stages_count"] = next_index
        copied = {k: meta[k] for k in ("private", "genre", "style", "type", "original_count") if k in meta}
        copied.update(title=title, id=title, status="paused", created=app.now_iso(), source_route=route,
                      words=sum(len("".join(c["content"].split())) for c in chapters))
        copied["original_count"] = min(len(chapters), int(copied.get("original_count", 0)))
        runtime = load_novel_runtime(stem)
        if meta.get("stage_commits"):
            app.ensure_identities(copied, chapters)
            copied["stage_commits"] = {k: deepcopy(v) for k, v in meta["stage_commits"].items()
                                       if 0 <= v.get("index", -1) < len(chapters)}
            for rec in copied["stage_commits"].values():
                rec["chapter_id"] = copied["snapshot_chapters"][str(rec["index"])]
            for key, beats in runtime["beats_by_stage"].items():
                for offset, beat in enumerate(beats, 1):
                    beat.pop("chapter_id", None)
                    if f"{key}:{offset}" not in copied["stage_commits"]:
                        beat.update(is_generated=False, deleted=False)
            runtime.update(active_job=None, pending_drafts=None, status="idle", checkpoints=[], story_state={})
            runtime.update(memory_pending=None, dependency_conflicts=[], current_stage_beats=[])
        try:
            app.write_novel(target, copied, chapters)
            if copied.get("stage_commits"):
                save_novel_runtime(title, runtime)
            branch = load_plan(title)
            approve_plan(title, branch, spec, draft=True)
            branch["resume_stage"] = len(spec["stages"]) if route == "adapt" or selected["goal"] else 1
            branch.update(route=route, origin_revision=report["revision"])
            save_plan(title, branch)
        except (OSError, ValueError, RuntimeError):
            for path in (target, get_spec_path(title), get_runtime_path(title), plan_path(title)):
                path.unlink(missing_ok=True)
            raise
        return title
