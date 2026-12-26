"""四组共用的合成数据。序号从 1 起，章内位置从 0 起。"""
from dataclasses import replace
from unittest.mock import Mock

from generation_core.contracts import (
    ContextPart, Fact, MemoryDelta, MemoryStore, MemoryView, PlanAdvice,
    PromptBundle, Services, Source, StoryScope, VisibleStory,
)

BOOKS = (("book-a", "旧信"), ("book-b", "旧信"))
ORIGINAL = ("甲收到信。", "乙还不知情。", "FUTURE_ONLY")
CHAPTERS = (("c1", "v1"), ("c2", "v1"), ("c3", "v1"))
MAIN = StoryScope(BOOKS[0][0], "main", "continuation", CHAPTERS)
OTHER = replace(MAIN, book_id=BOOKS[1][0])
BRANCH = replace(MAIN, branch_id="fork", mode="fanfic", start_para=2)
EDITED = replace(MAIN, chapters=(CHAPTERS[0], ("c2", "v2"), CHAPTERS[2]))
REWRITE = replace(MAIN, mode="rewrite", rewrite_at=2)
LEGACY = VisibleStory(MemoryView(MAIN, (), CHAPTERS))

BODY = "甲收到了旧信，乙并不知情。"
LETTER = Fact("甲收到了旧信", ("甲",), "clue", "letter")
FIRST = Source(MAIN, CHAPTERS[:1])
FAILED = MemoryDelta(FIRST, 0, len(BODY), len(BODY), "failed")
PARTIAL = replace(FAILED, status="partial", facts=(LETTER,))
RETRY = replace(PARTIAL, status="complete")
VIEW = MemoryView(MAIN, (RETRY,), CHAPTERS[1:])
STORY = VisibleStory(VIEW, FIRST, ("保留第一人称",))
BEATS = (
    PlanAdvice(MAIN, "甲收到信", "completed"),
    PlanAdvice(MAIN, "保留会面场景", "locked"),
    PlanAdvice(MAIN, "乙因误会离开", "automatic"),
)
PART = ContextPart("clue", FIRST, 10, True, LETTER.text)
PROMPT = PromptBundle(MAIN, (PART,), (("user", PART.content),), 64,
                      (len(PART.content),), "estimated", (("style", "budget"),))


def mock_services():
    """每次创建独立替身。字符计数仅供合成样例使用。"""
    store = Mock(spec_set=MemoryStore)
    store.load_memory.return_value = None
    store.save_memory.return_value = store.mark_stale.return_value = None
    return Services(Mock(return_value="合成正文"), len, Mock(return_value=None), store)
