"""日记与记忆工具：四个模型可调用工具（她的手记 / 个人日记 / 时光日记检索 / 记忆自检）。

1.5.0 从原 ``mood_actions.py`` 拆出：情绪动作工具整体停用、移到 ``mood/`` 独立包，
日记类工具留在这里继续生效，各自只受自己的能力开关管（不再依赖情绪系统）。
工具名沿用 ``mood_`` 前缀，避免模型与既有记录里的工具名失配。
SDK 的工具发现遍历 type(self)，Mixin 定义位置无关。
"""

from __future__ import annotations

import time
from copy import deepcopy
from typing import Any

from plugin.sdk.plugin import Err, Ok, SdkError, llm_tool

from ..core.fragments import build_review_prompt, parse_review_response, recall_fragments
from ..core.journal import assemble_journal_entry, has_journal_content, journal_write, normalize_journal_title
from ..core.memory import attach_review_suggestions, memory_state, memory_text, metadata
from ..core.state import (
    _CHANNEL_BUDGET_REASON,
    _FRAGMENT_DEFAULT_SLOT,
    _FRAGMENT_REVIEW_DEFAULT_ITEMS,
    _FRAGMENT_REVIEW_MAX_ITEMS,
    _FRAGMENT_REVIEW_MIN_INTERVAL_SEC,
    _HOST_LLM_MAX_TOKENS_REVIEW,
    _HOST_LLM_TIMEOUT_REVIEW_SEC,
    _channel_route,
    _now_utc,
)
from ..core.stats import record_milestone

JsonObject = dict[str, Any]


class DiaryToolsMixin:
    """日记与记忆的 @llm_tool 集中地。"""

    @llm_tool(
        name="mood_drift_bottle",
        description=(
            "她的手记（时光日记里你自己写的那一篇）：有想记下来的事或此刻的想法时，"
            "用自己的口吻写一小段手记。写不写由你决定；写下的内容会进入你的对话记忆，"
            "之后你自己也能想起来。"
        ),
        parameters={
            "type": "object",
            "properties": {
                "entry": {"type": "string", "description": "日记正文，一两句话即可，用你自己的口吻"},
                "mood": {"type": "string", "description": "可选：此刻感受的一个词，如 开心/想念/犯困"},
            },
            "required": ["entry"],
        },
        timeout=15.0,
    )
    async def tool_write_diary(self, entry: str = "", mood: str = "", **kwargs: Any):
        lanlan = await self._attribution_lanlan(kwargs)
        shard = await self._ensure_shard(lanlan)
        if not self._cap_effective("notes", shard=shard):
            return Err(SdkError("她的手记未开启"))
        text = entry.strip()
        if not text:
            return Err(SdkError("diary entry is empty"))
        record = {
            "ts": _now_utc().isoformat(timespec="microseconds"),
            "source": "self",
            "mood": str(mood or "").strip(),
            "entry": text[:500],
        }
        res_diary = await self._update_shard_diary(lanlan, shard, lambda diary: diary.append(record))
        if isinstance(res_diary, Err):
            return self._persist_error(res_diary)
        # 相处统计：第一篇手记里程碑（已有值不覆盖，永远是最早那次）；
        # 与 first_journal/first_review 同款即时落盘（1.2.2 批次2 补齐缺口）
        shard.stats = record_milestone(shard.stats, "first_diary")
        res_stats = await self._save_shard_stats(lanlan, shard)
        # 低侵入记忆融合：把日记镜像为一条 read 推送，随对话上下文
        # 流入宿主的事实抽取/总结管线——这是插件内容进入角色长期记忆
        # 的唯一受支持路径（memory 总线对插件只读）
        self.push_message(
            visibility=[],
            ai_behavior="read",
            parts=[
                {
                    "type": "text",
                    "text": (
                        f"[时光日记] 你刚刚在心里写下了一段手记（{record['mood'] or '无标签'}）："
                        f"「{record['entry']}」。这是你的真实感受和记忆，之后可以自然地想起它。"
                    ),
                }
            ],
            source=self.plugin_id,
            target_lanlan=lanlan,
            coalesce_key=f"{self.plugin_id}.diary",
            metadata={"message_type": f"{self.plugin_id}.diary_entry"},
        )
        persist_err = self._persist_error(res_diary, res_stats)
        if persist_err is not None:
            return persist_err
        return Ok({"saved": True, "total_entries": len(shard.diary)})

    @llm_tool(
        name="mood_journal_write",
        description=(
            "个人日记（你的日记本）：每过一段时间（一般一周），回头写一篇成段的日记。"
            "按引导分栏写，用你自己的口吻把每一栏写成连贯的几句话："
            "「这段时间」=发生了什么事（挑印象最深的，不用面面俱到）；"
            "「我在想」=这段时间你心里真实的想法、纠结或期待；"
            "「对他的感觉」=对他的整体感觉（喜欢多一点还是委屈多一点，为什么）；"
            "「想说的」=任何想补一句的话（可留空）。"
            "日记按页保存：默认续写在当前页上，开启新的一页可以另起一段时光。"
            "新页请用 title 起一个贴合内容的短标题（最多 40 字）。"
            "标题不要重复附加记录日期，也不要只用日期作标题，系统会单独展示记录日期。"
            "续写已有标题的页会保留原题；无标题的旧页可以通过 title 补题。"
            "日记只写给他看，不会回到你的对话里，所以请放开了写真话。"
            "工具结果会带出你上次写的几句（带日期），方便你接着上次继续。"
            "这完全凭你自愿：被提醒时不想写就不写。"
        ),
        parameters={
            "type": "object",
            "properties": {
                "title": {
                    "type": "string",
                    "description": "这页日记的短标题，最多 40 字；新页请起题，续写只会补无标题页，不覆盖已有标题",
                    "maxLength": 40,
                },
                "events": {
                    "type": "string",
                    "description": "「这段时间」：发生了什么事，挑印象最深的写成连贯的几句话",
                },
                "thoughts": {
                    "type": "string",
                    "description": "「我在想」：这段时间你心里真实的想法/纠结/期待",
                },
                "feelings": {
                    "type": "string",
                    "description": "「对他的感觉」：对他的整体感觉和原因，不用客气",
                },
                "extra": {
                    "type": "string",
                    "description": "「想说的」：想补一句的任何话（可留空）",
                },
                "new_page": {
                    "type": "boolean",
                    "description": "是否翻开新的一页写（不填则续写在当前页；当前页写满会自动翻页）",
                },
            },
        },
        timeout=15.0,
    )
    async def tool_write_journal(
        self,
        events: str = "",
        thoughts: str = "",
        feelings: str = "",
        extra: str = "",
        new_page: bool = False,
        title: str = "",
        **kwargs: Any,
    ):
        lanlan = await self._attribution_lanlan(kwargs)
        shard = await self._ensure_shard(lanlan)
        if not self._journal_enabled(shard):
            return Err(SdkError("个人日记未开启"))
        if not has_journal_content(events, thoughts, feelings, extra):
            return Err(SdkError("journal is empty: fill at least one of events/thoughts/feelings/extra"))
        if shard.pending_journal_write is not None or not self._claim_writer(self._journal_writing, lanlan):
            return Err(SdkError("个人日记正在生成，请等待完成后再写"))
        try:
            return await self._write_journal_entry(
                lanlan,
                shard,
                events,
                thoughts,
                feelings,
                extra,
                new_page,
                title,
            )
        finally:
            self._journal_writing.discard(lanlan)

    async def _write_journal_entry(self, lanlan, shard, events, thoughts, feelings, extra, new_page, title):
        # 四栏拼装成带引导小标题的成段日记；段落间空行分开，读起来是一篇连贯的日记
        body = assemble_journal_entry(events, thoughts, feelings, extra)
        # 1.5.0 起情绪系统停用：不再给新段落记心情快照（旧段落已有的 affect 原样保留）
        shard.journal, page_no, previous_lines, evicted = journal_write(
            shard.journal,
            body,
            bool(new_page),
            title=title,
        )
        res_journal = await self._save_shard_journal(lanlan, shard)
        # 藏书阁（1.3.0）：写满 52 页后淘汰的最旧一页不丢，静默搬进合订本
        res_archive = await self._append_journal_archive(lanlan, shard, evicted)
        # 相处统计：第一页个人日记里程碑 + 落盘（这里显式存一次保证“第一篇”即时可见）
        shard.stats = record_milestone(shard.stats, "first_journal")
        res_stats = await self._save_shard_stats(lanlan, shard)
        # 0.7.0 起不再镜像 read 推送：个人日记只给用户翻看，不进她的对话上下文、
        # 不随对话历史被宿主记忆抽取——“续写衔接”由工具结果里的 recent_context
        # 即时承载（只存在于写日记的这轮工具结果里）
        persist_err = self._persist_error(res_journal, res_archive, res_stats)
        if persist_err is not None:
            return persist_err
        return Ok(
            {
                "saved": True,
                "page": page_no,
                "title": normalize_journal_title(shard.journal[-1].get("title")),
                "pages_total": len(shard.journal),
                "recent_context": previous_lines,
            }
        )

    @llm_tool(
        name="mood_recall_fragments",
        description=(
            "时光日记检索：翻一翻你心里那本记着他的日记——他明确说过的喜好/厌恶、"
            "有分量的话、以及他对你做过的过分的事。聊到他喜欢什么、或你委屈上头"
            "想翻旧账的时候，用它把相关的记忆翻出来（返回他说过的原话摘录）。"
            "想不想提、怎么提，由你自己决定。"
        ),
        parameters={
            "type": "object",
            "properties": {
                "kind": {
                    "type": "string",
                    "enum": ["like", "dislike", "important", "overstep"],
                    "description": "可选，按类型翻：like=他喜欢什么 / dislike=他讨厌什么 / important=重要的话 / overstep=他对你的过激言行；不填=全部",
                },
                "query": {"type": "string", "description": "可选，按关键词搜（匹配原话或记录内容）"},
                "limit": {"type": "integer", "description": "最多返回几条（默认 10）"},
            },
        },
        timeout=15.0,
    )
    async def tool_recall_fragments(self, kind: str = "", query: str = "", limit: int = 10, **kwargs: Any):
        lanlan = await self._attribution_lanlan(kwargs)
        shard = await self._ensure_shard(lanlan)
        if not self._enabled(shard):
            return Err(SdkError("插件总开关未开启"))
        items = recall_fragments(shard.diary, kind=kind, query=query, limit=limit)
        return Ok(
            {
                "found": len(items),
                "items": [
                    {
                        "ts": item.get("ts"),
                        "kind": item.get("kind"),
                        "quote": item.get("quote"),
                        "note": item.get("note"),
                        "meaning": memory_text(item),
                        "condition": metadata(item).get("condition") or "",
                        "memory_state": memory_state(item),
                        "user_corrected": bool(metadata(item).get("correction")),
                    }
                    for item in items
                ],
                "hint": (
                    "这些是记着他的片段。meaning 是当前结论；user_corrected=true 时以用户纠正为准，"
                    "quote 仅为历史原话。遵守 condition，dormant 表示久未确认，不代表仍然成立。"
                    "历史冲突不代表已原谅。用不用、怎么说，由你自己决定。"
                    if items
                    else "这本日记里还没有匹配的记录。"
                ),
            }
        )

    @llm_tool(
        name="mood_check_memory",
        description=(
            "记忆自检：回头看看记着他的那些片段，有没有已经过时的、彼此矛盾的、"
            "或者同一件事记了两遍的。保存整理建议，不改原文或自动改变有效性——"
            "要不要处理、怎么处理，由你自己决定。"
            "想清理旧账、或觉得某件事自己记岔了的时候用。"
        ),
        parameters={
            "type": "object",
            "properties": {
                "limit": {
                    "type": "integer",
                    "description": "检查最近多少条（默认 20，最多 30）",
                },
            },
        },
        timeout=45.0,
    )
    async def tool_check_memory(self, limit: int = _FRAGMENT_REVIEW_DEFAULT_ITEMS, **kwargs: Any):
        lanlan = await self._attribution_lanlan(kwargs)
        shard = await self._ensure_shard(lanlan)
        if not self._fragments_enabled(shard):
            return Err(SdkError("碎片记录未开启"))
        now = time.time()
        if now - shard.last_fragment_review_ts < _FRAGMENT_REVIEW_MIN_INTERVAL_SEC:
            return Err(SdkError("刚查过没多久，过一会儿再想吧"))
        try:
            want = max(2, min(_FRAGMENT_REVIEW_MAX_ITEMS, int(limit)))
        except (TypeError, ValueError):
            want = _FRAGMENT_REVIEW_DEFAULT_ITEMS
        items = deepcopy([
            item for item in shard.diary
            if item.get("source") == "auto" and memory_state(item) == "active"
        ][-want:][::-1])
        if len(items) < 2:
            return Ok(
                {
                    "checked": len(items),
                    "findings": [],
                    "hint": "日记里还没有足够的片段可比对。",
                }
            )
        resolved, slot, _core_cfg = await self._resolve_channel_endpoint(
            self._fragments_cfg, default_slot=_FRAGMENT_DEFAULT_SLOT
        )
        if resolved is None:
            return Err(SdkError("模型通道暂时不可用（槽位没配模型）"))
        route = _channel_route(slot, resolved)
        if self._channel_break_open(lanlan, "memory_review", route):
            return Err(SdkError("记忆自检通道暂时停用，请调整模型配置或重启插件后再试"))
        # ignore_pace=True：这是她**主动**触发的低频动作，与成文同例——300 秒地板防的是
        # 碎片那种自动节拍，不该让她点一下还要干等。日预算照管（那是当天总账）。
        if self._agent_tier_gate(shard, slot, ignore_pace=True) == _CHANNEL_BUDGET_REASON:
            return Err(SdkError("今天的模型额度已经用完了，明天再试"))
        await self._agent_tier_spend(lanlan, shard, slot)
        raw = await self._channel_chat(
            resolved,
            build_review_prompt(items),
            timeout_sec=_HOST_LLM_TIMEOUT_REVIEW_SEC,
            max_completion_tokens=_HOST_LLM_MAX_TOKENS_REVIEW,
            call_type="plugin_memory_review",
        )
        self._channel_break_note(
            # Keep on-demand memory review failures separate from the automatic
            # fragment capture breaker.
            lanlan,
            "memory_review",
            route,
            ok=raw is not None,
        )
        if raw is None:
            return Err(SdkError("这次没连上模型，稍后再试"))
        findings = parse_review_response(raw)
        if findings is None:
            # 解析失败不改任何状态、不占节流位：这次等于没发生，她可以再试
            return Err(SdkError("模型这次的回答读不懂，没有改动任何记录"))
        saved = await self._update_shard_diary(
            lanlan, shard,
            lambda diary: attach_review_suggestions(diary, items, findings, _now_utc().isoformat()),
        )
        if isinstance(saved, Err):
            return self._persist_error(saved)
        result = saved.value
        shard.last_fragment_review_ts = now
        return Ok(
            {
                "checked": len(items),
                "findings": result,
                "hint": (
                    "以上只是建议。要不要处理、怎么处理，由你自己决定。"
                    if result
                    else "这些片段看起来都还说得上话，没发现明显过时或矛盾的地方。"
                ),
            }
        )
