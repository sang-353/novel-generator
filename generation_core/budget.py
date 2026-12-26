"""统一计算输入预算。供应商实际用量单独报告，不记录消息文本。"""
from collections.abc import Callable, Iterable, Mapping

from .contracts import ContextPart, Messages, PromptBundle, Source, StoryScope


def measure_usage(bundle: PromptBundle, usage: Mapping | None = None) -> dict:
    result = {"measurement": bundle.measurement, "input": sum(bundle.tokens),
              "by_category": {}, "actual_input": None, "actual_output": None}
    for part, count in zip(bundle.parts, bundle.tokens):
        counts = result["by_category"]
        counts[part.category] = counts.get(part.category, 0) + count
    for source, target in (("prompt_tokens", "actual_input"), ("completion_tokens", "actual_output")):
        count = (usage or {}).get(source)
        if type(count) is int and count >= 0:
            result[target] = count
    return result


def build_messages(scope: StoryScope, parts: Iterable[ContextPart], *, window: int,
                   output: int, margin: int, count_tokens: Callable[[str], int],
                   retry: str = "", sofar: str = "",
                   count_messages: Callable[[Messages], int] | None = None) -> PromptBundle:
    """仅完整消息计数器可声明精确计量。必需项超限时由宿主处理，禁止静默截断。"""
    if any(type(n) is not int or n < 0 for n in (window, output, margin)) or not output:
        raise ValueError("invalid_window")
    limit = window - output - margin
    if limit <= 0:
        raise ValueError("invalid_window")
    candidates = list(parts)
    extra = []
    if retry:
        extra.append(("user", ContextPart("retry", "author", 0, True, retry)))
    if sofar:
        extra.extend([("assistant", ContextPart("sofar", "author", 0, True, sofar)),
                      ("user", ContextPart("resume", "system", 0, True, "接着上文继续写本章，避免重复。"))])

    estimates = {}

    def cost(messages):
        if not messages:
            return 0
        if count_messages is not None:
            total = count_messages(messages)
        else:
            total = 3
            for role, content in messages:
                if (role, content) not in estimates:
                    n = count_tokens(content)
                    if type(n) is not int or n < 0:
                        raise ValueError("invalid_count")
                    estimates[role, content] = n + 4 + len(role)
                total += estimates[role, content]
        if type(total) is not int or total <= 0:
            raise ValueError("invalid_count")
        return total

    entries = []
    for part in candidates:
        if isinstance(part.source, Source) and part.source.scope != scope:
            raise ValueError("scope_mismatch")
        role = "system" if part.source == "system" else "user"
        entries.append((role, part))
    entries.sort(key=lambda row: row[0] != "system")
    entries.extend(extra)
    if not entries:
        raise ValueError("empty_prompt")
    messages = tuple((role, p.content) for role, p in entries)
    order = sorted(range(len(entries)), key=lambda i: (entries[i][1].required,
                                                       entries[i][1].priority), reverse=True)
    chosen, seen, dropped = set(), set(), []
    used = 3
    for i in order:
        role, part = entries[i]
        key = role, part.content.strip()
        if key in seen and i < len(candidates):
            dropped.append((part.category, "duplicate"))
            continue
        if count_messages is None:
            trial_cost = used + cost((messages[i],)) - 3
        else:
            trial_cost = cost(tuple(messages[j] for j in sorted(chosen | {i})))
        if trial_cost > limit:
            if part.required:
                raise ValueError("required_over_budget")
            dropped.append((part.category, "budget"))
            continue
        used = trial_cost
        chosen.add(i)
        seen.add(key)
    if not chosen:
        raise ValueError("empty_prompt")
    kept = tuple(entries[i][1] for i in sorted(chosen))
    final = tuple(messages[i] for i in sorted(chosen))
    if count_messages is None:
        tokens = tuple(estimates[m] + (3 if i == 0 else 0) for i, m in enumerate(final))
    else:
        totals = [cost(final[:i]) for i in range(len(final) + 1)]
        tokens = tuple(b - a for a, b in zip(totals, totals[1:]))
    return PromptBundle(scope, kept, final, limit, tokens,
                        "exact" if count_messages is not None else "estimated", tuple(dropped))
