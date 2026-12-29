"""Data models, JSON Schema validators, and Three-Layer storage management for Original Novel Studio."""

import json
import os
import re
import time
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from app import (
    NOVELS_DIR,
    lock_novel,
    now_iso,
    parse_novel,
    read_meta_only,
    sanitize_filename,
    write_novel,
)

SCHEMA_VERSION = "2.0.0"

VALID_STATUSES = {
    "idle",
    "planning_beats",
    "writing",
    "paused",
    "awaiting_review",
    "completed",
    "failed",
}


def get_spec_path(novel_id: str) -> Path:
    stem = sanitize_filename(novel_id)
    return NOVELS_DIR / f"{stem}.spec.json"


def get_runtime_path(novel_id: str) -> Path:
    stem = sanitize_filename(novel_id)
    return NOVELS_DIR / f"{stem}.runtime.json"


def get_markdown_path(novel_id: str) -> Path:
    stem = sanitize_filename(novel_id)
    return NOVELS_DIR / f"{stem}.md"


def _parse_expected_chapters(value: Any) -> Optional[int]:
    """解析分卷预估章数：合法正整数与历史正整数字符串保留，缺失或无效返回 None。"""
    if value is None or value == "" or isinstance(value, bool):
        return None
    if type(value) is int:
        return value if value > 0 else None
    if isinstance(value, str):
        s = value.strip()
        if s.isascii() and s.isdigit():
            n = int(s)
            return n if n > 0 else None
    return None


def _parse_target_chapters(value: Any, stage_index: int) -> Optional[int]:
    """严格校验用户设定的分卷目标章数：空值/None 为自动，仅接受 1～30 的整数。"""
    if value is None or value == "":
        return None
    if isinstance(value, bool) or type(value) is not int or not (1 <= value <= 30):
        raise ValueError(f"第 {stage_index} 卷目标章节数必须为 1～30 的整数或留空")
    return value


def validate_spec(data: Any) -> Dict[str, Any]:
    """严格校验 novel_spec.json 数据结构。校验不通过抛出 ValueError。"""
    if not isinstance(data, dict):
        raise ValueError("spec 必须为 JSON 对象 (dict)")

    schema_version = data.get("schema_version") or SCHEMA_VERSION
    if str(schema_version) != SCHEMA_VERSION:
        raise ValueError(f"schema_version 必须为 '{SCHEMA_VERSION}'")

    meta = data.get("meta")
    if not isinstance(meta, dict):
        raise ValueError("缺少 meta 对象")
    title = (meta.get("title") or "").strip()
    if not title:
        raise ValueError("meta.title 不能为空")
    genre = (meta.get("genre") or "").strip()
    if not genre:
        raise ValueError("meta.genre 不能为空")

    ideation = data.get("ideation")
    if not isinstance(ideation, dict):
        raise ValueError("缺少 ideation 对象")
    logline = (ideation.get("logline") or "").strip()
    if not logline:
        raise ValueError("ideation.logline 不能为空")

    protagonist = data.get("protagonist")
    if not isinstance(protagonist, dict):
        raise ValueError("缺少 protagonist 对象")
    p_name = (protagonist.get("name") or "").strip()
    if not p_name:
        raise ValueError("protagonist.name 不能为空")

    ending = data.get("ending")
    if not isinstance(ending, dict):
        raise ValueError("缺少 ending 对象")

    stages = data.get("stages")
    if not isinstance(stages, list):
        raise ValueError("stages 必须为数组 (list)")

    # 规范化并清洗各层结构，补全默认值
    normalized_meta = {
        "title": title,
        "genre": genre,
        "selected_trope": meta.get("selected_trope") if isinstance(meta.get("selected_trope"), str) else None,
        "target_total_words": int(meta.get("target_total_words") or 300000),
        "target_stages_count": int(meta.get("target_stages_count") or len(stages) or 4),
        "target_words_per_chapter": int(meta.get("target_words_per_chapter") or 2500),
    }

    normalized_ideation = {
        "logline": logline,
        "hook": str(ideation.get("hook") or "").strip(),
        "reader_expectation": str(ideation.get("reader_expectation") or "").strip(),
        "theme": str(ideation.get("theme") or "").strip(),
        "tone": str(ideation.get("tone") or "").strip(),
        "subplot_boundary": str(ideation.get("subplot_boundary") or "").strip(),
    }

    worldview = data.get("worldview") if isinstance(data.get("worldview"), dict) else {}
    normalized_worldview = {
        "background": str(worldview.get("background") or "").strip(),
        "special_rules": str(worldview.get("special_rules") or "").strip(),
        "taboos": str(worldview.get("taboos") or "").strip(),
    }

    normalized_protagonist = {
        "id": str(protagonist.get("id") or "char_protagonist"),
        "name": p_name,
        "role": str(protagonist.get("role") or "").strip(),
        "want": str(protagonist.get("want") or "").strip(),
        "need": str(protagonist.get("need") or "").strip(),
        "flaw": str(protagonist.get("flaw") or "").strip(),
        "arc": str(protagonist.get("arc") or "").strip(),
    }

    characters = data.get("characters") if isinstance(data.get("characters"), list) else []
    normalized_characters = []
    for idx, c in enumerate(characters):
        if isinstance(c, dict):
            c_name = str(c.get("name") or "").strip()
            if c_name:
                normalized_characters.append({
                    "id": str(c.get("id") or f"char_{idx + 1}"),
                    "name": c_name,
                    "relation_type": str(c.get("relation_type") or "ally_friend"),
                    "role_desc": str(c.get("role_desc") or "").strip(),
                    "bond_or_conflict": str(c.get("bond_or_conflict") or "").strip(),
                })

    normalized_ending = {
        "climax_vision": str(ending.get("climax_vision") or "").strip(),
        "core_dilemma": str(ending.get("core_dilemma") or "").strip(),
        "ultimate_cost": str(ending.get("ultimate_cost") or "").strip(),
        "resolution_tone": str(ending.get("resolution_tone") or "").strip(),
    }

    normalized_stages = []
    for idx, st in enumerate(stages):
        if isinstance(st, dict):
            st_idx = int(st.get("stage_index") or (idx + 1))
            st_title = str(st.get("title") or f"第 {st_idx} 阶段").strip()
            anchors = st.get("anchors") if isinstance(st.get("anchors"), dict) else {}
            clues = st.get("clues", [])
            if not isinstance(clues, list) or any(
                not isinstance(c, dict) or not isinstance(c.get("text"), str) or not c["text"].strip()
                or type(c.get("earliest")) is not int or not 1 <= c["earliest"] <= 30 for c in clues
            ):
                raise ValueError(f"第 {st_idx} 卷线索须包含内容及最早章（1～30）")
            normalized_stages.append({
                "stage_index": st_idx,
                "title": st_title,
                "expected_chapters": _parse_expected_chapters(st.get("expected_chapters")),
                "target_chapters": _parse_target_chapters(st.get("target_chapters"), st_idx),
                "clues": [{"text": c["text"].strip(), "earliest": c["earliest"]} for c in clues],
                "anchors": {
                    **{k: str(anchors.get(k) or "").strip() for k in ("key_events", "relationships", "boundary")},
                    "stage_goal": str(anchors.get("stage_goal") or "").strip(),
                    "main_obstacle": str(anchors.get("main_obstacle") or "").strip(),
                    "climax_hook": str(anchors.get("climax_hook") or "").strip(),
                    "transition_springboard": str(anchors.get("transition_springboard") or "").strip(),
                },
            })

    locked_fields = data.get("locked_fields") if isinstance(data.get("locked_fields"), list) else []
    clean_locked = [str(f).strip() for f in locked_fields if str(f).strip()]

    return {
        "schema_version": SCHEMA_VERSION,
        "locked_fields": clean_locked,
        "meta": normalized_meta,
        "ideation": normalized_ideation,
        "worldview": normalized_worldview,
        "protagonist": normalized_protagonist,
        "characters": normalized_characters,
        "ending": normalized_ending,
        "stages": normalized_stages,
    }


def validate_runtime(data: Any) -> Dict[str, Any]:
    """校验 novel_runtime.json 结构。"""
    if not isinstance(data, dict):
        raise ValueError("runtime 必须为 JSON 对象 (dict)")

    status = data.get("status") or "idle"
    if status not in VALID_STATUSES:
        raise ValueError(f"无效的 status: {status}，允许值为 {VALID_STATUSES}")

    schema_version = data.get("schema_version") or SCHEMA_VERSION
    current_stage_index = int(data.get("current_stage_index") or 1)
    active_job = data.get("active_job") if isinstance(data.get("active_job"), dict) else None

    current_stage_beats = []
    for idx, b in enumerate(data.get("current_stage_beats") or []):
        if isinstance(b, dict):
            current_stage_beats.append({
                "chapter_offset": int(b.get("chapter_offset") or (idx + 1)),
                "global_chapter_idx": int(b.get("global_chapter_idx") or (idx + 1)),
                "title": str(b.get("title") or f"第 {idx + 1} 章").strip(),
                "beat_type": str(b.get("beat_type") or "setup"),
                "summary": str(b.get("summary") or "").strip(),
                "focus": str(b.get("focus") or "").strip(),
                "emotion": str(b.get("emotion") or "").strip(),
                **{k: [str(v).strip() for v in b[k] if str(v).strip()] if isinstance(b.get(k), list)
                   else [] for k in ("events", "clues")},
                "planted_clues": [str(c) for c in (b.get("planted_clues") or [])],
                "automatic": b.get("automatic") is True,
                "invalidated_by": [v for v in b["invalidated_by"] if isinstance(v, str) and v.strip()]
                                  if isinstance(b.get("invalidated_by"), list) else [],
                "is_generated": bool(b.get("is_generated", False)),
                "chapter_id": b.get("chapter_id"),
                "deleted": bool(b.get("deleted")),
            })

    story_state = data.get("story_state") if isinstance(data.get("story_state"), dict) else {}
    normalized_story_state = {
        "source_revision": story_state.get("source_revision"),
        "rolling_summary": str(story_state.get("rolling_summary") or "").strip(),
        "characters_ledger": story_state.get("characters_ledger") if isinstance(story_state.get("characters_ledger"), dict) else {},
        "clues_ledger": story_state.get("clues_ledger") if isinstance(story_state.get("clues_ledger"), list) else [],
    }

    # 旧版只保存当前卷。切卷前将其纳入按卷索引，保留已保存的其他卷。
    stored = data.get("beats_by_stage") or {}
    beats_by_stage = {str(k): v for k, v in stored.items() if isinstance(v, list)}
    if current_stage_beats:
        beats_by_stage[str(current_stage_index)] = current_stage_beats

    checkpoints = data.get("checkpoints") if isinstance(data.get("checkpoints"), list) else []
    pending = data.get("pending_drafts") if isinstance(data.get("pending_drafts"), dict) else None
    attempts = data.get("rewrite_attempts", {})
    if not isinstance(attempts, dict) or any(value != 1 for value in attempts.values()):
        raise ValueError("章节重写记录损坏")
    attempts = attempts.copy()
    if pending and pending.get("stage_index") and pending.get("chapter_offset"):
        # 旧版本仅在重写完成后才生成待选稿，选稿后仍需保留记录。
        attempts[f"{pending['stage_index']}:{pending['chapter_offset']}"] = 1

    return {
        "schema_version": schema_version,
        "status": status,
        "current_stage_index": current_stage_index,
        "active_job": active_job,
        "current_stage_beats": current_stage_beats,
        "beats_by_stage": beats_by_stage,
        "story_state": normalized_story_state,
        "checkpoints": checkpoints,
        "pending_drafts": pending,
        "rewrite_attempts": attempts,
        "memory_pending": data.get("memory_pending") if isinstance(data.get("memory_pending"), dict) else None,
        "dependency_conflicts": [v for v in data.get("dependency_conflicts") or [] if isinstance(v, str)],
    }


def default_runtime() -> Dict[str, Any]:
    return {
        "schema_version": SCHEMA_VERSION,
        "status": "idle",
        "current_stage_index": 1,
        "active_job": None,
        "current_stage_beats": [],
        "beats_by_stage": {},
        "story_state": {
            "rolling_summary": "",
            "characters_ledger": {},
            "clues_ledger": [],
        },
        "checkpoints": [],
    }


def _atomic_write_json(p: Path, payload: Dict[str, Any]) -> None:
    """Write JSON atomically with a brief Windows PermissionError retry loop."""
    dir_name = p.parent
    dir_name.mkdir(parents=True, exist_ok=True)
    tmp_p = dir_name / f".tmp_{p.stem}_{os.getpid()}_{time.time_ns()}.tmp"
    try:
        with open(tmp_p, "w", encoding="utf-8") as f:
            json.dump(payload, f, ensure_ascii=False, indent=2)
        for attempt in range(5):
            try:
                os.replace(str(tmp_p), str(p))
                break
            except PermissionError:
                if attempt == 4:
                    raise
                time.sleep(0.02 * (attempt + 1))
    except Exception:
        try:
            if tmp_p.exists():
                tmp_p.unlink()
        except Exception:
            pass
        raise


def load_novel_spec(novel_id: str) -> Optional[Dict[str, Any]]:
    stem = sanitize_filename(novel_id)
    p = get_spec_path(stem)
    with lock_novel(stem):
        if not p.exists():
            return None
        try:
            with open(p, "r", encoding="utf-8") as f:
                return json.load(f)
        except Exception:
            return None


def save_novel_spec(novel_id: str, spec_dict: Dict[str, Any]) -> bool:
    clean_spec = validate_spec(spec_dict)
    stem = sanitize_filename(novel_id)
    p = get_spec_path(stem)
    with lock_novel(stem):
        _atomic_write_json(p, clean_spec)
    return True


class RuntimeUnavailable(RuntimeError):
    pass


def _read_runtime(path):
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        # 磁盘文件必须能识别为运行状态；默认值仅用于初始化和兼容旧版单卷结构。
        if (not isinstance(data, dict) or data.get("schema_version", SCHEMA_VERSION) != SCHEMA_VERSION
                or type(data.get("current_stage_index")) is not int or data["current_stage_index"] < 1
                or not ("current_stage_beats" in data or "beats_by_stage" in data)
                or data.get("status", "idle") not in VALID_STATUSES
                or not isinstance(data.get("active_job"), (dict, type(None)))):
            raise ValueError()
        for key, kind in (("beats_by_stage", dict), ("story_state", dict), ("checkpoints", list)):
            if key in data and not isinstance(data[key], kind):
                raise ValueError()
        story = data.get("story_state", {})
        if (not isinstance(story.get("characters_ledger", {}), dict)
                or not isinstance(story.get("clues_ledger", []), list)
                or not isinstance(story.get("rolling_summary", ""), str)
                or any(not k.isdecimal() or int(k) < 1 for k in data.get("beats_by_stage", {}))):
            raise ValueError()
        groups = [data.get("current_stage_beats", []), *data.get("beats_by_stage", {}).values()]
        if any(not isinstance(group, list) or any(not isinstance(b, dict) for b in group)
               for group in groups):
            raise ValueError()
        for group in groups:
            for beat in group:
                if (not isinstance(beat.get("title"), str) or not beat["title"].strip()
                        or not isinstance(beat.get("is_generated", False), bool)
                        or not isinstance(beat.get("planted_clues", []), list)):
                    raise ValueError()
        return validate_runtime(data)
    except (OSError, ValueError, TypeError, OverflowError) as exc:
        raise RuntimeUnavailable("运行状态损坏或不可读，已停止覆盖，请检查运行文件或恢复备份") from exc


def load_novel_runtime(novel_id: str) -> Dict[str, Any]:
    stem = sanitize_filename(novel_id)
    p = get_runtime_path(stem)
    with lock_novel(stem):
        if not p.exists():
            md = get_markdown_path(stem)
            if md.exists() and read_meta_only(md).get("stage_commits"):
                raise RuntimeUnavailable("已存在分卷记录，但运行文件缺失，请恢复备份")
            return default_runtime()
        runtime = _read_runtime(p)
        # Markdown 与章节身份同一次提交。读取时投影到节拍，不在 GET 中回写。
        md = get_markdown_path(stem)
        if md.exists():
            meta = read_meta_only(md)
            commits = meta.get("stage_commits", {})
            if commits and (not meta.get("story_revision") or
                            runtime["story_state"].get("source_revision") != meta["story_revision"]):
                runtime["story_state"] = default_runtime()["story_state"]
            positions = {v: int(k) for k, v in meta.get("snapshot_chapters", {}).items()}
            for stage, beats in runtime["beats_by_stage"].items():
                for offset, beat in enumerate(beats, 1):
                    record = commits.get(f"{stage}:{offset}", {})
                    cid = record.get("chapter_id") or beat.get("chapter_id")
                    if not cid:
                        continue
                    beat.update(chapter_id=cid, deleted=cid not in positions)
                    if cid in positions:
                        beat["global_chapter_idx"] = positions[cid] + 1
                        if record.get("title"):
                            beat["title"] = record["title"]
        return runtime


def save_novel_runtime(novel_id: str, runtime_dict: Dict[str, Any]) -> bool:
    clean_runtime = validate_runtime(runtime_dict)
    stem = sanitize_filename(novel_id)
    p = get_runtime_path(stem)
    with lock_novel(stem):
        if p.exists():
            _read_runtime(p)
        _atomic_write_json(p, clean_runtime)
    return True


def init_novel_three_layers(
    novel_id: str,
    title: str,
    spec_dict: Dict[str, Any],
    runtime_dict: Optional[Dict[str, Any]] = None,
) -> Tuple[Path, Path, Path]:
    """初始化三层物理落盘：<id>.spec.json, <id>.runtime.json, <id>.md。"""
    stem = sanitize_filename(novel_id or title)
    spec_p = get_spec_path(stem)
    runtime_p = get_runtime_path(stem)
    md_p = get_markdown_path(stem)

    clean_spec = validate_spec(spec_dict)
    clean_runtime = validate_runtime(runtime_dict or default_runtime())

    with lock_novel(stem):
        # 1. 写入 spec
        save_novel_spec(stem, clean_spec)
        # 2. 写入 runtime
        save_novel_runtime(stem, clean_runtime)
        # 3. 写入 md (若尚不存在正文)
        if not md_p.exists():
            meta = {
                "id": stem,
                "title": title,
                "type": "original",
                "schema_version": SCHEMA_VERSION,
                "spec_ref": f"{stem}.spec.json",
                "runtime_ref": f"{stem}.runtime.json",
                "current_volume": 1,
                "words": 0,
                "total_words": 0,
                "created_at": now_iso(),
                "updated_at": now_iso(),
            }
            write_novel(md_p, meta, [])

    return spec_p, runtime_p, md_p


def get_field_by_path(root: Dict[str, Any], path: str) -> Any:
    """按点分隔路径读取字典值：如 'protagonist.want'。"""
    parts = path.split(".")
    curr = root
    for p in parts:
        if isinstance(curr, dict) and p in curr:
            curr = curr[p]
        else:
            return None
    return curr


def set_field_by_path(root: Dict[str, Any], path: str, val: Any) -> None:
    """按点分隔路径设置字典值：如 'protagonist.want'。"""
    parts = path.split(".")
    curr = root
    for p in parts[:-1]:
        if p not in curr or not isinstance(curr[p], dict):
            curr[p] = {}
        curr = curr[p]
    curr[parts[-1]] = val


def apply_locked_fields(
    base_spec: Optional[Dict[str, Any]],
    new_spec: Dict[str, Any],
    locked_fields: Optional[List[str]] = None,
) -> Dict[str, Any]:
    """根据 locked_fields 列表，将 base_spec 中对应被锁定的字段值回填到 new_spec 中，确保不被覆盖。"""
    if not base_spec:
        return new_spec
    locks = locked_fields or new_spec.get("locked_fields") or base_spec.get("locked_fields") or []
    for field_path in locks:
        orig_val = get_field_by_path(base_spec, field_path)
        if orig_val is not None:
            set_field_by_path(new_spec, field_path, orig_val)
    new_spec["locked_fields"] = list(set(locks))
    return new_spec


# =========================================================================
# 草稿箱存储管理 (Drafts Box，允许半成品设定，不走严格 validate_spec)
# =========================================================================

def get_drafts_dir() -> Path:
    """获取原创草稿箱目录（随 NOVELS_DIR 动态解析以保证测试隔离）。"""
    d = NOVELS_DIR / "_drafts"
    d.mkdir(parents=True, exist_ok=True)
    return d


def _normalize_draft_id(draft_id: Any) -> str:
    """规范化草稿 ID，仅保留安全字符，防止路径穿越。"""
    raw = str(draft_id or "").strip()
    cleaned = re.sub(r"[^a-zA-Z0-9_\-]", "", raw)
    return cleaned[:64]


def _extract_draft_summary(draft: Dict[str, Any]) -> Dict[str, Any]:
    """提取草稿列表展示所需的摘要字段。"""
    spec = draft.get("spec") if isinstance(draft.get("spec"), dict) else {}
    meta = spec.get("meta") if isinstance(spec.get("meta"), dict) else {}
    ideation = spec.get("ideation") if isinstance(spec.get("ideation"), dict) else {}
    title = (draft.get("title") or meta.get("title") or "").strip() or "未命名草稿"
    genre = (draft.get("genre") or meta.get("genre") or "").strip() or "未选题材"
    logline = (ideation.get("logline") or "").strip()
    return {
        "draft_id": draft.get("draft_id", ""),
        "title": title,
        "genre": genre,
        "logline_preview": logline[:80],
        "active_station": int(draft.get("active_station") or 1),
        "current_stage_index": int(draft.get("current_stage_index") or 1),
        "updated_at": draft.get("updated_at") or now_iso(),
        "created_at": draft.get("created_at") or draft.get("updated_at") or now_iso(),
    }


def list_studio_drafts() -> List[Dict[str, Any]]:
    """按更新时间倒序列出草稿箱中的所有草稿摘要。"""
    drafts_dir = get_drafts_dir()
    items: List[Dict[str, Any]] = []
    for p in drafts_dir.glob("*.json"):
        try:
            data = json.loads(p.read_text(encoding="utf-8"))
            if isinstance(data, dict):
                if not data.get("draft_id"):
                    data["draft_id"] = p.stem
                items.append(_extract_draft_summary(data))
        except Exception:
            continue
    items.sort(key=lambda x: str(x.get("updated_at") or ""), reverse=True)
    return items


def load_studio_draft(draft_id: str) -> Optional[Dict[str, Any]]:
    """读取指定草稿的完整内容。"""
    clean_id = _normalize_draft_id(draft_id)
    if not clean_id:
        return None
    p = get_drafts_dir() / f"{clean_id}.json"
    if not p.exists():
        return None
    try:
        data = json.loads(p.read_text(encoding="utf-8"))
        if isinstance(data, dict):
            data["draft_id"] = clean_id
            return data
    except Exception:
        return None
    return None


def save_studio_draft(payload: Dict[str, Any], draft_id: Optional[str] = None) -> Dict[str, Any]:
    """保存或更新半成品草稿到草稿箱。"""
    if not isinstance(payload, dict):
        raise ValueError("草稿数据必须为 JSON 对象")
    spec = payload.get("spec")
    if not isinstance(spec, dict):
        raise ValueError("缺少 spec 对象")

    clean_id = _normalize_draft_id(draft_id or payload.get("draft_id"))
    if not clean_id:
        clean_id = f"draft_{int(time.time() * 1000)}_{os.getpid()}"

    drafts_dir = get_drafts_dir()
    p = drafts_dir / f"{clean_id}.json"
    existing_created_at = None
    if p.exists():
        try:
            old = json.loads(p.read_text(encoding="utf-8"))
            if isinstance(old, dict):
                existing_created_at = old.get("created_at")
        except Exception:
            pass

    meta = spec.get("meta") if isinstance(spec.get("meta"), dict) else {}
    title = (payload.get("title") or meta.get("title") or "").strip() or "未命名草稿"
    genre = (payload.get("genre") or meta.get("genre") or "").strip() or "未选题材"
    now = now_iso()

    record: Dict[str, Any] = {
        "draft_id": clean_id,
        "title": title,
        "genre": genre,
        "novelId": payload.get("novelId") or title,
        "active_station": int(payload.get("active_station") or payload.get("activeStation") or 1),
        "current_stage_index": int(payload.get("current_stage_index") or payload.get("currentStageIndex") or 1),
        "beatsByStage": payload.get("beatsByStage") if isinstance(payload.get("beatsByStage"), dict) else {},
        "dirtyBeats": payload.get("dirtyBeats") if isinstance(payload.get("dirtyBeats"), dict) else {},
        "spec": spec,
        "created_at": existing_created_at or now,
        "updated_at": now,
    }
    _atomic_write_json(p, record)
    return record


def delete_studio_draft(draft_id: str) -> bool:
    """删除指定草稿，成功返回 True，不存在返回 False。"""
    clean_id = _normalize_draft_id(draft_id)
    if not clean_id:
        return False
    p = get_drafts_dir() / f"{clean_id}.json"
    if not p.exists():
        return False
    p.unlink()
    return True
