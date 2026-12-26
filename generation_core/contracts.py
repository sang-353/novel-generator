"""生成核心 v1。仅交换已验证的不可变值。非法输入抛 ValueError，未知版本拒读。"""
from dataclasses import dataclass, field
from typing import Callable, Literal, Protocol

CONTRACT_VERSION = 1
type ChapterRef = tuple[str, str]  # snapshot_chapters 中的 ID、正文 revision
type Messages = tuple[tuple[str, str], ...]
type Texts = tuple[str, ...]


def _require(valid: bool, code: str):
    if not valid:
        raise ValueError(code)


def _items(items, kind=str):
    return type(items) is tuple and all(type(x) is kind and (kind != str or x.strip()) for x in items)


@dataclass(frozen=True)
class StoryScope:
    book_id: str
    branch_id: str
    mode: Literal["original", "continuation", "fanfic", "rewrite"]
    chapters: tuple[ChapterRef, ...]  # 当前顺序，含重写目标及其后文
    start_para: int = 0  # 原作可见至第 N 段，0 为文末
    rewrite_at: int | None = None  # 目录序号从 1 开始，目标章排除
    version: int = CONTRACT_VERSION

    def __post_init__(self):
        _require(type(self.version) is int and self.version == CONTRACT_VERSION, "unsupported_version")
        _require(_items((self.book_id, self.branch_id)), "missing_identity")
        _require(self.mode in ("original", "continuation", "fanfic", "rewrite"), "invalid_mode")
        _require(type(self.chapters) is tuple and all(_items(c) and len(c) == 2 for c in self.chapters)
                 and len({c[0] for c in self.chapters}) == len(self.chapters), "invalid_directory")
        _require(type(self.start_para) is int and self.start_para >= 0, "invalid_start")
        k = self.rewrite_at
        _require((type(k) is int and 1 <= k <= len(self.chapters)) if self.mode == "rewrite"
                 else k is None, "invalid_rewrite")

    @property
    def visible_refs(self) -> tuple[ChapterRef, ...]:
        return self.chapters if self.rewrite_at is None else self.chapters[:self.rewrite_at - 1]


@dataclass(frozen=True)
class Source:
    """仅标识已裁界材料。原作段落裁剪、原文真实性由 B 组核对。"""
    scope: StoryScope
    refs: tuple[ChapterRef, ...]

    def __post_init__(self):
        _require(isinstance(self.scope, StoryScope) and type(self.refs) is tuple and self.refs
                 and all(_items(r) and r in self.scope.visible_refs for r in self.refs), "invalid_source")


@dataclass(frozen=True)
class Fact:
    text: str = field(repr=False)
    known_by: Texts = ()  # 空表示未确认，不能推断所有人知情
    kind: Literal["event", "character", "relationship", "clue"] = "event"
    clue_id: str = ""

    def __post_init__(self):
        _require(_items((self.text,)) and _items(self.known_by), "invalid_fact")
        _require(self.kind in ("event", "character", "relationship", "clue")
                 and (_items((self.clue_id,)) if self.kind == "clue" else self.clue_id == ""), "invalid_kind")


@dataclass(frozen=True)
class MemoryDelta:
    source: Source
    start: int  # 可见章内字符区间 [start, end)
    end: int
    chapter_length: int  # 裁界后全章长度，分块结果汇总前只能标记 partial
    status: Literal["complete", "partial", "failed"]
    facts: tuple[Fact, ...] = ()

    def __post_init__(self):
        _require(isinstance(self.source, Source) and len(self.source.refs) == 1, "one_chapter_required")
        _require(type(self.start) is type(self.end) is type(self.chapter_length) is int
                 and 0 <= self.start < self.end <= self.chapter_length, "invalid_span")
        _require(self.status != "complete" or (self.start == 0 and self.end == self.chapter_length),
                 "incomplete_coverage")
        _require(self.status in ("complete", "partial", "failed") and _items(self.facts, Fact)
                 and (self.status != "failed" or not self.facts), "invalid_delta")


@dataclass(frozen=True)
class MemoryView:
    """当前范围内的证据。缺口按章标识，部分或失败区间不能算完整覆盖。"""
    scope: StoryScope
    evidence: tuple[MemoryDelta, ...]
    gaps: tuple[ChapterRef, ...]

    def __post_init__(self):
        _require(isinstance(self.scope, StoryScope) and _items(self.evidence, MemoryDelta), "invalid_view")
        _require(all(d.source.scope == self.scope for d in self.evidence), "scope_mismatch")
        visible = set(self.scope.visible_refs)
        _require(type(self.gaps) is tuple and all(_items(g) and g in visible for g in self.gaps), "invalid_gap")
        complete = {d.source.refs[0] for d in self.evidence if d.status == "complete"}
        missing = {d.source.refs[0] for d in self.evidence if d.status != "complete"}
        _require(((visible - complete) | missing) <= set(self.gaps), "unreported_gap")


@dataclass(frozen=True)
class VisibleStory:
    """正文引用由 memory.scope.visible_refs 给出，不携带原作全文。"""
    memory: MemoryView
    profile: Source | None = None
    instructions: Texts = field(default=(), repr=False)

    @property
    def refs(self) -> tuple[ChapterRef, ...]:
        return self.memory.scope.visible_refs

    def __post_init__(self):
        _require(isinstance(self.memory, MemoryView) and _items(self.instructions), "invalid_story")
        _require(self.profile is None or isinstance(self.profile, Source)
                 and self.profile.scope == self.memory.scope, "scope_mismatch")


@dataclass(frozen=True)
class PlanAdvice:
    scope: StoryScope
    text: str = field(repr=False)
    origin: Literal["locked", "completed", "automatic"]
    conflict: bool = False

    def __post_init__(self):
        _require(isinstance(self.scope, StoryScope) and _items((self.text,)) and type(self.conflict) is bool
                 and self.origin in ("locked", "completed", "automatic"), "invalid_advice")


@dataclass(frozen=True)
class ContextPart:
    category: str
    source: Source | Literal["author", "system"]
    priority: int  # 越高越优先
    required: bool
    content: str = field(repr=False)

    def __post_init__(self):
        _require(_items((self.category, self.content)) and type(self.required) is bool
                 and type(self.priority) is int, "invalid_part")
        _require(isinstance(self.source, Source) or self.source in ("author", "system"), "invalid_source")


@dataclass(frozen=True)
class PromptBundle:
    scope: StoryScope
    parts: tuple[ContextPart, ...]
    messages: Messages = field(repr=False)
    input_limit: int  # 已扣除输出预留及安全余量
    tokens: tuple[int, ...]  # 与 parts 一一对应，包含消息包装开销
    measurement: Literal["estimated", "exact"]
    dropped: tuple[tuple[str, str], ...] = ()  # 类别、原因码

    def __post_init__(self):
        _require(isinstance(self.scope, StoryScope) and self.parts and _items(self.parts, ContextPart)
                 and all(not isinstance(p.source, Source) or p.source.scope == self.scope
                         for p in self.parts), "scope_mismatch")
        _require(type(self.messages) is tuple and self.messages and all(
            _items(m) and len(m) == 2 and m[0] in ("system", "user", "assistant")
            for m in self.messages), "invalid_messages")
        _require(type(self.tokens) is tuple and len(self.tokens) == len(self.parts)
                 and all(type(n) is int and n >= 0 for n in self.tokens)
                 and type(self.input_limit) is int and 0 < sum(self.tokens) <= self.input_limit, "invalid_budget")
        _require(self.measurement in ("estimated", "exact") and type(self.dropped) is tuple
                 and all(_items(d) and len(d) == 2 for d in self.dropped), "invalid_metrics")


class MemoryStore(Protocol):
    """加载时按当前版本重验来源。旧书无档案时返回 None，失败不得冒充空档案。"""
    def load_memory(self, scope: StoryScope) -> MemoryView | None: ...
    def save_memory(self, view: MemoryView) -> None: ...
    def mark_stale(self, scope: StoryScope, first_changed_id: str) -> None: ...


@dataclass(frozen=True)
class Services:
    """仅由宿主注入。估算值不充当供应商实测用量。"""
    model: Callable[[Messages], str]
    count_tokens: Callable[[str], int]
    check_cancelled: Callable[[], None]  # 取消时抛出宿主异常
    store: MemoryStore

    def __post_init__(self):
        _require(all(callable(fn) for fn in (self.model, self.count_tokens, self.check_cancelled))
                 and all(callable(getattr(self.store, name, None))
                         for name in ("load_memory", "save_memory", "mark_stale")), "invalid_services")
