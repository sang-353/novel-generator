"""作品与章节的稳定标识。复用快照字段，读取时不生成新标识。"""
import hashlib
import json
import uuid


class IdentityConflict(ValueError):
    pass


def _directory(chapters):
    volume = "正文"
    entries = []
    for c in chapters:
        volume = (c.get("volume") or "").strip() or volume
        entries.append((c["title"].strip(), volume))
    return hashlib.sha256(json.dumps(entries, ensure_ascii=False).encode()).hexdigest()


def validate_identity_integrity(meta, chapters, *, writing=False):
    ids = meta.get("snapshot_chapters", {})
    version = meta.get("identity_version")
    book = meta.get("snapshot_book_id")
    if version not in (None, 1) or not isinstance(ids, dict):
        raise IdentityConflict("身份版本或章节映射异常")
    if (book is not None or version) and (not isinstance(book, str) or not book.strip()):
        raise IdentityConflict("作品标识异常")
    keys = {str(i) for i in range(len(chapters))}
    if (not ids.keys() <= keys or any(not isinstance(v, str) or not v.strip() for v in ids.values())
            or len(set(ids.values())) != len(ids)):
        raise IdentityConflict("章节标识重复、无效或越界")
    count = int(meta.get("original_count") or 0)
    if not 0 <= count <= len(chapters):
        raise IdentityConflict("原作区域异常")
    if version:
        if not writing and (ids.keys() != keys or meta.get("identity_directory") != _directory(chapters)):
            raise IdentityConflict("目录与身份记录不一致，请先核对外部修改")
        if meta.get("original_chapter_ids") != [ids.get(str(i)) for i in range(count)]:
            raise IdentityConflict("原作章节身份不一致")


def ensure_identities(meta, chapters):
    validate_identity_integrity(meta, chapters, writing=True)
    ids = dict(meta.get("snapshot_chapters", {}))
    for i in range(len(chapters)):
        if str(i) not in ids:
            ids[str(i)] = uuid.uuid4().hex
    meta.setdefault("snapshot_book_id", uuid.uuid4().hex)
    meta["snapshot_chapters"] = ids
    meta["original_chapter_ids"] = [ids[str(i)] for i in range(int(meta.get("original_count") or 0))]
    meta["identity_version"] = 1
    meta["identity_directory"] = _directory(chapters)


def check_identity(data, meta, index=None, *, chapter_count=None):
    if data.get("book_id") is not None and data["book_id"] != meta.get("snapshot_book_id"):
        raise IdentityConflict("作品已变更，请刷新")
    ids = meta.get("snapshot_chapters", {})
    if data.get("chapter_id") is not None and data["chapter_id"] != ids.get(str(index)):
        raise IdentityConflict("章节已变更，请刷新")
    if data.get("chapter_ids") is not None:
        count = len(ids) if chapter_count is None else chapter_count
        if data["chapter_ids"] != [ids.get(str(i)) for i in range(count)]:
            raise IdentityConflict("目录身份已变更，请刷新")


def bind_legacy_commits(meta, chapters):
    pending = [c for c in meta.get("stage_commits", {}).values() if not c.get("chapter_id")]
    if not pending:
        return
    ensure_identities(meta, chapters)
    for record in pending:
        index = record.get("index")
        title = record.get("title")
        if (type(index) is not int or not 0 <= index < len(chapters)
                or chapters[index]["title"] != title or sum(c["title"] == title for c in chapters) != 1):
            raise IdentityConflict("旧分卷记录无法唯一对应章节，请先核对目录")
        record["chapter_id"] = meta["snapshot_chapters"][str(index)]


def sync_stage_commits(meta, chapters):
    positions = {cid: int(i) for i, cid in meta["snapshot_chapters"].items()}
    for record in meta.get("stage_commits", {}).values():
        cid = record.get("chapter_id")
        if not cid:
            continue
        index = positions.get(cid)
        record["deleted"] = index is None
        if index is not None:
            record.update(index=index, title=chapters[index]["title"])
