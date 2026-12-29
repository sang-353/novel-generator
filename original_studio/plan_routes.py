"""工作台规划路由，共用 original_studio 蓝图的隐私鉴权。"""
from uuid import uuid4

from flask import jsonify, request
from app import (acquire_book, release_book, lock_novel, parse_novel, sanitize_filename,
                 _guard_private_novel, _round_revision)
from .models import get_markdown_path, load_novel_spec, load_novel_runtime, save_novel_runtime
from .story_plan import load_plan, save_plan, approve_plan, progress
from .review import assess, review_stage, preview_revision, accept_revision
from .recovery import diagnose, rebuild_memory, fork_book


def _reply(stem, plan, **extra):
    spec = load_novel_spec(stem)
    path = get_markdown_path(stem)
    if not path.exists() and not spec:
        if request.args.get("optional") == "1":
            return jsonify(code=200, data=dict(plan, novel_id=stem))
        return jsonify(error="书籍或设定不存在", code=404), 404
    meta, chapters, words = parse_novel(path, repair=False) if path.exists() else ({}, [], 0)
    runtime = load_novel_runtime(stem)
    active = plan.get("approved") or plan.get("draft") or spec
    state = {k: runtime.get(k) for k in (
        "status", "beats_by_stage", "pending_drafts", "memory_pending", "dependency_conflicts", "current_stage_index")}
    if active:
        state["progress"] = progress(active, chapters, words, runtime["beats_by_stage"])
    revision = _round_revision(meta, chapters)
    if plan.get("review", {}).get("revision") not in (None, revision):
        state.update(review=None, preview=None, completion=None, stale=True)
    return jsonify(code=200, data={**plan, "novel_id": stem, "spec": spec or plan.get("draft"),
                                   "revision": revision, **state, **extra})


def plan_status():
    stem = request.args.get("novel_id", "")
    if not stem or stem != sanitize_filename(stem):
        return jsonify(code=400, error="请指定有效书名"), 400
    try:
        with lock_novel(stem):
            return _guard_private_novel(stem) or _reply(stem, load_plan(stem))
    except RuntimeError as exc:
        return jsonify(code=409, error=str(exc)), 409


def plan_action():
    data = request.get_json(silent=True)
    if not isinstance(data, dict):
        return jsonify(code=400, error="请提交规划对象"), 400
    stem = data.get("novel_id")
    if not isinstance(stem, str) or not stem or stem != sanitize_filename(stem):
        return jsonify(code=400, error="请指定有效书名"), 400
    action = data.get("action")
    owner = uuid4().hex
    try:
        with lock_novel(stem):
            denied = _guard_private_novel(stem, data)
            if denied:
                return denied
            plan = load_plan(stem)
            if type(data.get("version")) is not int or data["version"] != plan["version"]:
                raise RuntimeError("规划版本已变化，请刷新核对")
            if action in ("approve", "accept", "complete", "fork") and data.get("confirm") is not True:
                raise ValueError("需要明确确认后才能应用")
            if action == "choose":
                from .chapter_guard import choose_draft
                choose_draft(stem, data.get("choice"), data.get("token"), data["version"])
                return _reply(stem, plan)
            if not acquire_book(stem, holder=owner):
                raise RuntimeError("书籍正在写作中，请结束后重试")
            if load_novel_runtime(stem).get("pending_drafts"):
                raise RuntimeError("请先处理待选章节草稿")
            if action in ("approve", "draft") and get_markdown_path(stem).is_symlink():
                raise ValueError("正文路径无效")
            if action in ("draft", "approve"):
                approve_plan(stem, plan, data.get("spec", plan.get("draft")), draft=action == "draft")
            else:
                path = get_markdown_path(stem)
                if not path.is_file() or path.is_symlink():
                    raise ValueError("正文不存在或不可读")
                meta, chapters, _ = parse_novel(path, repair=False)
                if action == "fork":
                    if data.get("revision", _round_revision(meta, chapters)) != _round_revision(meta, chapters):
                        raise RuntimeError("正文版本已过期，请重新诊断")
                    fork_id = fork_book(stem, plan, meta, chapters, data.get("title"), data.get("route"))
                    return _reply(stem, plan, fork_id=fork_id)
                if action not in ("rebuild", "memory", "review", "diagnose"):
                    _review_action(stem, plan, data, meta, chapters)
            if action not in ("rebuild", "memory", "review", "diagnose"):
                save_plan(stem, plan)
                return _reply(stem, plan)
        if action in ("review", "diagnose"):
            runtime = load_novel_runtime(stem)
            index = data.get("stage_index", runtime["current_stage_index"]) if action == "review" else None
            if action == "review" and (not plan["approved"] or type(index) is not int
                                       or not 1 <= index <= len(plan["approved"]["stages"])):
                raise ValueError("请选择批准版中的卷")
            if action == "review" and plan.get("completion", {}).get("completed"):
                raise RuntimeError("全书已确认完结，请先预览修改路线")
            context = plan if plan["approved"] else {**plan, "approved": load_novel_spec(stem)}
            report = assess(context, chapters, index, data.get("provider_id"))
            with lock_novel(stem):
                live, content, _ = parse_novel(path, repair=False)
                if (_round_revision(meta, chapters) != _round_revision(live, content)
                        or load_plan(stem)["version"] != plan["version"]):
                    raise RuntimeError("正文或规划已变化，请刷新后重试")
                if action == "diagnose":
                    plan["diagnosis"] = diagnose(stem, meta, chapters, report)
                    if not plan.get("book_id"):
                        if not meta.get("snapshot_book_id"):
                            return _reply(stem, plan)
                        plan["book_id"] = meta["snapshot_book_id"]
                        plan["diagnostic_only"] = True
                else:
                    review_stage(plan, index, meta, chapters, runtime, report)
                save_plan(stem, plan)
                return _reply(stem, plan)
        report = rebuild_memory(path, meta, chapters, owner, data.get("provider_id"), data if action == "memory" else None)
        with lock_novel(stem):
            runtime = load_novel_runtime(stem)
            pending = runtime.get("memory_pending")
            if pending and pending["index"] + 1 not in report["missing"]:
                runtime.update(memory_pending=None, status="idle")
                save_novel_runtime(stem, runtime)
            return _reply(stem, plan, rebuild=report)
    except (ValueError, TypeError, AttributeError, OverflowError) as exc:
        return jsonify(code=400, error=str(exc)), 400
    except RuntimeError as exc:
        return jsonify(code=409, error=str(exc)), 409
    except OSError:
        return jsonify(code=500, error="规划文件读写失败，请检查文件权限和备份"), 500
    finally:
        release_book(stem, owner)


def _review_action(stem, plan, data, meta, chapters):
    action = data.get("action")
    runtime = load_novel_runtime(stem)
    if runtime.get("pending_drafts"):
        raise RuntimeError("请先处理待选章节草稿")
    if action not in ("preview", "accept", "complete"):
        raise ValueError("未知操作")
    if plan.get("review", {}).get("revision") != _round_revision(meta, chapters):
        raise RuntimeError("缺少有效复盘或正文已修改，请重新复盘")
    if action == "preview":
        preview_revision(plan, data)
    elif action == "accept":
        accept_revision(stem, plan, data)
    else:
        completion = plan["completion"]
        if any(runtime.get(k) for k in ("memory_pending", "pending_drafts", "dependency_conflicts")):
            raise RuntimeError("当前仍有记忆或章节冲突待核对")
        if not completion["ready"]:
            raise ValueError("请先完成终卷并核对正文")
        if set(data.get("open", [])) != set(completion["gaps"]):
            raise ValueError("请处理缺口或逐项确认留白")
        completion.update(completed=True, open=data.get("open", []))
        plan.pop("preview", None)
