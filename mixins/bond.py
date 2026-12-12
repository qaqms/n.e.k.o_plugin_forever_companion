"""「状态」模块（内部 id ``bond``）：对话分析链路、计分落盘、告诉她、面板数据与入口。

纯计算全部在 core/bond.py；这里只做编排（经 Mixin 组合回 ForeverCompanionPlugin，
SDK 的 entry 发现遍历 type(self)，定义位置无关）。

链路（tick 驱动，只对当前角色）：

    新的对话轮次（独立水位，复用 recent_file 端点）
      → 本地过滤（不调模型、不占次数、不消耗间隔）
      → ① 快速筛选（agent 槽位，极短提示）：无关 → 略过
      → ② 深度分析（agent 槽位）→ 计分 → 换档/里程碑 → 告诉她 + 面板记录

"筛选 + 深度分析"算一次完整分析；每次请求都计入 [agent_tier] 的当日总额度。
分析间隔从真正发出筛选请求起算；深度分析紧跟筛选，不受 300 秒间隔地板约束。
日志只记相关/无关与分数，不记对话内容（隐私契约）。
"""

from __future__ import annotations

import time
from typing import Any

from plugin.sdk.plugin import (
    Err,
    Ok,
    SdkError,
    plugin_entry,
    tr,
    ui,
)

from ..core.bond import (
    BATCH_TURNS,
    DAILY_LIMIT_DEFAULT,
    DAILY_LIMIT_MAX,
    DAILY_LIMIT_MIN,
    DEEP_MAX_TOKENS,
    DEEP_TIMEOUT_SEC,
    EV_AWAKEN,
    EV_FIRST,
    EV_LOCK,
    INTERVAL_DEFAULT_MIN,
    INTERVAL_MAX_MIN,
    INTERVAL_MIN_MIN,
    MAX_TIER,
    PUSH_RESPOND,
    ROUTES,
    SCREEN_MAX_TOKENS,
    SCREEN_TIMEOUT_SEC,
    SIDE_LOVE,
    apply_analysis,
    apply_decay,
    build_deep_prompt,
    build_screen_prompt,
    describe_state,
    first_record,
    heart_hint,
    ladder_payload,
    ladder_tier,
    new_turns,
    norm_bond,
    parse_deep,
    parse_screen,
    pick_push,
    push_text,
    reset_bond,
    set_route,
    tier_label,
    tier_progress,
    turn_key,
    turn_passes,
)
from ..core.state import (
    _AGENT_TIER_SLOT,
    _CHANNEL_BUDGET_REASON,
    _channel_route,
    _LanlanShard,
    _now_utc,
    tier_budget_left,
)
from ..core.stats import record_milestone
from ..services.tone_slot import _channel_mode, _slot_dormancy_hint

JsonObject = dict[str, Any]

_CHANNEL = "bond"
# 网关模式下复用「对话片段与记忆整理」这条模型用途（plugin.toml [plugin.models.fragments]）
_GATEWAY_USAGE = "fragments"


class BondMixin:
    """「状态」模块：分析编排 + 面板入口。"""

    # ---- 配置读取 ----

    def _bond_enabled(self, shard: _LanlanShard | None = None, lanlan: str = "") -> bool:
        """能力中心判定：总开关 ∧ [bond].enabled ∧ 用户否决。"""
        return self._cap_effective("bond", lanlan=lanlan, shard=shard)

    def _bond_interval_minutes(self) -> int:
        try:
            raw = int((getattr(self, "_bond_cfg", None) or {}).get("interval_minutes", INTERVAL_DEFAULT_MIN))
        except (TypeError, ValueError):
            return INTERVAL_DEFAULT_MIN
        return max(INTERVAL_MIN_MIN, min(INTERVAL_MAX_MIN, raw))

    def _bond_daily_limit(self) -> int:
        try:
            raw = int((getattr(self, "_bond_cfg", None) or {}).get("daily_limit", DAILY_LIMIT_DEFAULT))
        except (TypeError, ValueError):
            return DAILY_LIMIT_DEFAULT
        return max(DAILY_LIMIT_MIN, min(DAILY_LIMIT_MAX, raw))

    def _bond_channel_cfg(self) -> JsonObject:
        """两段都走 agent 槽位；由谁去调（host/custom/gateway）沿用模型通道卡的碎片通道选项。"""
        return {"slot": _AGENT_TIER_SLOT, "mode": _channel_mode(self._fragments_cfg)}

    # ---- 状态读写 ----

    @staticmethod
    def _bond_state(shard: _LanlanShard) -> JsonObject:
        return norm_bond(shard.cycle.get("bond"))

    async def _bond_save(self, lanlan: str, shard: _LanlanShard, bond: JsonObject):
        shard.cycle["bond"] = bond
        return await self._save_shard_cycle(lanlan, shard)

    def _bond_set_status(self, lanlan: str, status: str) -> None:
        runtime = getattr(self, "_bond_runtime", None)
        if runtime is None:
            runtime = {}
            self._bond_runtime = runtime
        runtime[lanlan] = status

    def _bond_status(self, lanlan: str) -> str:
        return str((getattr(self, "_bond_runtime", None) or {}).get(lanlan) or "")

    async def _bond_turn_list(self, lanlan: str) -> list[tuple[str, str]] | None:
        """薄委托（测试可在实例上打桩）：最近对话窗口的全部轮次。"""
        return await self._recent_turns._recent_turn_list(lanlan)

    # ---- 告诉她 ----

    def _bond_push(self, lanlan: str, kind: str, bond: JsonObject) -> bool:
        """递一条内部提示；返回是否提交成功（submitted=False 才算失败，桩/旧返回按成功）。"""
        invite = kind in (EV_AWAKEN, EV_LOCK) and self._cap_effective("journal", lanlan=lanlan)
        text = push_text(kind, bond, journal_invite=invite)
        if not text:
            return True
        if kind in PUSH_RESPOND:
            # 升档/开窍/锁定：让她当场说一句符合新关系的话（visibility 仍为空：提示不上屏）
            push_kwargs: JsonObject = {"visibility": [], "ai_behavior": "respond", "priority": 3}
        else:
            push_kwargs = {"visibility": [], "ai_behavior": "read"}
        pushed = self.push_message(
            parts=[{"type": "text", "text": text}],
            source=self.plugin_id,
            target_lanlan=lanlan,
            coalesce_key=f"{self.plugin_id}.bond",
            metadata={"message_type": f"{self.plugin_id}.bond", "event": kind},
            **push_kwargs,
        )
        if isinstance(pushed, dict) and pushed.get("submitted") is False:
            self.logger.warning(
                "bond push NOT submitted for {} ({}): {}", lanlan, kind, str(pushed.get("reason") or "unknown"),
            )
            return False
        return True

    def _bond_flush_push(self, lanlan: str, bond: JsonObject) -> bool:
        """把挂起的那条变化告诉她（失败留着下一拍重试）。返回状态是否有改动。"""
        kind = str(bond.get("pending_push") or "")
        if not kind:
            return False
        if self._bond_push(lanlan, kind, bond):
            bond["pending_push"] = ""
            bond["notified_tier"] = int(bond.get("tier") or 0)
            return True
        return False

    async def _bond_record_rewards(self, lanlan: str, shard: _LanlanShard, events: list[JsonObject]) -> None:
        """「第一次」进时光日记（一档及以上的互动）+ 里程碑徽章进相处统计。"""
        stats_dirty = False
        for event in events:
            badge = event.get("new_badge")
            if badge:
                shard.stats = record_milestone(shard.stats, f"bond_{badge}")
                stats_dirty = True
            if event.get("kind") != EV_FIRST:
                continue
            record = first_record(str(event.get("item") or ""), _now_utc().isoformat(timespec="microseconds"))
            if record is None or ladder_tier(str(event.get("item") or "")) < 1:
                continue  # 正常档的日常互动只点亮阶梯，不往日记里塞
            await self._update_shard_diary(lanlan, shard, lambda diary, record=record: diary.append(record))
        if stats_dirty:
            await self._save_shard_stats(lanlan, shard)

    # ---- 主链路 ----

    async def _maybe_bond_analysis(self, lanlan: str, shard: _LanlanShard, *, force: bool = False) -> str:
        """状态分析主入口（tick 驱动）。返回这一拍的结论码（测试与调试入口用）。

        force=True（调试入口）跳过分析间隔与每日上限，额度/熔断/通道照常。
        """
        if not self._bond_enabled(shard):
            return "disabled"
        bond = self._bond_state(shard)
        dirty = False
        day = str(self._today_str())
        today = self._stats_today()
        if bond["analysis_day"] != day:
            bond["analysis_day"] = day
            bond["analyses"] = 0
            dirty = True
        if self._bond_flush_push(lanlan, bond):
            dirty = True
        try:
            turns = await self._bond_turn_list(lanlan)
        except Exception as exc:  # noqa: BLE001 - 轮询失败不拖垮 tick
            self.logger.debug("bond turn poll failed: {}", type(exc).__name__)
            turns = None
        if not turns:
            if dirty:
                await self._bond_save(lanlan, shard, bond)
            return "no_turns"
        last_key = turn_key(turns[-1])
        if not bond["mark"]:
            bond["mark"] = last_key  # 基线：不分析插件启用前的旧对话
            await self._bond_save(lanlan, shard, bond)
            return "baseline"
        now = time.time()
        fresh = new_turns(turns, bond["mark"])
        if not fresh:
            idle_days = int((now - bond["last_chat_ts"]) // 86400) if bond["last_chat_ts"] else 0
            bond, decayed = apply_decay(bond, today=today, idle_days=idle_days)
            if decayed or dirty:
                await self._bond_save(lanlan, shard, bond)
            return "decayed" if decayed else "idle"
        if not bond["last_chat_ts"] or now - bond["last_chat_ts"] > 60:
            bond["last_chat_ts"] = now
            dirty = True
        # 每天第一次聊天时轻轻提醒她一次现在的关系（一档及以上；不让她开口）
        if int(bond["tier"]) >= 1 and bond["reminded_day"] != today and not bond["pending_push"]:
            if self._bond_push(lanlan, "remind", bond):
                bond["reminded_day"] = today
                dirty = True

        retrying = False
        if bond["retry_mark"]:
            cut = next((i for i in range(len(fresh) - 1, -1, -1) if turn_key(fresh[i]) == bond["retry_mark"]), -1)
            if cut >= 0:
                fresh = fresh[: cut + 1]
                retrying = True
            else:
                bond["retry_mark"] = ""
        batch = fresh[-BATCH_TURNS:]
        batch_key = turn_key(batch[-1])
        before = turns[: len(turns) - len(fresh)]
        prev_user = before[-1][0] if before else ""
        flags: list[bool] = []
        for user_text, _her in fresh:
            flags.append(turn_passes(user_text, prev_user))
            prev_user = user_text
        flags = flags[-BATCH_TURNS:]

        async def drop(code: str, status: str | None = None) -> str:
            bond["mark"] = batch_key
            bond["retry_mark"] = ""
            if status is not None:
                self._bond_set_status(lanlan, status)
            await self._bond_save(lanlan, shard, bond)
            return code

        if not retrying and not any(flags):
            return await drop("filtered")
        if not force and not retrying:
            if now - bond["last_screen_ts"] < self._bond_interval_minutes() * 60:
                if dirty:
                    await self._bond_save(lanlan, shard, bond)
                return "interval"  # 素材留着，到点再一起看
            if bond["analyses"] >= self._bond_daily_limit():
                return await drop("limit", "limit")
        resolved, slot, core_cfg = await self._resolve_channel_endpoint(
            self._bond_channel_cfg(), default_slot=_AGENT_TIER_SLOT, usage=_GATEWAY_USAGE,
        )
        if resolved is None:
            now_mono = time.monotonic()
            if now_mono - getattr(self, "_last_bond_dormant_logged", -1000.0) > 300:
                self._last_bond_dormant_logged = now_mono
                self.logger.warning(
                    "bond analysis dormant: slot {} unresolved ({}), (throttled 5min)",
                    slot, _slot_dormancy_hint(core_cfg, slot),
                )
            return await drop("dormant", "dormant")
        route = _channel_route(slot, resolved)
        if self._channel_break_open(lanlan, _CHANNEL, route):
            return await drop("rejected", "rejected")
        gate = self._agent_tier_gate(shard, slot)
        if gate == _CHANNEL_BUDGET_REASON:
            return await drop("budget", "budget")
        if gate == "pace" and not retrying:
            if dirty:
                await self._bond_save(lanlan, shard, bond)
            return "pace"  # 刚有别的分析用过 agent 槽：素材留着，下一拍再来
        self._bond_set_status(lanlan, "")

        if not retrying:
            bond["last_screen_ts"] = now
            await self._agent_tier_spend(lanlan, shard, slot)
            await self._bond_save(lanlan, shard, bond)
            judged = [turn for turn, keep in zip(batch, flags) if keep]
            raw = await self._channel_chat(
                resolved,
                build_screen_prompt(judged),
                timeout_sec=SCREEN_TIMEOUT_SEC,
                max_completion_tokens=SCREEN_MAX_TOKENS,
                call_type="plugin_bond_screen",
            )
            self._channel_break_note(lanlan, _CHANNEL, route, ok=raw is not None)
            verdict = parse_screen(raw)
            if verdict is None:
                self.logger.info("bond screen failed: lanlan={}", lanlan)
                return await drop("screen_failed")
            if not verdict:
                self.logger.info("bond screen: lanlan={} relevant=False turns={}", lanlan, len(judged))
                return await drop("irrelevant")
            if self._agent_tier_gate(shard, slot, ignore_pace=True) == _CHANNEL_BUDGET_REASON:
                return await drop("budget", "budget")

        await self._agent_tier_spend(lanlan, shard, slot)
        raw = await self._channel_chat(
            resolved,
            build_deep_prompt(bond, batch, flags),
            timeout_sec=DEEP_TIMEOUT_SEC,
            max_completion_tokens=DEEP_MAX_TOKENS,
            call_type="plugin_bond_analysis",
        )
        self._channel_break_note(lanlan, _CHANNEL, route, ok=raw is not None)
        parsed = parse_deep(raw)
        if parsed is None:
            if not retrying:
                bond["retry_mark"] = batch_key  # 这批留着，下一拍只重试深度分析一次
                await self._bond_save(lanlan, shard, bond)
                self.logger.info("bond analysis failed, will retry once: lanlan={}", lanlan)
                return "deep_retry"
            self.logger.info("bond analysis failed twice, batch dropped: lanlan={}", lanlan)
            return await drop("deep_failed")
        return await self._bond_commit(lanlan, shard, bond, parsed, batch_key=batch_key)

    async def _bond_commit(
        self, lanlan: str, shard: _LanlanShard, bond: JsonObject, parsed: JsonObject, *, batch_key: str = "",
    ) -> str:
        """把一次完整分析的结果计分、落盘、发奖励、告诉她。"""
        if batch_key:
            bond["mark"] = batch_key
        bond["retry_mark"] = ""
        bond["analyses"] = int(bond.get("analyses") or 0) + 1
        before = (int(bond["tier"]), float(bond["closeness"]), float(bond["heart"]))
        today = self._stats_today()
        bond, events = apply_analysis(
            bond, parsed, day=today, now_iso=_now_utc().isoformat(timespec="seconds"),
        )
        kind = pick_push(events)
        if (not kind and bond.get("locked") and bond.get("side") == SIDE_LOVE
                and parsed.get("romance") in ("friend", "line") and bond.get("lost_day") != today
                and float(parsed.get("confidence") or 0.0) >= 0.6):
            kind = "lost"  # 恋慕路线被当朋友对待：有点失落，路线不变
            bond["lost_day"] = today
        if kind:
            bond["pending_push"] = kind  # 连续变化只告诉最后一次：新的覆盖旧的
            self._bond_flush_push(lanlan, bond)
        await self._bond_save(lanlan, shard, bond)
        await self._bond_record_rewards(lanlan, shard, events)
        self.logger.info(
            "bond analysis: lanlan={} tier {}->{} closeness {:+.1f} heart {:+.1f} conf={:.2f} events={}",
            lanlan, before[0], bond["tier"], bond["closeness"] - before[1], bond["heart"] - before[2],
            float(parsed.get("confidence") or 0.0), ",".join(str(e.get("kind")) for e in events) or "-",
        )
        return "analyzed"

    # ---- 面板数据 ----

    def _bond_view(self, lanlan: str, shard: _LanlanShard) -> JsonObject:
        """状态页轮询视图（纯内存小载荷，进 5s dashboard）。"""
        bond = self._bond_state(shard)
        enabled = self._bond_enabled(shard)
        day = str(self._today_str())
        analyses = int(bond["analyses"]) if bond["analysis_day"] == day else 0
        limit = self._bond_daily_limit()
        interval = self._bond_interval_minutes()
        if not enabled:
            status = "disabled"
        elif tier_budget_left(shard.cycle, day, self._agent_tier_budget()) <= 0:
            status = "budget"
        elif analyses >= limit:
            status = "limit"
        else:
            status = self._bond_status(lanlan)
            if status in ("budget", "limit"):
                status = ""
        state = self._cap_states(lanlan=lanlan, shard=shard).get("bond")
        return {
            "enabled": enabled,
            "source": state.source if state is not None else "on",
            "tier": int(bond["tier"]),
            "side": bond["side"],
            "locked": bool(bond["locked"]),
            "route": bond["route"],
            "progress": round(tier_progress(bond), 3),
            "heart_hint": heart_hint(float(bond["heart"])),
            "relation": describe_state(bond),
            "ladder": ladder_payload(bond),
            "events": list(reversed(bond["events"])),
            "reasons": list(reversed(bond["reasons"])),
            "analyses": analyses,
            "limit": limit,
            "interval": interval,
            "next_ts": float(bond["last_screen_ts"]) + interval * 60 if bond["last_screen_ts"] else 0.0,
            "status": status,
        }

    # ---- 面板入口（全部 agent_hidden：聊天场景没有直接调用的理由）----

    @ui.action(label=tr("actions.bond_set_route.label", default="选择路线"), refresh_context=True)
    @plugin_entry(
        id="bond_set_route",
        name=tr("entries.bond_set_route.name", default="选择状态路线"),
        description=tr(
            "entries.bond_set_route.description",
            default="为当前角色选择状态的发展路线：自然发展 / 纯真 / 恋慕。进入三档后不可更改。",
        ),
        input_schema={
            "type": "object",
            "properties": {
                "route": {"type": "string", "enum": list(ROUTES)},
                "expected_lanlan": {"type": "string"},
            },
            "required": ["route"],
        },
        metadata={"agent_hidden": True},
    )
    async def bond_set_route(self, route: str = "", expected_lanlan: str = "", **_: Any):
        route = str(route or "").strip()
        if route not in ROUTES:
            self.logger.warning("invalid bond route: {}", route)
            return Err(SdkError("invalid_bond_route"))
        target = await self._confirmed_current_shard(expected_lanlan)
        if target is None:
            return Err(SdkError("mood_changed"))
        lanlan, shard = target
        bond = self._bond_state(shard)
        if int(bond["tier"]) >= MAX_TIER:
            return Err(SdkError("bond_route_locked"))
        bond = set_route(bond, route, _now_utc().isoformat(timespec="seconds"))
        persist_err = self._persist_error(await self._bond_save(lanlan, shard, bond))
        if persist_err is not None:
            return persist_err
        self.logger.info("bond route set: lanlan={} route={}", lanlan, route)
        return Ok(self._bond_view(lanlan, shard))

    @ui.action(label=tr("actions.bond_reset.label", default="重置状态"), tone="danger", refresh_context=True)
    @plugin_entry(
        id="bond_reset",
        name=tr("entries.bond_reset.name", default="重置状态"),
        description=tr(
            "entries.bond_reset.description",
            default="把当前角色的状态恢复到初始（正常、自然发展），清空回忆与最近变化。不可恢复。",
        ),
        input_schema={"type": "object", "properties": {"expected_lanlan": {"type": "string"}}},
        metadata={"agent_hidden": True},
    )
    async def bond_reset(self, expected_lanlan: str = "", **_: Any):
        target = await self._confirmed_current_shard(expected_lanlan)
        if target is None:
            return Err(SdkError("mood_changed"))
        lanlan, shard = target
        bond = reset_bond(self._bond_state(shard), _now_utc().isoformat(timespec="seconds"))
        persist_err = self._persist_error(await self._bond_save(lanlan, shard, bond))
        if persist_err is not None:
            return persist_err
        self.logger.info("bond reset: lanlan={}", lanlan)
        return Ok(self._bond_view(lanlan, shard))

    @ui.action(label=tr("actions.bond_clear_log.label", default="清空记录"), refresh_context=True)
    @plugin_entry(
        id="bond_clear_log",
        name=tr("entries.bond_clear_log.name", default="清空状态记录"),
        description=tr(
            "entries.bond_clear_log.description",
            default="清空当前角色状态页的最近变化与分析理由，不改变档位和回忆。",
        ),
        input_schema={"type": "object", "properties": {"expected_lanlan": {"type": "string"}}},
        metadata={"agent_hidden": True},
    )
    async def bond_clear_log(self, expected_lanlan: str = "", **_: Any):
        target = await self._confirmed_current_shard(expected_lanlan)
        if target is None:
            return Err(SdkError("mood_changed"))
        lanlan, shard = target
        bond = self._bond_state(shard)
        bond["events"] = []
        bond["reasons"] = []
        persist_err = self._persist_error(await self._bond_save(lanlan, shard, bond))
        if persist_err is not None:
            return persist_err
        return Ok(self._bond_view(lanlan, shard))

    # ---- 调试入口（debug_mode 下由 _DEBUG_ENTRIES 注册）----

    async def _debug_bond(
        self,
        closeness: Any = None,
        heart: Any = None,
        warmth: Any = None,
        romance: str = "",
        boundary: str = "",
        moments: Any = None,
        run_now: bool = False,
        lanlan: str = "",
        **_: Any,
    ):
        """直接设置亲近度/心意、模拟一次分析结果，或跳过间隔立即分析一次。"""
        name, shard = await self._debug_target_shard(lanlan)
        bond = self._bond_state(shard)
        result: JsonObject = {"lanlan": name}
        if closeness is not None or heart is not None:
            if closeness is not None:
                bond["closeness"] = max(0.0, min(100.0, float(closeness)))
            if heart is not None:
                bond["heart"] = max(-100.0, min(100.0, float(heart)))
            await self._bond_save(name, shard, bond)
        if warmth is not None or romance or boundary or moments:
            parsed = {
                "warmth": int(warmth or 0),
                "romance": romance or "neutral",
                "boundary": boundary or "none",
                "moments": [str(m) for m in (moments or [])] if isinstance(moments, list) else [],
                "confidence": 1.0,
                "reason": "调试模拟",
            }
            result["simulated"] = await self._bond_commit(name, shard, self._bond_state(shard), parsed)
        if run_now:
            result["run"] = await self._maybe_bond_analysis(name, shard, force=True)
        bond = self._bond_state(shard)
        result.update({
            "tier": tier_label(int(bond["tier"]), bond["side"]),
            "closeness": bond["closeness"],
            "heart": bond["heart"],
            "locked": bond["locked"],
            "route": bond["route"],
            "pending_push": bond["pending_push"],
        })
        return Ok(result)
