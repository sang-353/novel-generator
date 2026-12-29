"""已确认规划的分卷正文约束。模型返回的事实仍由记忆层逐项核对原文。"""
import json

from original_studio import engine

_RULES = (
    "确认计划及章位为硬约束。主事件、情感转折、关键线索连同铺垫必须按章，禁止提前、推迟或改掉。"
    "主戏须占据叙事重心且情绪强度和表现一致。每次关系变化须有动机，和好须有弥补过程。"
    "区分读者和各角色所知，允许有依据的猜测，未获知的事不可当事实。"
    "允许调整过场和短支线，支线不可挤占主戏，须本卷内收完。按卷末边界停止，终卷兑现确认结局。"
)


def writing_context(plan, stage_index, beats, offset, history="", *, drafting=False):
    spec = plan["approved"]
    stage = next(s for s in spec["stages"] if s["stage_index"] == stage_index)
    if drafting:
        # 摘要由 direction 提供，前情和证据由 compose 按预算选取。初筛与详核仍用下方完整章序。
        current = beats[offset - 1]
        ideation = spec.get("ideation", {})
        anchors = stage.get("anchors", {})
        limits = {
            "主题与期待": [ideation.get(k) for k in ("theme", "reader_expectation", "subplot_boundary")],
            "卷目标与边界": [anchors.get("stage_goal"), anchors.get("boundary")],
            "本章主戏、事件、情绪、线索": [current.get(k) for k in
                                            ("focus", "events", "emotion", "clues", "planted_clues")],
            "后续章禁止提前": [[i, str(b.get("focus") or b.get("title") or b.get("summary") or "")[:24]]
                               for i, b in enumerate(beats[offset:], offset + 1)],
            "线索最早卷章": [[s["stage_index"], c["earliest"], c["text"]]
                           for s in spec["stages"] if s["stage_index"] >= stage_index for c in s.get("clues", [])],
            "后续卷禁止提前": [s.get("anchors", {}).get("stage_goal") for s in spec["stages"]
                             if s["stage_index"] > stage_index],
            "仅终卷兑现": spec.get("ending"),
        }
        return (_RULES + f"\n当前第{stage_index}卷第{offset}章，共{len(beats)}章。只完成本章职责。\n"
                + json.dumps(limits, ensure_ascii=False, separators=(",", ":")))
    timeline = []
    for i, beat in enumerate(beats, 1):
        summary = beat.get("summary") if i == offset or not beat.get("focus") else ""
        timeline.append([i, beat.get("focus"), beat.get("events"), beat.get("emotion"),
                         beat.get("clues"), summary])
    return (_RULES + f"\n当前第{stage_index}卷第{offset}章，共{len(beats)}章。"
            + "本章只须完成当前节拍，未到期的全卷目标和未来情节仅作边界。本章不必一次兑现。"
            + "\n主题、卖点与读者期待：" + json.dumps(spec.get("ideation", {}), ensure_ascii=False)
            + "\n终局限制（仅终卷兑现）：" + json.dumps(spec.get("ending"), ensure_ascii=False)
            + "\n本卷硬约束：" + json.dumps(stage, ensure_ascii=False)
            + "\n卷内章序、主戏、事件、情绪、线索、摘要（未来仅防剧透）："
            + json.dumps(timeline, ensure_ascii=False, separators=(",", ":"))
            + "\n后续卷不得提前兑现：" + json.dumps(
                [s.get("anchors", {}) for s in spec["stages"] if s["stage_index"] > stage_index], ensure_ascii=False)
            + "\n其他卷线索也不得提前铺垫：" + json.dumps(
                [s.get("clues", []) for s in spec["stages"] if s["stage_index"] > stage_index], ensure_ascii=False)
            + "\n前章记忆及明确知情者：" + history)


def screen_chapter(body, context, provider_id):
    prompt = (
        "逐项初筛本章有无偏移，复用记忆抽取。只查当前章职责，禁止要求本章完成全卷。仅输出 JSON 对象。"
        "facts 至少一条，kind 为 event、relationship、character、clue，value 为事实，"
        "evidence 必须逐字复制连续原句，known_by 为明确知情者数组。人物和关系含 subject 和 field，"
        "关系另含 reason，线索另含 clue_id、action(open/resolve)。summary_delta 是当章摘要。"
        "suspicions 为所有疑点的字符串数组，无则 []。检查主戏篇幅、情绪、时间、知情者、动机、"
        "线索首次出现、支线和卷末界限，每项标明需回改的章号及原因。\n"
    )
    raw, finish = engine.chat(
        [{"role": "system", "content": prompt}, {"role": "user", "content": context + "\n正文：\n" + body}],
        max_tokens=3600, json_mode=True, provider_id=provider_id, attempts=1)
    if finish == "length":
        raise ValueError("初筛被截断")
    return engine.extract_json(raw)


def verify_chapter(body, context, provider_id):
    raw, finish = engine.chat([
        {"role": "system", "content": "详核实际正文，按当前章职责核查，不要求当章完成全卷。"
         "仅列确实影响主线、人物知情范围、性别、重要情感转折或前后逻辑的严重偏移。"
         "普通措辞、风格建议、无碍整体流畅的细节一律忽略。仅输出 JSON "
         '{"issues":["章号、原句或缺失项、原因和修改要求"]}，无问题填空数组'},
        {"role": "user", "content": context + "\n正文：\n" + body}],
        max_tokens=2200, json_mode=True, provider_id=provider_id)
    result = json.loads(raw.strip().removeprefix("```json").removesuffix("```"))
    issues = result.get("issues") if isinstance(result, dict) else None
    if finish == "length" or not isinstance(issues, list) or not all(
            isinstance(i, str) and i.strip() for i in issues):
        raise ValueError("核验结果无效，请重新核验")
    return issues


def retry_once(body, context, key, provider_id, rewrite, *, rewrite_used=False):
    original = body
    for attempt in range(2):
        if not body.strip():
            raise ValueError("正文为空")
        try:
            delta = screen_chapter(body, context, provider_id)
        except Exception:
            delta = {}
        if not isinstance(delta, dict):
            delta = {}
        doubts = delta.get("suspicions")
        issues = []
        if key or doubts != [] or not delta.get("facts"):
            issues = verify_chapter(body, context + "\n待核实疑点：" + str(doubts), provider_id)
        if not issues:
            return {"body": body, "delta": delta}
        if attempt:
            return {"original": original, "rewrite": body, "issues": issues}
        if rewrite_used:
            raise ValueError("本章已用完一次重写，请核对原稿")
        body = rewrite(issues)


def check_dependencies(stem, meta, chapters, runtime, plan, provider_id):
    first = meta.get("studio_edit_from")
    if first is None:
        return
    material = engine._story_material(engine.get_markdown_path(stem), meta, chapters, "original")
    records = {d.source.refs[0]: d for d in material.story.memory.evidence}
    evidence = []
    conflicts = []
    for index, (ref, text) in enumerate(material.chapters):
        if index >= first:
            position = next((k for k, c in meta.get("stage_commits", {}).items()
                             if c.get("chapter_id") == ref[0]), None)
            if position:
                stage, offset = map(int, position.split(":"))
                beats = runtime["beats_by_stage"][str(stage)]
                context = writing_context(plan, stage, beats, offset, "\n".join(evidence))
                conflicts.extend(f"第{index + 1}章：{i}" for i in verify_chapter(text, context, provider_id))
        evidence.extend(f"第{index + 1}章 {f.text} 知情者{f.known_by}" for f in records[ref].facts)
    runtime["dependency_conflicts"] = conflicts
    engine.save_novel_runtime(stem, runtime)
    if conflicts:
        raise ValueError("手编后已有章节冲突，请核对：" + "；".join(conflicts))


def choose_draft(stem, choice, token, version):
    from original_studio.story_plan import load_plan
    with engine.lock_novel(stem):
        runtime = engine.load_novel_runtime(stem)
        draft = runtime.get("pending_drafts")
        path = engine.get_markdown_path(stem)
        revision = engine._manuscript_revision(path)
        if (engine.book_busy(stem) or choice not in ("original", "rewrite") or not draft
                or draft["token"] != token or draft["version"] != version
                or load_plan(stem)["version"] != version or tuple(draft["revision"]) != revision):
            raise ValueError("草稿已过期或作品正在写作，请重新核对")
        if not (draft.get(choice) or "").strip():
            raise ValueError("改稿未完成，本章已用完一次重写，请选择原稿")
        meta, chapters, _ = engine.parse_novel(path, repair=False)
        stage, offset = draft["stage_index"], draft["chapter_offset"]
        beat = runtime["beats_by_stage"][str(stage)][offset - 1]
        if beat["title"] != draft["title"] or beat.get("is_generated"):
            raise ValueError("草稿与当前节拍不符")
        volume = next(s["title"] for s in load_plan(stem)["approved"]["stages"] if s["stage_index"] == stage)
        index = len(chapters)
        chapters.append({"title": draft["title"], "content": draft[choice], "volume": volume})
        engine.ensure_identities(meta, chapters)
        meta["current_volume"] = stage
        meta.setdefault("stage_commits", {})[f"{stage}:{offset}"] = {
            "index": index, "title": draft["title"], "chapter_id": meta["snapshot_chapters"][str(index)]}
        meta["words"] = meta["total_words"] = sum(len("".join(c["content"].split())) for c in chapters)
        meta["updated_at"] = engine.now_iso()
        engine._write_generated(path, meta, chapters, revision)
        runtime.pop("pending_drafts")
        runtime["memory_pending"] = {"index": index, "title": draft["title"]}
        runtime["status"] = "idle"
        engine.save_novel_runtime(stem, runtime)
        return {"index": index, "title": draft["title"]}
