"""长期记忆仅存派生事实与来源，调用方负责作品锁及正文版本复核。"""
import json
import os
from dataclasses import asdict, replace
from pathlib import Path
from tempfile import NamedTemporaryFile

from .contracts import Fact, MemoryDelta, MemoryView, Source, StoryScope
from .memory import get_memory_view


class MemoryUnavailable(ValueError):
    """拒读拒写不可验证的记忆，保留原文件。"""


class FileMemoryStore:
    def __init__(self, manuscript: Path):
        self.path = manuscript.with_suffix(".memory.json")

    def _read(self, scope):
        try:
            if self.path.is_symlink():
                raise MemoryUnavailable("拒绝记忆文件链接")
            raw = self.path.read_text(encoding="utf-8")
        except FileNotFoundError:
            return None
        try:
            data = json.loads(raw)
            header = data["scope"]
            header["chapters"] = tuple(tuple(r) for r in header["chapters"])
            saved = StoryScope(**header)
            if (saved.book_id, saved.branch_id) != (scope.book_id, scope.branch_id):
                raise ValueError("identity")
            gaps = tuple(tuple(r) for r in data["gaps"])
            deltas, ends, lengths = [], {}, {}
            for row in data["records"]:
                ref = tuple(row["ref"])
                facts = tuple(Fact(**{**f, "known_by": tuple(f["known_by"])}) for f in row["facts"])
                d = MemoryDelta(Source(saved, (ref,)), row["start"], row["end"],
                                row["chapter_length"], row["status"], facts)
                if d.start < ends.get(ref, 0) or lengths.setdefault(ref, d.chapter_length) != d.chapter_length:
                    raise ValueError("invalid coverage")
                ends[ref] = d.end
                deltas.append(d)
            return MemoryView(saved, tuple(deltas), gaps)
        except (ValueError, KeyError, TypeError, RecursionError) as exc:
            raise MemoryUnavailable("记忆损坏、版本不兼容或作品身份不符，已保留原件") from exc

    def load_memory(self, scope: StoryScope) -> MemoryView | None:
        saved = self._read(scope)
        return get_memory_view(scope, saved) if saved is not None else None

    def save_memory(self, view: MemoryView) -> None:
        self._read(view.scope)
        records = [{"ref": d.source.refs[0], "start": d.start, "end": d.end,
                    "status": d.status, "chapter_length": d.chapter_length,
                    "facts": [asdict(f) for f in d.facts]} for d in view.evidence]
        data = {"scope": asdict(view.scope), "gaps": view.gaps, "records": records}
        tmp = NamedTemporaryFile("w", encoding="utf-8", dir=self.path.parent, delete=False)
        try:
            with tmp:
                json.dump(data, tmp, ensure_ascii=False, separators=(",", ":"))
                tmp.flush()
                os.fsync(tmp.fileno())
            os.replace(tmp.name, self.path)
        finally:
            Path(tmp.name).unlink(missing_ok=True)

    def mark_stale(self, scope: StoryScope, first_changed_id: str) -> None:
        view = self.load_memory(scope)
        if view is None:
            return
        refs = scope.visible_refs
        start = next((i for i, r in enumerate(refs) if r[0] == first_changed_id), 0)
        stale = set(refs[start:])
        self.save_memory(replace(view, gaps=tuple(r for r in refs if r in stale or r in view.gaps),
                                 evidence=tuple(d for d in view.evidence if d.source.refs[0] not in stale)))
