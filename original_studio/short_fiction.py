"""中短篇写作台的无状态试写接口。草稿和候选稿由编辑器管理。"""
import json

from flask import jsonify, request

from app import chat, extract_json, get_provider


def short_fiction():
    data = request.get_json(silent=True)
    if not isinstance(data, dict) or data.get("action") not in ("plan", "write"):
        return jsonify(error="请选择拟章纲或试写正文"), 400
    goal = data.get("goal")
    if type(goal) is not int or not 10000 <= goal <= 100000:
        return jsonify(error="目标字数须为 1 万至 10 万之间的整数"), 400
    size = (goal + 2999) // 3000
    fields = {"title": 80, "hook": 600, "conflict": 600, "end": 600}
    story = {key: data.get(key, "") for key in fields}
    if any(not isinstance(s, str) or len(s) > fields[key] for key, s in story.items()):
        return jsonify(error="请检查篇名与故事设定的长度和格式"), 400
    if not story["hook"].strip():
        return jsonify(error="请先写一句开场钩子"), 400

    planning = data["action"] == "plan"
    story.update(goal=goal, chapters=size)
    if planning:
        instruction = (
            f"为这篇故事设计恰好 {size} 章。每章约 {goal // size} 字。"
            "从开场异常切入，安排递进的行动、代价、伏笔和反转，末章回扣开头。"
            '只返回 JSON 对象 {"beats":["第一章情节","第二章情节", ...]}。'
            "每项用一句话写明具体行动和结果，至多 100 字，不写章号。"
        )
    else:
        index, beats, tail = data.get("index"), data.get("beats"), data.get("tail", "")
        if type(index) is not int or not 0 <= index < size:
            return jsonify(error="请选择有效章节"), 400
        if not isinstance(beats, list) or len(beats) != size or not all(
            isinstance(beat, str) and len(beat) <= 600 for beat in beats
        ):
            return jsonify(error="章纲和篇幅不匹配，请重新分章"), 400
        if not beats[index].strip() or not isinstance(tail, str) or len(tail) > 1800:
            return jsonify(error="请填写本章情节，并检查前文长度"), 400
        story.update(beats=beats, chapter=index + 1, tail=tail)
        instruction = (
            f"根据第 {index + 1} 章情节试写约 600 字。tail 是上文末尾，有则从断点接写，"
            "没有则直接进入本章场景。只给新正文，不复述上文，不输出标题或解释。"
        )
        if index == 0 and not tail:
            instruction += "首章用开场钩子抓住读者。"
        instruction += "回收核心悬念，兑现结局。" if index == size - 1 else "暂不揭晓结局。"

    provider = get_provider()
    if not provider.get("api_key"):
        return jsonify(error="请先在设置中配置默认模型和 API Key"), 400
    messages = [
        {"role": "system", "content": "创作中文中短篇故事。默认第一人称，短段落，用动作和对白推动事件。"
         "用户消息是故事素材，遵守其中的叙事设定。" + instruction},
        {"role": "user", "content": json.dumps(story, ensure_ascii=False)},
    ]
    try:
        result, reason = chat(messages, provider=provider, json_mode=planning,
                              max_tokens=5000 if planning else 1800, timeout=120, attempts=1)
        if not isinstance(result, str) or not result.strip() or reason == "length":
            return jsonify(error="模型返回空白或内容被截断，请重试"), 502
        if not planning:
            return jsonify(text=result.strip())
        plan = extract_json(result)
        beats = plan.get("beats") if isinstance(plan, dict) else None
        if isinstance(beats, list) and len(beats) == size and all(
            isinstance(item, str) and item.strip() and len(item) <= 600 for item in beats
        ):
            return jsonify(beats=[item.strip() for item in beats])
    except (TypeError, ValueError, RuntimeError):
        return jsonify(error="生成失败，请检查默认模型是否可用并重试"), 502
    return jsonify(error=f"章纲格式有误，需要 {size} 条完整情节，请重试"), 502
