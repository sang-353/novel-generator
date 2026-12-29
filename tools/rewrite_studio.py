"""从指定原创草稿隔离重写。单独进程执行，run 仅操作工作区，publish 另行发布。"""
import argparse
import hashlib
import json
import os
import shutil
import sys
from contextlib import ExitStack
from pathlib import Path
from unittest.mock import patch

if __name__ == "__main__":
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import app
from original_studio import engine, models, story_plan

COUNTS = (10, 15, 15)


def prepare(stem, draft_id, updated, work):
    if app.sanitize_filename(stem) != stem or models._normalize_draft_id(draft_id) != draft_id:
        raise ValueError("请提供完整书名和草稿编号")
    draft = models.load_studio_draft(draft_id)
    if (not draft or draft["updated_at"] != updated or draft["spec"]["meta"]["title"] != stem
            or len(draft["spec"]["stages"]) != 3):
        raise ValueError("请核对草稿时间、书名和三卷规划")
    source = app.NOVELS_DIR
    if work.exists() or work.resolve().is_relative_to(source.resolve()):
        raise ValueError("请指定书架之外的新工作目录")
    work.mkdir(parents=True)
    backup = work / "backup"
    backup.mkdir()
    with app.lock_novel(stem):
        if app.book_busy(stem):
            raise RuntimeError("原作正在编辑")
        for suffix in app._BUNDLE_SUFFIXES:
            file = source / (stem + suffix)
            if file.is_symlink():
                raise ValueError("请核对原始文件链接")
            if file.exists():
                shutil.copy2(file, backup / file.name)
        meta = app.read_meta_only(backup / (stem + ".md"))
        if meta.get("title") != stem or meta.get("type") != "original":
            raise ValueError("原书身份不匹配")
        raw = source / "_drafts" / (draft_id + ".json")
        shutil.copy2(raw, backup / raw.name)
        if json.loads((backup / raw.name).read_bytes()) != draft:
            raise ValueError("草稿已变化")
    bundle = {file.name: hashlib.sha256(file.read_bytes()).hexdigest() for file in backup.iterdir()}
    models._atomic_write_json(work / "source.json", {
        "source": str(source), "stem": stem, "draft": raw.name, "hashes": bundle,
    })


def verify(stem, *, final=False):
    plan = story_plan.load_plan(stem)
    spec = plan["approved"]
    path = models.get_markdown_path(stem)
    runtime = models.load_novel_runtime(stem)
    meta, chapters, _ = app.parse_novel(path, repair=False)
    if (not spec or [s["target_chapters"] for s in spec["stages"]] != list(COUNTS)
            or spec["meta"]["target_words_per_chapter"] != 2500
            or any(runtime.get(k) for k in ("pending_drafts", "memory_pending", "dependency_conflicts", "active_job"))):
        raise ValueError("规划或运行状态待核对")
    if final and len(chapters) != sum(COUNTS):
        raise ValueError("尚未写完三卷")
    material = app._story_material(path, meta, chapters, "original")
    if material.story.memory.gaps or any(not d.facts for d in material.story.memory.evidence):
        raise ValueError("章节事实缺失")
    for i, chapter in enumerate(chapters):
        stage = 1 if i < 10 else 2 if i < 25 else 3
        offset = i - sum(COUNTS[:stage - 1]) + 1
        commit = meta["stage_commits"][f"{stage}:{offset}"]
        if (commit["index"] != i or commit["title"] != chapter["title"] or not chapter["content"].strip()
                or chapter["volume"] != spec["stages"][stage - 1]["title"]
                or commit["chapter_id"] != meta["snapshot_chapters"][str(i)]):
            raise ValueError(f"正文与节拍身份不符，第{i + 1}章")
    for stage, total in enumerate(COUNTS, 1):
        beats = runtime["beats_by_stage"].get(str(stage), [])
        if beats:
            story_plan.validate_beats(stem, stage, beats)
        if final and (len(beats) != total or any(not b.get("is_generated") or b.get("deleted") for b in beats)):
            raise ValueError(f"第{stage}卷进度缺失")
    return len(chapters)


def run(work, *, publish=False, stop_after=3):
    source = app.NOVELS_DIR
    record = json.loads((work / "source.json").read_bytes())
    stem, draft_name = record["stem"], record["draft"]
    if record["source"] != str(source) or app.sanitize_filename(stem) != stem:
        raise ValueError("工作区与书架不匹配")
    backup = work / "backup"
    workspace = work / "novels"
    workspace.mkdir(exist_ok=True)
    expected = record["hashes"]
    paths = [stem + suffix for suffix in app._BUNDLE_SUFFIXES]
    for name in [*paths, draft_name]:
        file = source / "_drafts" / name if name == draft_name else source / name
        for p in (file, backup / name):
            if p.is_symlink() or (hashlib.sha256(p.read_bytes()).hexdigest() if p.exists() else None) != expected.get(name):
                raise ValueError("源书、原始草稿或备份已有变化")
    if publish:
        approved = json.loads((work / "verified.json").read_bytes()) if (work / "verified.json").exists() else {}
        if not approved:
            raise ValueError("请先完成独立校验")
    draft = json.loads((backup / draft_name).read_bytes())
    with ExitStack() as stack:
        for module in (app, engine, models):
            stack.enter_context(patch.object(module, "NOVELS_DIR", workspace))
        if not publish:
            if not story_plan.plan_path(stem).exists():
                spec = draft["spec"]
                spec["meta"].update(target_total_words=100000, target_stages_count=3, target_words_per_chapter=2500)
                boundaries = [
                    "仅第10章以口头禅和递温水引发怀疑。前9章禁止铺垫这两个破绽。整卷禁止调查、取证和拆穿。",
                    "第15章坦白、退还全部转账并搬离，止于信任破裂，不提前和好。",
                    "重新相爱，面对父母摊牌，独立生活，圆满 HE。"]
                for stage, count, boundary in zip(spec["stages"], COUNTS, boundaries):
                    stage["target_chapters"] = stage["expected_chapters"] = count
                    anchors = stage["anchors"]
                    anchors["boundary"] = (anchors.get("boundary", "") + boundary).strip()
                    anchors["key_events"] = anchors.get("key_events") or anchors.get("climax_hook", "")
                    anchors["relationships"] = anchors.get("relationships") or anchors.get("transition_springboard", "")
                first = spec["stages"][0]
                if "口头禅" in first["anchors"].get("transition_springboard", ""):
                    first["clues"] = [{"text": "口头禅", "earliest": 10}, {"text": "递温水", "earliest": 10}]
                    first["anchors"]["key_events"] += (
                        "第1至8章铺垫同住和声音险情，慢慢化解敌意、积累动心与负罪感。"
                        "第9章生病煮面后当晚含泪告别并注销；第10章次日两处破绽引发怀疑。")
                plan = story_plan.load_plan(stem)
                story_plan.approve_plan(stem, plan, spec)
                story_plan.save_plan(stem, plan)
                models.save_novel_runtime(stem, models.default_runtime())
                path = models.get_markdown_path(stem)
                meta, chapters, _ = app.parse_novel(path, repair=False)
                old = app.read_meta_only(backup / path.name)
                meta.update({k: old[k] for k in ("private", "category", "tags") if k in old})
                app.write_novel(path, meta, chapters)
            for stage, count in enumerate(COUNTS, 1):
                if stage > stop_after:
                    return
                runtime = models.load_novel_runtime(stem)
                beats = runtime["beats_by_stage"].get(str(stage), [])
                if len(beats) != count or any(not b.get("is_generated") for b in beats):
                    runner = engine.StageRunner(stem, stage)
                    runner._run()
                    if not runner.terminal or runner.terminal[0] != "stage_complete":
                        raise ValueError("写作暂停，请核对运行文件及两份草稿后恢复")
                if verify(stem) < sum(COUNTS[:stage]):
                    raise ValueError("本卷尚未完成")
                plan = story_plan.load_plan(stem)
                if str(stage) not in plan.get("rewrite_checks", {}):
                    from original_studio.chapter_guard import verify_chapter
                    issues = verify_chapter(engine._stage_history(stem, stage),
                                            f"终审第{stage}卷，根据逐章证据核对本卷原纲、知情范围、情绪及卷末边界。"
                                            "其他卷只检查是否提前，逐章证据有缺失时不推断。"
                                            "若确认核心事件被挪位或偏离，必须指出卷章及证据。"
                                            + json.dumps(plan["approved"], ensure_ascii=False), None)
                    if issues:
                        models._atomic_write_json(work / f"issues-{stage}.json", {"issues": issues})
                        raise ValueError(f"第{stage}卷终审有疑点，已暂停")
                    plan.setdefault("rewrite_checks", {})[str(stage)] = app.read_meta_only(
                        models.get_markdown_path(stem))["story_revision"]
                    story_plan.save_plan(stem, plan)
                print(f"第{stage}卷校验完成", flush=True)
        verify(stem, final=True)
        checks = story_plan.load_plan(stem)["rewrite_checks"]
        if len(checks) != 3 or checks["3"] != app.read_meta_only(models.get_markdown_path(stem))["story_revision"]:
            raise ValueError("终审版本过期")
        hashes = {name: hashlib.sha256((workspace / name).read_bytes()).hexdigest() for name in paths
                  if (workspace / name).exists()}
        if not publish:
            models._atomic_write_json(work / "verified.json", hashes)
            return
    if hashes != approved or app.book_busy(stem):
        raise ValueError("重写结果变化或书籍正在使用")
    with app.lock_novel(stem):
        replaced = []
        try:
            for name in paths[1:] + paths[:1]:
                dst = source / name
                if (hashlib.sha256(dst.read_bytes()).hexdigest() if dst.exists() else None) != expected.get(name):
                    raise ValueError("源书已变更")
                if name in hashes:
                    temp = work / (name + ".publish")
                    shutil.copyfile(workspace / name, temp)
                    os.replace(temp, dst)
                elif dst.exists():
                    os.replace(dst, work / (name + ".previous"))
                replaced.append(dst)
            verify(stem, final=True)
        except Exception:
            for dst in reversed(replaced):
                if (backup / dst.name).exists():
                    shutil.copy2(backup / dst.name, dst)
                else:
                    os.replace(dst, work / (dst.name + ".rollback"))
            raise


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("mode", choices=("prepare", "run", "publish"))
    parser.add_argument("work", type=Path)
    parser.add_argument("--title")
    parser.add_argument("--draft")
    parser.add_argument("--updated")
    args = parser.parse_args()
    try:
        if args.mode == "prepare":
            prepare(args.title, args.draft, args.updated, args.work.resolve())
        else:
            run(args.work.resolve(), publish=args.mode == "publish")
    except Exception as error:
        import traceback
        frame = traceback.extract_tb(error.__traceback__)[-1]
        sys.exit(f"{type(error).__name__} @ {Path(frame.filename).name}:{frame.lineno}，"
                 "任务已暂停。请核对运行状态、草稿和校验文件。")
