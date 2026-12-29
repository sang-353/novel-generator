"""Generation engine, Two-Stage Beat execution, Story State Memory, and SSE Runner for Original Novel Studio."""

import json
import logging
import queue
import re
import threading
import time
import uuid
from typing import Any, Dict, Generator, List, Optional, Tuple

from app import (
    NOVELS_DIR,
    ORIGINAL_SYS,
    JobCancelledError,
    acquire_book,
    book_busy,
    chat,
    _story_material,
    build_style_instruction,
    _remember_chapter,
    compose,
    extract_json,
    generate_text,
    get_provider,
    lock_novel,
    now_iso,
    parse_novel,
    release_book,
    sanitize_filename,
    validate_chapter_title,
    validate_volume_name,
    _model_heading,
    ensure_identities,
    _manuscript_revision,
    _write_generated,
)

from original_studio.models import (
    SCHEMA_VERSION,
    _parse_expected_chapters,
    _parse_target_chapters,
    apply_locked_fields,
    get_field_by_path,
    get_markdown_path,
    get_spec_path,
    init_novel_three_layers,
    RuntimeUnavailable,
    load_novel_runtime,
    load_novel_spec,
    save_novel_runtime,
    save_novel_spec,
    set_field_by_path,
    validate_spec,
)

# 内存中活跃的任务运行期实例映射：job_id -> StageRunner
_RUNNER_LOCK = threading.Lock()
ACTIVE_RUNNERS: Dict[str, "StageRunner"] = {}
_STAGE_RESULTS = {}


def forget_stage_results(name):
    with _RUNNER_LOCK:
        for key, result in list(_STAGE_RESULTS.items()):
            if result["novel_id"] == name:
                _STAGE_RESULTS.pop(key)


def stage_result(job_id):
    with _RUNNER_LOCK:
        return _STAGE_RESULTS.get(job_id)


# =========================================================================
# 1. 4 步链式多工位深度推演 (Chained Creative Deduction)
# =========================================================================

def deduce_creative_pipeline(
    title: str,
    genre: str,
    selected_trope: Optional[str] = None,
    user_pitch: Optional[str] = None,
    meta_params: Optional[Dict[str, Any]] = None,
    locked_fields: Optional[List[str]] = None,
    provider_id: Optional[str] = None,
    existing_spec: Optional[Dict[str, Any]] = None,
) -> Dict[str, Any]:
    """
    4 步链式深度推演全书设定：
    Step 1: 核心创意与立意 (Logline, Hook, 情绪期待, 深层立意, 叙事基调)
    Step 2: 世界观与核心角色 (主角 Want/Need/Flaw/Arc + 关键关系角色)
    Step 3: 终局锚点设计 (四大终局锚点)
    Step 4: 分卷阶段大纲规划 (3~5 阶段分卷锚点)
    严格支持 locked_fields 字段锁定保护。
    """
    meta_params = meta_params or {}
    target_stages = int(meta_params.get("target_stages_count") or 4)
    target_total_words = int(meta_params.get("target_total_words") or 300000)

    # 上下文背景锚点
    pitch_text = f"【创作者一句话构想/要求】：{user_pitch}\n" if user_pitch else ""
    trope_text = f"【参考开局灵感/脑洞】：{selected_trope}\n" if selected_trope else ""

    # ----- 阶段 1：创意与立意推演 -----
    sys_ideation = "你是一位享誉业界的顶级小说策划主编，擅长从概念推导高吸引力、高张力的故事立意。"
    user_ideation = (
        f"书名：{title}\n"
        f"题材类型：{genre}\n"
        f"{trope_text}"
        f"{pitch_text}"
        "请推演该小说的核心创意与故事立意，输出 JSON 格式：\n"
        "{\n"
        '  "logline": "一句话故事梗概 (主角 + 核心困境/渴望 + 终极目标或阻力，约 30-60 字)",\n'
        '  "hook": "核心卖点与抓人抓手 (如强反差、致命倒计时、悬念冲突)",\n'
        '  "reader_expectation": "目标读者核心情绪体验与满足感 (如：甜虐交织/极致打脸/智谋博弈/幽默治愈)",\n'
        '  "theme": "深层思想立意 (探讨的普遍人性或价值观)",\n'
        '  "tone": "叙事基调与视角 (如：第三人称限制视角，笔调冷峻克制/明快轻快)"\n'
        "}\n"
        "不要输出任何其他解释文字。"
    )
    raw_ideation, _ = chat(
        [{"role": "system", "content": sys_ideation}, {"role": "user", "content": user_ideation}],
        max_tokens=2000,
        json_mode=True,
        provider_id=provider_id,
    )
    ideation_data = extract_json(raw_ideation) or {}
    if not isinstance(ideation_data, dict):
        ideation_data = {}
    logline = ideation_data.get("logline") or f"关于《{title}》的传奇故事。"

    # ----- 阶段 2：世界观与人物推演 -----
    sys_world_cast = "你是一位深度角色弧光塑造大师与世界观架构师，擅长塑造具有复杂人性弱点与强烈欲望的人物。"
    user_world_cast = (
        f"题材：{genre}\n"
        f"一句话故事：{logline}\n"
        f"核心卖点：{ideation_data.get('hook', '')}\n"
        f"基调：{ideation_data.get('tone', '')}\n\n"
        "请为该作构建核心世界观法则以及主要人物，输出 JSON 格式：\n"
        "{\n"
        '  "worldview": {\n'
        '    "background": "时代背景、社会格局与生活图景 (150-300 字)",\n'
        '    "special_rules": "核心特殊法则或运转逻辑 (如力量规则/法律约束/社会潜规则)",\n'
        '    "taboos": "不可触犯的硬性禁忌与违规代价"\n'
        '  },\n'
        '  "protagonist": {\n'
        '    "name": "主角姓名",\n'
        '    "role": "社会身份/定位",\n'
        '    "want": "外在明确追求的目标 (外在欲望)",\n'
        '    "need": "内心真正需要的顿悟或情感补全 (内在匮乏)",\n'
        '    "flaw": "致命弱点/性格盲区",\n'
        '    "arc": "全书人物成长轨迹/弧光"\n'
        '  },\n'
        '  "characters": [\n'
        '    {\n'
        '      "name": "关键角色姓名",\n'
        '      "relation_type": "cp_love|rival_antagonist|mentor|ally_friend|neutral_third",\n'
        '      "role_desc": "身份与性格特征",\n'
        '      "bond_or_conflict": "与主角的核心羁绊或冲突交锋点"\n'
        '    }\n'
        '  ]\n'
        "}\n"
        "注意：角色设定须符合题材特色（若是言情偏向CP互动，若是悬疑偏向对手交锋，中立真实）。不要输出额外文字。"
    )
    raw_world_cast, _ = chat(
        [{"role": "system", "content": sys_world_cast}, {"role": "user", "content": user_world_cast}],
        max_tokens=2500,
        json_mode=True,
        provider_id=provider_id,
    )
    wc_data = extract_json(raw_world_cast) or {}
    worldview_data = wc_data.get("worldview") if isinstance(wc_data.get("worldview"), dict) else {}
    protagonist_data = wc_data.get("protagonist") if isinstance(wc_data.get("protagonist"), dict) else {}
    characters_data = wc_data.get("characters") if isinstance(wc_data.get("characters"), list) else []

    p_name = protagonist_data.get("name") or "主角"

    # ----- 阶段 3：终局锚点推演 -----
    sys_ending = "你是一位顶级好莱坞结构编剧，精通终局高潮（Climax）与情感沉淀。"
    user_ending = (
        f"故事梗概：{logline}\n"
        f"主角：{p_name}（Want: {protagonist_data.get('want', '')} / Need: {protagonist_data.get('need', '')}）\n"
        f"深层立意：{ideation_data.get('theme', '')}\n\n"
        "请推演本书的【四大终局锚点】，防止后期烂尾失控，输出 JSON 格式：\n"
        "{\n"
        '  "climax_vision": "终局决胜场景愿景 (最终冲突在哪爆发、如何达成终极解决)",\n'
        '  "core_dilemma": "主角在终局面临的最艰难抉择 (灵魂考验，二选一的痛苦困境)",\n'
        '  "ultimate_cost": "破局所必须付出的不可逆代价或心理牺牲",\n'
        '  "resolution_tone": "终局落幕时的情感余韵与读者回味 (圆满欣慰/悲壮旷远/微酸释然)"\n'
        "}\n"
        "不要输出多余解释文字。"
    )
    raw_ending, _ = chat(
        [{"role": "system", "content": sys_ending}, {"role": "user", "content": user_ending}],
        max_tokens=1500,
        json_mode=True,
        provider_id=provider_id,
    )
    ending_data = extract_json(raw_ending) or {}
    if not isinstance(ending_data, dict):
        ending_data = {}

    # ----- 阶段 4：分卷规划推演 -----
    sys_stages = "你是一位资深长篇连载小说结构师，擅长将长篇拆解为高潮起伏的阶段分卷。"
    user_stages = (
        f"全书总目标：{target_stages} 个阶段分卷，预估总字数约 {target_total_words}。\n"
        f"故事梗概：{logline}\n"
        f"主角：{p_name}\n"
        f"终局愿景：{ending_data.get('climax_vision', '')}\n\n"
        f"请将全书划分为 {target_stages} 个结构紧密的阶段分卷，输出 JSON 格式：\n"
        "{\n"
        '  "stages": [\n'
        '    {\n'
        '      "stage_index": 1,\n'
        '      "title": "第 1 卷卷名",\n'
        '      "expected_chapters": 8,\n'
        '      "anchors": {\n'
        '        "stage_goal": "本卷主角的核心诉求/目标",\n'
        '        "main_obstacle": "本卷最主要的阻力与阻碍势力/困境",\n'
        '        "climax_hook": "本卷的阶段高潮/情感引爆点 (必须具体有事件)",\n'
        '        "transition_springboard": "本卷破局跳板与引出下一卷的悬念钩子"\n'
        '      }\n'
        '    }\n'
        '  ]\n'
        "}\n"
        "请根据各卷剧情体量与冲突复杂度分别估算 expected_chapters，示例中的数字仅作格式示意，不要所有卷统一填相同章数。\n"
        "不要输出任何其他说明文字。"
    )
    raw_stages, _ = chat(
        [{"role": "system", "content": sys_stages}, {"role": "user", "content": user_stages}],
        max_tokens=3000,
        json_mode=True,
        provider_id=provider_id,
    )
    stages_obj = extract_json(raw_stages) or {}
    stages_list = stages_obj.get("stages") if isinstance(stages_obj, dict) and isinstance(stages_obj.get("stages"), list) else []

    clean_stages = []
    for index, stage in enumerate(stages_list, 1):
        if isinstance(stage, dict):
            stage_copy = {k: v for k, v in stage.items() if k != "target_chapters"}
            stage_copy["title"] = _model_heading(stage_copy.get("title"), f"第 {index} 卷")
            clean_stages.append(stage_copy)
    stages_list = clean_stages

    # 组装完整 Spec
    raw_spec = {
        "schema_version": SCHEMA_VERSION,
        "locked_fields": locked_fields or [],
        "meta": {
            "title": title,
            "genre": genre,
            "selected_trope": selected_trope,
            "target_total_words": target_total_words,
            "target_stages_count": target_stages,
            "target_words_per_chapter": int(meta_params.get("target_words_per_chapter") or 2500),
        },
        "ideation": {
            "logline": logline,
            "hook": ideation_data.get("hook", ""),
            "reader_expectation": ideation_data.get("reader_expectation", ""),
            "theme": ideation_data.get("theme", ""),
            "tone": ideation_data.get("tone", ""),
        },
        "worldview": worldview_data,
        "protagonist": {
            "name": p_name,
            "role": protagonist_data.get("role", "核心主角"),
            "want": protagonist_data.get("want", "达成核心愿望"),
            "need": protagonist_data.get("need", "自我成长与觉醒"),
            "flaw": protagonist_data.get("flaw", ""),
            "arc": protagonist_data.get("arc", ""),
        },
        "characters": characters_data,
        "ending": ending_data,
        "stages": stages_list,
    }

    # 执行锁定字段回填；新生成大纲不继承旧目标，且不原地修改传入的 existing_spec
    final_spec = apply_locked_fields(existing_spec, raw_spec, locked_fields)
    if isinstance(final_spec.get("stages"), list):
        final_spec["stages"] = [
            {**st, "target_chapters": None} if isinstance(st, dict) else st
            for st in final_spec["stages"]
        ]
    return validate_spec(final_spec)


# =========================================================================
# 2. 字段级无副作用润色与重写 (Universal SpecField Refiner)
# =========================================================================

def refine_spec_field(
    field_path: str,
    mode: str,
    current_value: str,
    spec_context: Optional[Dict[str, Any]] = None,
    user_hint: Optional[str] = None,
    provider_id: Optional[str] = None,
    candidates_count: int = 1,
) -> List[str]:
    """
    通用字段级润色与重写。
    纯内存无状态计算，0 磁盘写盘副作用。
    mode: 'rewrite' (重新构想全新方案) | 'polish' (保留原核心骨干，提升文学文采与表现力)
    """
    spec_context = spec_context or {}
    meta = spec_context.get("meta") or {}
    title = meta.get("title") or "未定名小说"
    genre = meta.get("genre") or "网络文学"
    logline = (spec_context.get("ideation") or {}).get("logline") or ""
    tone = (spec_context.get("ideation") or {}).get("tone") or ""

    hint_str = f"\n【创作者专属指定方向】：{user_hint}" if user_hint else ""
    context_str = (
        f"【作品基本信息】：书名《{title}》，题材：{genre}\n"
        f"【核心梗概】：{logline}\n"
        f"【基调建议】：{tone}\n"
    )

    if mode == "rewrite":
        task_prompt = (
            f"目标字段：'{field_path}'\n"
            f"当前原内容：\n{current_value or '（目前为空）'}\n"
            f"{hint_str}\n\n"
            f"请结合整部作品的题材与背景，打破当前思路，以全新创意为该字段重写一份极具吸引力、张力与合理性的内容。\n"
            f"直接输出生成后的文本内容，不要输出任何引言或解释说明。"
        )
    else:  # polish
        task_prompt = (
            f"目标字段：'{field_path}'\n"
            f"待润色原内容：\n{current_value}\n"
            f"{hint_str}\n\n"
            f"请在严格保留原内容核心事实、人设与逻辑的前提下，对其进行精雕细琢：提升行文质感、语境张力与修辞精准度，消除啰嗦与语病。\n"
            f"直接输出润色后的文本内容，不要输出任何引言或说明文字。"
        )

    sys_prompt = "你是一位精通故事理论与文学创作的资深主编兼润色大师。"
    content, _ = chat(
        [{"role": "system", "content": sys_prompt}, {"role": "user", "content": f"{context_str}\n{task_prompt}"}],
        max_tokens=1500,
        provider_id=provider_id,
    )
    cleaned = content.strip().strip('"').strip("'")
    return [cleaned]


# =========================================================================
# 3. 阶段章节节拍表 (Beat List) 推导
# =========================================================================

def _stage_history(novel_id, stage_index=None, *, writing=False):
    """只从现稿及通过版本校验的证据构建规划素材。"""
    path = get_markdown_path(novel_id)
    with lock_novel(path.stem):
        if not path.exists():
            return "（暂无前情）"
        meta, chapters, _ = parse_novel(path, repair=False)
        material = _story_material(path, meta, chapters, "original")
    view = material.story.memory
    if stage_index is not None:
        ids = {record.get("chapter_id") for key, record in meta.get("stage_commits", {}).items()
               if key.startswith(f"{stage_index}:")}
        evidence = {d.source.refs[0]: d.facts for d in view.evidence if d.status == "complete"}
        blocks = []
        for idx, (ref, text) in enumerate(material.chapters):
            if ref[0] not in ids:
                continue
            facts = evidence.get(ref, ())
            lines = [f"{fact.text} 知情者{fact.known_by}" for fact in facts]
            excerpt = text[:240] + "…" + text[-360:] if len(text) > 600 else text
            blocks.append(f"第{idx + 1}章《{chapters[idx]['title']}》\n" + "\n".join(lines)
                          + ("\n正文摘录：" if facts else "\n缺记忆，现稿：") + (excerpt if facts else text))
        return "\n".join(blocks)
    if writing:
        entries = []
        for delta in reversed(view.evidence):
            if delta.status == "complete" and delta.source.refs[0] not in view.gaps:
                for fact in delta.facts:
                    data = json.loads(fact.text)
                    entries.append(f"{data.get('value')} 知情者：{'、'.join(fact.known_by) or '未确认'}")
                if sum(map(len, entries)) >= 1000:
                    break
        return "\n".join(reversed(entries))[-1400:] + (
            "\n上章末：" + material.chapters[-1][1][-480:] if material.chapters else "")
    events = [fact.text for d in view.evidence if d.status == "complete"
              and d.source.refs[0] not in view.gaps for fact in d.facts]
    tail = material.chapters[-1][1][-1400:] if material.chapters else ""
    return "\n".join(events[-24:])[-2800:] + "\n最新正文：" + tail


def _parse_beats_payload(raw_beats: str) -> Dict[str, Any]:
    """严格解析节拍表 JSON，避免截断输出被当作有效部分结果覆盖旧节拍。"""
    text = (raw_beats or "").strip()
    if not text:
        raise ValueError("模型未返回节拍内容，已保留原有节拍，请重试")
    text = re.sub(r"^```(?:json)?\s*", "", text)
    text = re.sub(r"\s*```$", "", text)
    try:
        obj = json.loads(text)
    except Exception:
        first_brace = text.find("{")
        last_brace = text.rfind("}")
        if first_brace != -1 and last_brace > first_brace:
            try:
                obj = json.loads(text[first_brace : last_brace + 1])
            except Exception as exc:
                raise ValueError("模型返回的节拍表 JSON 无法解析，已保留原有节拍，请重试") from exc
        else:
            raise ValueError("模型返回的节拍表 JSON 不完整或无效，已保留原有节拍，请重试")
    if not isinstance(obj, dict):
        raise ValueError("模型返回的节拍表格式无效，已保留原有节拍，请重试")
    return obj


def generate_stage_beats(
    novel_id: str,
    stage_index: int,
    provider_id: Optional[str] = None,
    *, owner=None,
) -> List[Dict[str, Any]]:
    """依据阶段四大锚点及故事状态记忆，动态推导出本卷的章节节拍表 (Beat List)。"""
    spec = load_novel_spec(novel_id)
    if not spec:
        raise ValueError(f"未找到小说设定集: {novel_id}")

    runtime = load_novel_runtime(novel_id)
    stages = spec.get("stages") or []
    target_stage = next((s for s in stages if s.get("stage_index") == stage_index), None)
    if not target_stage:
        raise ValueError(f"在设定集中未找到第 {stage_index} 阶段")

    anchors = target_stage.get("anchors") or {}
    expected_chapters = _parse_expected_chapters(target_stage.get("expected_chapters"))
    target_chapters = _parse_target_chapters(target_stage.get("target_chapters"), stage_index)

    from .story_plan import load_plan
    plan = load_plan(novel_id)
    rolling_summary = _stage_history(novel_id)

    stage_beats = runtime.get("beats_by_stage", {}).get(str(stage_index), [])
    completed_lines = []
    for idx, b in enumerate(stage_beats, 1):
        if isinstance(b, dict) and b.get("is_generated"):
            b_title = str(b.get("title") or f"第 {idx} 章").strip()
            b_summary = str(b.get("summary") or "").strip()
            completed_lines.append(f"- 第 {idx} 章《{b_title}》" + (f"：{b_summary}" if b_summary else ""))
    completed_block = (
        "\n【本卷已完成章节（须保留其位置和既定事实）】：\n" + "\n".join(completed_lines) + "\n"
        if completed_lines else ""
    )

    if target_chapters is not None:
        quantity_instruction = (
            f"用户希望本卷共约 {target_chapters} 章，目标包含已经完成的章节。请优先围绕这一总数安排开端、发展、冲突升级、高潮和余波。"
            "保留已完成章节的位置和既定事实，输出整卷节拍表。根据剧情需要允许合理调整，避免凑数、重复、无意义拆章或压缩必要发展。\n"
        )
    else:
        expected_line = f"系统预估本卷约为 {expected_chapters} 章，仅供参考。\n" if expected_chapters is not None else ""
        quantity_instruction = (
            "本卷未指定目标章节数。请根据阶段目标、主要阻力、人物关系、冲突升级、高潮铺垫、余波和下一卷衔接，自主决定本卷完整章节数量。\n"
            f"{expected_line}"
            "情节紧凑时可减少章节，情节复杂时可增加章节。每章应承担明确的叙事作用，避免重复情节或压缩必要铺垫。输出完整的章节节拍表。\n"
        )

    budget_chapters = target_chapters or expected_chapters or 16
    max_tokens = min(10000, max(3500, budget_chapters * 300 + 1000))

    sys_prompt = "你是一位专业编剧大师，精通章节节拍表（Beat Sheet）规划与节奏控制。"
    user_prompt = (
        f"作品：《{spec.get('meta', {}).get('title')}》 题材：{spec.get('meta', {}).get('genre')}\n"
        f"一句话梗概：{spec.get('ideation', {}).get('logline')}\n"
        f"前情摘要：\n{rolling_summary}\n"
        f"{completed_block}\n"
        f"【本卷阶段信息】：\n"
        f"第 {stage_index} 卷：《{target_stage.get('title')}》\n"
        f"- 本卷核心诉求：{anchors.get('stage_goal')}\n"
        f"- 本卷核心阻力：{anchors.get('main_obstacle')}\n"
        f"- 阶段高潮/引爆点：{anchors.get('climax_hook')}\n"
        f"- 破局跳板/转折钩子：{anchors.get('transition_springboard')}\n\n"
        f"{quantity_instruction}"
        "这些是可调整建议，后续以实际人物选择为准。输出 JSON：\n"
        "{\n"
        '  "beats": [\n'
        '    {\n'
        '      "chapter_offset": 1,\n'
        '      "title": "第1章标题",\n'
        '      "beat_type": "setup|escalation|climax|transition",\n'
        '      "summary": "本章1-2句核心推进（主角行动、核心冲突与留下的悬念）",\n'
        '      "invalidated_by": ["哪些已发生的事实会使本章前提失效，无则空数组"],\n'
        '      "planted_clues": ["可选伏笔，无则空数组"]\n'
        '    }\n'
        '  ]\n'
        "}\n"
        "不要输出任何额外解释文字。"
    )

    if plan["approved"]:
        user_prompt = user_prompt.split("这些是可调整建议")[0]
        max_tokens = min(16000, max(4200, budget_chapters * 520 + 1000))
        user_prompt += (
            "先安排节奏。严格遵守批准章数、已确认章位、线索首次出现和各卷边界，逐章展开。"
            "返回 JSON 对象 beats 数组。每章必含 title、beat_type、summary、focus 主戏、events 事件数组、"
            "emotion 情绪表现、clues 当章线索原名数组。短支线须卷内收束。"
            + json.dumps({"本卷": target_stage, "后续禁止提前": stages[stage_index:],
                          "支线边界": spec["ideation"].get("subplot_boundary"), "结局": spec["ending"],
                          "已排章位": stage_beats}, ensure_ascii=False))
    raw_beats, finish_reason = chat(
        [{"role": "system", "content": sys_prompt}, {"role": "user", "content": user_prompt}],
        max_tokens=max_tokens,
        json_mode=True,
        provider_id=provider_id,
    )
    if finish_reason == "length":
        raise ValueError("节拍表输出被截断，已保留原有节拍，请重试")
    beats_obj = _parse_beats_payload(raw_beats)
    raw_list = beats_obj.get("beats") if isinstance(beats_obj.get("beats"), list) else []

    # 计算全局章节偏移量
    md_path = get_markdown_path(novel_id)
    existing_chapters_count = 0
    if md_path.exists():
        _, chs, _ = parse_novel(md_path)
        existing_chapters_count = len(chs)

    valid_items = [b for b in raw_list if isinstance(b, dict)]
    actual_count = len(valid_items)
    default_climax_offset = 1 if actual_count == 1 else max(1, actual_count - 1)

    clean_beats = []
    for idx, b in enumerate(valid_items):
        c_offset = idx + 1
        clean_beats.append({
            "chapter_offset": c_offset,
            "global_chapter_idx": existing_chapters_count + c_offset,
            "title": _model_heading(b.get("title"), f"第 {c_offset} 章"),
            "beat_type": str(b.get("beat_type") or ("climax" if c_offset == default_climax_offset else "escalation")),
            "summary": str(b.get("summary") or "").strip(),
            "planted_clues": [str(c) for c in (b.get("planted_clues") or [])],
            "is_generated": False,
            "invalidated_by": b.get("invalidated_by", []),
            **{k: b.get(k) for k in ("focus", "events", "emotion", "clues")},
        })

    if not clean_beats:
        raise ValueError("未生成有效节拍，请重试")
    if plan["approved"]:
        for i, beat in enumerate(stage_beats):
            if not beat.get("automatic") and i < len(clean_beats):
                clean_beats[i].update({key: value for key, value in beat.items() if value})
                clean_beats[i]["automatic"] = False
    return save_stage_beats(novel_id, stage_index, clean_beats, owner=owner, automatic=True)


def save_stage_beats(novel_id, stage_index, beats, *, owner=None, automatic=False):
    """已完成节拍绑定卷号和卷内顺序，前端回传的进度不能覆盖服务端记录。"""
    with lock_novel(novel_id):
        if book_busy(novel_id) and not owner:
            raise RuntimeError("分卷写作中，请结束后再修改节拍")
        runtime = load_novel_runtime(novel_id)
        old = runtime["beats_by_stage"].get(str(stage_index), [])
        if not beats or not all(isinstance(b, dict) for b in beats):
            raise ValueError("节拍表不能为空且每章必须是对象")
        # 重新推演返回整卷计划，已落盘的节拍仍以服务端为准。
        completed = {i for i, beat in enumerate(old) if beat.get("is_generated")}
        normalized = []
        for i in range(max(len(beats), max(completed, default=-1) + 1)):
            if i in completed or i >= len(beats):
                normalized.append(old[i])
            else:
                if beats[i].get("title"):
                    validate_chapter_title(beats[i]["title"])
                same = i < len(old) and all(old[i].get(k) == beats[i].get(k)
                                            for k in ("title", "summary", "beat_type", "planted_clues"))
                auto = ((automatic and beats[i].get("automatic") is not False)
                        or (same and old[i].get("automatic") is True))
                conditions = beats[i].get("invalidated_by") if automatic else (
                    old[i].get("invalidated_by") if auto else [])
                normalized.append(dict(beats[i], chapter_offset=i + 1, automatic=auto,
                                       invalidated_by=conditions, is_generated=False, chapter_id=None, deleted=False))
        from .story_plan import validate_beats
        validate_beats(novel_id, stage_index, normalized)
        runtime["current_stage_index"] = stage_index
        runtime["current_stage_beats"] = normalized
        save_novel_runtime(novel_id, runtime)
        return load_novel_runtime(novel_id)["current_stage_beats"]


# =========================================================================
# 4. 故事状态记忆层 (Story State Memory) 滚动抽取与更新
# =========================================================================

def update_story_state_after_chapter(
    novel_id: str,
    chapter_title: str,
    chapter_content: str,
    chapter_idx: int,
    provider_id: Optional[str] = None,
    *, runtime=None, on_facts=None, screening=None,
) -> Dict[str, Any]:
    """单章落盘后触发微型增量抽取，更新 rolling_summary、characters_ledger 与 clues_ledger。"""
    if runtime is None:
        runtime = load_novel_runtime(novel_id)
    story_state = runtime.get("story_state") or {}
    curr_summary = story_state.get("rolling_summary") or ""
    characters_ledger = story_state.get("characters_ledger") or {}
    clues_ledger = story_state.get("clues_ledger") or []

    prompt = (
        "以本章实际发生的事件为准，不把未来计划视为事实。\n"
        f"【最新章节正文】：\n《{chapter_title}》\n{chapter_content}\n\n"
        "请对本章发生的故事进行微型增量抽取，输出 JSON 格式：\n"
        "{\n"
        '  "summary_delta": "本章核心事件提炼 (80-150 字，谁做了什么、产生了什么结果)",\n'
        '  "character_updates": [\n'
        '    {"name": "角色名", "current_status": "最新位置/心境/负伤/变化", "relationship": "与主角关系的变动"}\n'
        '  ],\n'
        '  "new_clues": ["本章新出现的未解伏笔或秘密"],\n'
        '  "resolved_clues": ["已回收的伏笔 ID"],\n'
        '  "facts": [{"kind":"event","value":"发生的事实","evidence":"本章逐字原句","known_by":["明确知情者"]}]\n'
        "}\n"
        "facts 的 kind 允许 event、character、relationship、clue。人物和关系另含 subject 与 field，"
        "关系另含 reason，伏笔另含稳定 clue_id 和 action（open 或 resolve）。没有则给空数组。"
    )
    try:
        delta_obj = screening
        if delta_obj is None:
            raw_delta, finish = chat(
                [{"role": "system", "content": "你是一位敏锐的故事连续性与伏笔分析师。"}, {"role": "user", "content": prompt}],
                max_tokens=3200, json_mode=True, provider_id=provider_id,
            )
            if finish == "length":
                raise ValueError("truncated_delta")
            delta_obj = extract_json(raw_delta)
        if not isinstance(delta_obj, dict):
            raise ValueError("invalid_delta")
        for key in ("new_clues", "resolved_clues", "character_updates"):
            if not isinstance(delta_obj.get(key, []), list):
                raise ValueError("invalid_delta_list")
        if not isinstance(delta_obj.get("summary_delta", ""), str):
            raise ValueError("invalid_summary")
    except Exception:
        logging.getLogger(__name__).warning("第 %s 章辅助摘要不可用，正文已保留", chapter_idx)
        delta_obj = {}

    if on_facts:
        on_facts(delta_obj.get("facts"))
    delta_summary = str(delta_obj.get("summary_delta") or "").strip()
    if delta_summary:
        if curr_summary:
            curr_summary += f"\n- {delta_summary}"
        else:
            curr_summary = delta_summary

    # 滑动窗口压缩：超过 1500 字触发 Rollup Compression
    if len(curr_summary) > 1500:
        compress_prompt = (
            f"以下是小说的长篇前情摘要，因篇幅过长，请在保留所有主线因果、核心危机与人物关系的前提下，"
            f"将其精简浓缩至 800 字以内的紧凑摘要：\n\n{curr_summary}"
        )
        try:
            compressed, _ = chat(
                [{"role": "system", "content": "你精通高信息密度的前情提要提炼。"}, {"role": "user", "content": compress_prompt}],
                max_tokens=1200,
                provider_id=provider_id,
            )
            if compressed and len(compressed.strip()) > 50:
                curr_summary = compressed.strip()
        except Exception:
            pass

    # 更新角色账本
    for cu in delta_obj.get("character_updates") or []:
        if isinstance(cu, dict) and isinstance(cu.get("name"), str) and cu["name"].strip():
            cname = cu["name"].strip()
            state = characters_ledger.setdefault(cname, {})
            for key, target in (("current_status", "current_status"), ("relationship", "relationship_with_protagonist")):
                if isinstance(cu.get(key), str) and cu[key].strip():
                    state[target] = cu[key].strip()
                    state["updated_at_chapter"] = chapter_idx

    # 更新伏笔账本
    for nc in delta_obj.get("new_clues") or []:
        if isinstance(nc, str) and nc.strip():
            clues_ledger.append({
                "clue_id": f"clue_{uuid.uuid4().hex[:6]}",
                "content": nc.strip(),
                "planted_at_chapter": chapter_idx,
                "status": "planted",
                "resolved_at_chapter": None,
            })

    resolved_keywords = [rc.strip() for rc in delta_obj.get("resolved_clues", []) if isinstance(rc, str) and rc.strip()]
    for clue in clues_ledger:
        if clue.get("status") == "planted":
            for kw in resolved_keywords:
                if kw == clue.get("clue_id"):
                    clue["status"] = "revealed"
                    clue["resolved_at_chapter"] = chapter_idx
                    break

    story_state["rolling_summary"] = curr_summary
    story_state["characters_ledger"] = characters_ledger
    story_state["clues_ledger"] = clues_ledger
    runtime["story_state"] = story_state
    save_novel_runtime(novel_id, runtime)
    return story_state


# =========================================================================
# 5. 长任务执行器与 SSE 流式推送 (StageRunner)
# =========================================================================

class StageRunner:
    def __init__(self, novel_id: str, stage_index: int, provider_id: Optional[str] = None):
        self.novel_id = novel_id
        self.stage_index = stage_index
        self.provider_id = provider_id
        self.job_id = f"job_{sanitize_filename(novel_id)}_{stage_index}_{uuid.uuid4().hex[:6]}"
        self.event_queue: queue.Queue = queue.Queue(maxsize=1000)
        self._emit_lock = threading.Lock()
        self.terminal = None
        self.is_paused = False
        self.is_cancelled = False
        self.thread: Optional[threading.Thread] = None

    def emit(self, event_type: str, data: Any):
        payload = {
            "job_id": self.job_id,
            "novel_id": self.novel_id,
            "stage_index": self.stage_index,
            "timestamp": now_iso(),
            "data": data,
        }
        # 预览断开时只丢弃积压的预览事件，终态单独留存供重连查询。
        with self._emit_lock:
            if self.terminal:
                return
            if event_type in ("stage_complete", "error", "cancelled"):
                self.terminal = event_type, payload
            try:
                self.event_queue.put_nowait((event_type, payload))
            except queue.Full:
                if event_type == "token":
                    return
                try:
                    self.event_queue.get_nowait()
                except queue.Empty:
                    pass
                self.event_queue.put_nowait((event_type, payload))

    def start(self):
        self.thread = threading.Thread(target=self._run, daemon=True)
        self.thread.start()

    def pause(self):
        self.is_paused = True
        with lock_novel(self.novel_id):
            runtime = load_novel_runtime(self.novel_id)
            runtime["status"] = "paused"
            save_novel_runtime(self.novel_id, runtime)
        self.emit("status_change", {"status": "paused"})

    def resume(self):
        self.is_paused = False
        with lock_novel(self.novel_id):
            runtime = load_novel_runtime(self.novel_id)
            runtime["status"] = "writing"
            save_novel_runtime(self.novel_id, runtime)
        self.emit("status_change", {"status": "writing"})

    def cancel(self):
        with lock_novel(self.novel_id):
            if self.terminal:
                return
            self.is_cancelled = True
            self.emit("status_change", {"status": "cancelled"})

    def _check_cancelled(self):
        if self.is_cancelled:
            raise JobCancelledError()

    def _run(self):
        stem = sanitize_filename(self.novel_id)
        if not acquire_book(stem, holder=self.job_id):
            self.emit("error", {"message": f"小说《{stem}》已有正在运行的任务，请稍后"})
            return

        try:
            spec = load_novel_spec(self.novel_id)
            if not spec:
                self.emit("error", {"message": "找不到 spec 文件"})
                return

            stage = next((s for s in spec["stages"] if s["stage_index"] == self.stage_index), None)
            if not stage:
                raise ValueError(f"找不到第 {self.stage_index} 卷")
            from .story_plan import load_plan, validate_beats
            from .chapter_guard import writing_context, check_dependencies, retry_once, screen_chapter
            plan = load_plan(stem)
            guarded = bool(plan["approved"])
            if plan["version"] and (not guarded or (plan.get("completion") or {}).get("completed")):
                raise ValueError("请先批准写作规划或检查完结状态")
            runtime = load_novel_runtime(self.novel_id)
            validate_volume_name(stage["title"])
            if runtime.get("pending_drafts"):
                raise ValueError("请先选择待定正文草稿")
            beats = runtime["beats_by_stage"].get(str(self.stage_index), [])
            if not beats:
                beats = generate_stage_beats(self.novel_id, self.stage_index, self.provider_id, owner=self.job_id)
                runtime = load_novel_runtime(self.novel_id)

            validate_beats(stem, self.stage_index, beats)
            self._check_cancelled()
            runtime["current_stage_index"] = self.stage_index
            runtime["current_stage_beats"] = beats
            runtime["status"] = "writing"
            runtime["active_job"] = {
                "job_id": self.job_id,
                "stage_index": self.stage_index,
                "total_stage_chapters": len(beats),
                "started_at": now_iso(),
                "last_heartbeat": now_iso(),
            }
            save_novel_runtime(self.novel_id, runtime)
            self.emit("init", {"total_chapters": len(beats)})

            md_path = get_markdown_path(self.novel_id)
            if not md_path.exists():
                init_novel_three_layers(self.novel_id, spec.get("meta", {}).get("title", stem), spec, runtime)

            with lock_novel(stem):
                revision = _manuscript_revision(md_path)
                meta, chapters, _ = parse_novel(md_path, repair=False)

            def remember(position, facts):
                runtime["story_state"]["source_revision"] = meta.get("story_revision")
                for attempt in range(2 if guarded else 1):
                    if attempt:
                        try:
                            facts = screen_chapter(chapters[position]["content"], "只提取正文明确事实", self.provider_id).get("facts")
                        except Exception:
                            facts = None
                    if guarded and not facts:
                        continue
                    if _remember_chapter(md_path, meta, chapters, revision, {"id": self.job_id},
                                         self.provider_id, position, cancelled=self._check_cancelled,
                                         model=lambda _: json.dumps(facts, ensure_ascii=False)):
                        runtime["memory_pending"] = None
                        return
                if guarded:
                    runtime["memory_pending"] = {"index": position, "title": chapters[position]["title"]}
                    save_novel_runtime(stem, runtime)
                    raise ValueError(f"第{position + 1}章记忆重试失败，正文已保存，请补提后继续")

            if guarded:
                material = _story_material(md_path, meta, chapters, "original")
                for pos, ref in enumerate(material.story.refs):
                    if ref in material.story.memory.gaps:
                        try:
                            delta = screen_chapter(chapters[pos]["content"], "从现稿补提事实", self.provider_id)
                        except Exception:
                            delta = {}
                        remember(pos, delta.get("facts") if isinstance(delta, dict) else None)
                        save_novel_runtime(stem, runtime)
                runtime["memory_pending"] = None
                check_dependencies(stem, meta, chapters, runtime, plan, self.provider_id)
                if "studio_edit_from" in meta:
                    meta.pop("studio_edit_from")
                    revision = _write_generated(md_path, meta, chapters, revision)

            for offset, beat in enumerate(beats, 1):
                if beat.get("deleted"):
                    raise ValueError("本卷有已删除的生成章节，请先恢复快照再继续")
                if beat.get("is_generated"):
                    continue
                # 正文与提交标记同文件原子写入。中断后仅补做故事状态更新。
                commit_key = f"{self.stage_index}:{offset}"
                committed = meta.get("stage_commits", {}).get(commit_key)
                if committed:
                    pos = committed["index"]
                    if (pos >= len(chapters) or committed["title"] != beat["title"]
                            or chapters[pos]["title"] != committed["title"]):
                        raise ValueError("已写章节与节拍不一致，请先核对目录")
                    beat.update(is_generated=True, global_chapter_idx=pos + 1)
                    update_story_state_after_chapter(stem, beat["title"], chapters[pos]["content"],
                                                     pos + 1, self.provider_id, runtime=runtime,
                                                     on_facts=lambda facts: remember(pos, facts),
                                                     screening={} if guarded else None)
                    continue

                while self.is_paused:
                    if self.is_cancelled:
                        break
                    time.sleep(0.5)

                self._check_cancelled()

                ch_offset = beat.get("chapter_offset", 1)
                global_idx = len(chapters) + 1
                ch_title = validate_chapter_title(beat.get("title") or f"第 {global_idx} 章")

                self.emit("chapter_start", {
                    "chapter_offset": ch_offset,
                    "global_chapter_idx": global_idx,
                    "title": ch_title,
                    "beat_type": beat.get("beat_type"),
                    "summary": beat.get("summary"),
                })

                material = _story_material(md_path, meta, chapters, "original")
                per_words = int(spec.get("meta", {}).get("target_words_per_chapter") or 2500)
                protagonist = spec.get("protagonist") or {}
                direction = str(beat.get("summary") or "")
                style_rule = build_style_instruction()
                focus = direction + (material.chapters[-1][1][-1200:] if material.chapters else "")
                cast = [c for c in spec.get("characters", []) if isinstance(c, dict)
                        and c.get("name") and str(c["name"]) in focus]
                setting = json.dumps({"世界": spec.get("worldview"), "主角": protagonist,
                                      "相关人物": cast, "基调": spec.get("ideation", {}).get("tone")},
                                     ensure_ascii=False)
                task = f"请直接创作【{ch_title}】完整正文，篇幅约 {per_words} 字。不要重复标题。"
                clues = "、".join(beat.get("planted_clues") or [])
                if clues:
                    direction += f"（可选伏笔：{clues}）"

                if guarded:
                    context = writing_context(plan, self.stage_index, beats, offset, _stage_history(stem, writing=True))
                    clues = ""
                    direction = beat.get("summary") or ""
                    task += "\n" + writing_context(plan, self.stage_index, beats, offset, drafting=True)

                def writing_messages(sofar):
                    messages, self.context_usage = compose(
                        material, ORIGINAL_SYS.replace("开头用「第X章」或「第X章 标题」作为标题行，", ""), task,
                        author=(setting, style_rule) if style_rule.strip() else (setting,), direction=direction,
                        hint=clues, sofar=sofar, locked=guarded or not beat.get("automatic"),
                        characters=tuple(str(c["name"]) for c in [protagonist, *cast] if c.get("name")),
                        invalidated_by=beat.get("invalidated_by") or (), upcoming=() if guarded else beats[offset:offset+2])
                    return messages

                def on_token(token):
                    self._check_cancelled()
                    self.emit("token", {"token": token})

                # 生成正文
                if guarded and commit_key in runtime.get("rewrite_attempts", {}):
                    raise ValueError("本章已用完一次重写，请核对已有草稿或恢复快照")
                body = generate_text(
                    writing_messages,
                    max_chars=int(per_words * 1.5),
                    provider_id=self.provider_id,
                    on_chunk=on_token,
                )

                screening = None
                if guarded:
                    self._check_cancelled()
                    def rewrite(issues):
                        self._check_cancelled()
                        messages = writing_messages("")
                        messages.append({"role": "user", "content": "一次合并修复全部问题，输出完整正文。"
                                         + "\n".join(issues) + "\n原稿：" + body})
                        # 请求前原子记账。即使进程在收包前退出，重启也只能回到选稿。
                        with lock_novel(stem):
                            self._check_cancelled()
                            saved = load_novel_runtime(stem)
                            if saved.get("pending_drafts") or commit_key in saved.get("rewrite_attempts", {}):
                                raise ValueError("本章已发起重写，请核对待选稿")
                            runtime.setdefault("rewrite_attempts", {})[commit_key] = 1
                            draft = runtime["pending_drafts"] = dict(
                                original=body, rewrite="", title=ch_title, stage_index=self.stage_index,
                                chapter_offset=offset, version=plan["version"], revision=revision,
                                token=uuid.uuid4().hex, issues=["重写中断或未完成，次数已用完，只能选择原稿", *issues])
                            save_novel_runtime(stem, runtime)
                        rewritten, finish = chat(messages, max_tokens=8000, provider_id=self.provider_id,
                                                 stream=True, on_chunk=on_token, attempts=1)
                        self._check_cancelled()
                        if finish != "stop" or not (rewritten or "").strip():
                            raise ValueError("改稿未完成，重写次数已用完，请选择原稿")
                        draft.update(rewrite=rewritten, issues=["改稿核验尚未完成，请核对两稿", *issues])
                        save_novel_runtime(stem, runtime)
                        return rewritten
                    key = (offset in (1, len(beats)) or beat.get("beat_type") in ("climax", "transition")
                           or bool(beat.get("clues") or beat.get("planted_clues"))
                           or any(tag in direction + str(beat.get("emotion") or "")
                                  for tag in ("含泪", "转折", "揭穿", "和好", "坦白", "分手", "告别", "摊牌")))
                    result = retry_once(body, context, key, self.provider_id, rewrite,
                                        rewrite_used=commit_key in runtime.get("rewrite_attempts", {}))
                    self._check_cancelled()
                    if result.get("issues"):
                        runtime["pending_drafts"].update(result)
                        save_novel_runtime(stem, runtime)
                        raise ValueError("重写后仍有偏移，请核对两份草稿后选择")
                    body, screening = result["body"], result["delta"]

                # 正文落盘
                with lock_novel(stem):
                    self._check_cancelled()
                    if guarded and load_plan(stem)["version"] != plan["version"]:
                        raise ValueError("批准版已变更，请重新核对节拍")
                    meta["current_volume"] = self.stage_index
                    chapters.append({"title": ch_title, "content": body, "volume": stage["title"]})
                    ensure_identities(meta, chapters)
                    cid = meta["snapshot_chapters"][str(global_idx - 1)]
                    meta.setdefault("stage_commits", {})[commit_key] = {
                        "index": global_idx - 1, "title": ch_title, "chapter_id": cid,
                    }
                    meta["words"] = meta["total_words"] = sum(len(re.sub(r"\s", "", c["content"])) for c in chapters)
                    meta["updated_at"] = now_iso()
                    revision = _write_generated(md_path, meta, chapters, revision)
                    if runtime.get("pending_drafts"):
                        runtime["pending_drafts"] = None
                        save_novel_runtime(stem, runtime)

                # 更新故事状态与节拍标记
                beat.update(is_generated=True, global_chapter_idx=global_idx, chapter_id=cid)
                new_story_state = update_story_state_after_chapter(
                    self.novel_id, ch_title, body, global_idx, self.provider_id, runtime=runtime,
                    on_facts=lambda facts: remember(global_idx - 1, facts), screening=screening
                )
                runtime["story_state"] = new_story_state

                self.emit("chapter_end", {
                    "global_chapter_idx": global_idx,
                    "title": ch_title,
                    "words": len(re.sub(r"\s", "", body)),
                })
                self.emit("story_state_sync", new_story_state)

            with lock_novel(stem):
                self._check_cancelled()
                runtime["status"] = "awaiting_review"
                runtime["active_job"] = None
                save_novel_runtime(self.novel_id, runtime)
                self.emit("stage_complete", {
                    "stage_index": self.stage_index,
                    "message": f"第 {self.stage_index} 阶段全部章节生成完毕，请复盘检查点报告",
                })

        except RuntimeUnavailable as e:
            self.emit("error", {"error": str(e)})
        except Exception as e:
            if self.is_cancelled:
                self.emit("cancelled", {"message": "任务已取消"})
                runtime = load_novel_runtime(self.novel_id)
                runtime["status"] = "idle"
                runtime["active_job"] = None
                save_novel_runtime(self.novel_id, runtime)
            else:
                self.emit("error", {"error": str(e)})
                runtime = load_novel_runtime(self.novel_id)
                runtime["status"] = "failed"
                runtime["active_job"] = None
                save_novel_runtime(self.novel_id, runtime)
        finally:
            release_book(stem, self.job_id)
            with _RUNNER_LOCK:
                ACTIVE_RUNNERS.pop(self.job_id, None)
                if self.terminal:
                    kind, _ = self.terminal
                    _STAGE_RESULTS[self.job_id] = {
                        "job_id": self.job_id, "novel_id": stem, "stage_index": self.stage_index,
                        "status": {"stage_complete": "awaiting_review", "error": "failed",
                                   "cancelled": "cancelled"}[kind],
                        "is_active": False,
                    }
                    if len(_STAGE_RESULTS) > 128:
                        _STAGE_RESULTS.pop(next(iter(_STAGE_RESULTS)))


def start_stage_generation(novel_id: str, stage_index: int, provider_id: Optional[str] = None) -> StageRunner:
    stem = sanitize_filename(novel_id)
    with _RUNNER_LOCK:
        for r in ACTIVE_RUNNERS.values():
            if r.novel_id == stem and not r.is_cancelled:
                raise RuntimeError(f"小说《{stem}》已有任务运行中 (job_id: {r.job_id})")

        runner = StageRunner(stem, stage_index, provider_id)
        if not acquire_book(stem, holder=runner.job_id):
            raise RuntimeError(f"小说《{stem}》已有任务运行中")
        ACTIVE_RUNNERS[runner.job_id] = runner
        try:
            runner.start()
        except Exception:
            ACTIVE_RUNNERS.pop(runner.job_id, None)
            release_book(stem, runner.job_id)
            raise
        return runner


def get_stage_runner(job_id: str) -> Optional[StageRunner]:
    with _RUNNER_LOCK:
        return ACTIVE_RUNNERS.get(job_id)


# =========================================================================
# 6. 阶段检查点偏差评估与大纲回写闭环 (Checkpoint Review & Write-Back)
# =========================================================================

def evaluate_stage_checkpoint(novel_id: str, stage_index: int, provider_id: Optional[str] = None) -> Dict[str, Any]:
    """汇总分析当前阶段正文与设定集锚点的达成度与偏差，并提出下一阶段修订建议。"""
    spec = load_novel_spec(novel_id)
    if not spec:
        raise ValueError("未找到小说设定集")
    runtime = load_novel_runtime(novel_id)

    stages = spec.get("stages") or []
    curr_stage = next((s for s in stages if s.get("stage_index") == stage_index), None)
    if not curr_stage:
        raise ValueError(f"未找到第 {stage_index} 阶段")

    anchors = curr_stage.get("anchors") or {}
    from .story_plan import load_plan
    plan = load_plan(novel_id)
    history = _stage_history(novel_id, stage_index if plan["approved"] else None)
    if plan["approved"]:
        history = ("初始规划：" + json.dumps(plan["initial"], ensure_ascii=False)
                   + "\n批准版本：" + json.dumps(spec, ensure_ascii=False)
                   + "\n本卷节拍：" + json.dumps(runtime["beats_by_stage"].get(str(stage_index)), ensure_ascii=False)
                   + "\n逐章实证（区分原定与实际）：" + history)
    prompt = (
        f"作品：《{spec.get('meta', {}).get('title')}》 阶段：第 {stage_index} 卷《{curr_stage.get('title')}》\n"
        f"原设阶段目标：{anchors.get('stage_goal')}\n"
        f"原设阶段高潮：{anchors.get('climax_hook')}\n"
        f"原设破局跳板：{anchors.get('transition_springboard')}\n\n"
        f"现稿证据与章尾（未覆盖处勿推断）：\n{history}\n\n"
        "请分析实际因果和人物变化，允许合理偏离原计划，做阶段复盘偏差评估，并针对后续分卷大纲给出自适应调整建议，输出 JSON：\n"
        "{\n"
        '  "goal_achievement_pct": 90,\n'
        '  "deviation_summary": "原设高潮与实际正文的契合与偏差总结 (80-150字)",\n'
        '  "character_growth_notes": "主角及重要配角在这一卷的心态与实力实际跃迁",\n'
        '  "suggested_next_stage_adjustments": {\n'
        f'    "stage_index": {stage_index + 1},\n'
        '    "recommended_stage_goal": "推荐修订的下一阶段诉求",\n'
        '    "recommended_main_obstacle": "推荐修订的下一阶段阻力",\n'
        '    "recommended_climax_hook": "推荐修订的下一阶段高潮",\n'
        '    "recommended_transition": "推荐修订的下一阶段跳板"\n'
        '  }\n'
        "}\n"
        "不要输出其他多余文字。"
    )
    raw_eval, _ = chat(
        [{"role": "system", "content": "你是一位敏锐严谨的小说总编审，精通大纲追踪与剧情对齐。"}, {"role": "user", "content": prompt}],
        max_tokens=2000,
        json_mode=True,
        provider_id=provider_id,
    )
    report = extract_json(raw_eval) or {}

    # 评估在锁外调用模型，写入前重新读取最新进度。
    with lock_novel(novel_id):
        runtime = load_novel_runtime(novel_id)
        runtime["checkpoints"].append({
            "stage_index": stage_index,
            "completed_at": now_iso(),
            "report": report,
        })
        save_novel_runtime(novel_id, runtime)
    return report


def apply_checkpoint_writeback(novel_id: str, stage_index: int, spec_modifications: Dict[str, Any]) -> bool:
    """创作者点击确认采纳后，将检查点建议自适应回写至 novel_spec.json 的后续阶段锚点。"""
    # 已取消的任务仍需清理运行状态。等待时不能占用它的写盘锁。
    with _RUNNER_LOCK:
        closing = next((r.thread for r in ACTIVE_RUNNERS.values()
                        if r.novel_id == novel_id and r.is_cancelled), None)
    if closing and closing.is_alive():
        closing.join(timeout=1)
    with lock_novel(novel_id):
        spec = load_novel_spec(novel_id)
        if not spec:
            raise ValueError("未找到小说设定集")

        from .story_plan import load_plan
        if load_plan(novel_id)["approved"]:
            raise ValueError("请在规划预览中确认调整，保留作者批准版")
        stages = spec_modifications.get("stages") if isinstance(spec_modifications, dict) else None
        if not isinstance(stages, list):
            raise ValueError("缺少下一卷修订内容")
        target = next((s for s in stages if isinstance(s, dict) and s.get("stage_index") == stage_index + 1), None)
        anchors = target and target.get("anchors")
        keys = ("stage_goal", "main_obstacle", "climax_hook", "transition_springboard")
        if not isinstance(anchors, dict) or not any(isinstance(anchors.get(k), str) and anchors[k].strip() for k in keys):
            raise ValueError("缺少下一卷有效锚点")
        if book_busy(novel_id):
            raise RuntimeError("写作中不能回写复盘")
        current = next((s for s in spec["stages"] if s["stage_index"] == stage_index + 1), None)
        if current:
            current["anchors"].update({k: anchors[k].strip() for k in keys
                                       if isinstance(anchors.get(k), str) and anchors[k].strip()})
        else:
            validate_volume_name(target.get("title") or "")
            spec["stages"].append(target)
        runtime = load_novel_runtime(novel_id)
        runtime["current_stage_index"] = stage_index + 1
        runtime["status"] = "idle"
        runtime["current_stage_beats"] = runtime["beats_by_stage"].get(str(stage_index + 1), [])
        save_novel_spec(novel_id, spec)
        save_novel_runtime(novel_id, runtime)
        return True
