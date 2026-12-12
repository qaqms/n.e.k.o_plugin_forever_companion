"""【已停用 · 独立模块】情绪引擎：九个情绪动作工具 + 状态机 + 连续心情邀请。

1.5.0 起情绪系统从主类拆出、整体停用：本模块**不被任何运行代码导入**，
主类不再组合 MoodActionsMixin，所以这些 @llm_tool 不会注册给模型，
面板也不展示情绪状态。代码按 1.4.8 原样保留，便于以后重新接回；
接回步骤见 ``mood/__init__.py``。

内容：情绪系统开关、连续心情（valence/arousal）积分与极端邀请、
行为参考推送、动作应用与限时解除、到期记录同步（``_supervise_mood_once``），
9 个模型可调用工具（冷战/已读不回/敷衍/风暴/求安抚/涟漪/暖流/满潮/转晴）。
"""

from __future__ import annotations

import time
from typing import Any

from plugin.sdk.plugin import Err, Ok, Result, SdkError, llm_tool, plugin_entry, quick_action, tr, ui

from ..core.fragments import recall_fragments, should_nudge_fight
from ..core.memory import memory_state
from ..core.state import (
    _ACTION_DEFAULT_MINUTES,
    _COLD_ACTIONS,
    _FRAGMENT_DEFAULT_NUDGE_GAP_MIN,
    _MOOD_ACTION_DEFAULT_LABELS,
    _MOOD_ACTION_LABEL_KEYS,
    _PROACTIVE_PAUSE_ACTIONS,
    _TIMED_ACTIONS,
    _cfg_int,
    _LanlanShard,
    _MoodState,
)
from .affect import _MOOD_AFFECT_IMPULSES, _apply_affect_impulse, _current_affect

# 停用期的调试登记项引用（与 DebugEntriesMixin._DEBUG_LANLAN_PROP 同值）
_DEBUG_LANLAN_PROP = {
    "lanlan": {"type": "string", "description": "目标角色名（缺省 = 宿主当前角色）"},
}

JsonObject = dict[str, Any]


class MoodActionsMixin:
    """情绪引擎：@llm_tool 集中地 + 状态机（应用/到期/恢复/监督）。已停用，不参与组合。"""

    async def _speak_recovery_line(self, action: str, lanlan: str) -> None:
        """只同步记录到期，不替角色宣布释怀，也不发起独立回复。"""
        label_text = self._action_label(action)
        text = (
            f"[心情记录]「{label_text}」的工具记录已到期（内部提示，不要复述本句）。"
            "这只表示插件不再保留这项行为状态，不代表你已经消气、原谅或改变感受。"
            "接下来是否回应、怎样相处、是否选择其他情绪工具，由你结合当前对话和自身性格决定。"
        )
        self.push_message(
            visibility=[],
            ai_behavior="read",
            parts=[{"type": "text", "text": text}],
            source=self.plugin_id,
            target_lanlan=lanlan,
            priority=4,
            coalesce_key=f"{self.plugin_id}.mood_recovered",
            metadata={"message_type": f"{self.plugin_id}.mood_recovered", "expired_action": action},
        )

    async def _supervise_mood_once(self) -> None:
        """原监督步骤中情绪相关的部分（到期解除、兜底解除、行为参考定时同步）。

        接回时在主类 ``_supervise_once`` 的遍历里调用本方法即可。
        """
        for lanlan, shard in list(self._shards.items()):
            if not shard.loaded:
                continue
            expired = self._expire_timed_action_if_due(shard)
            if expired:
                await self._on_mood_expired(lanlan, shard, expired)
            fallback = await self._fallback_open_action_if_due(shard)
            if fallback:
                await self._on_mood_expired(lanlan, shard, fallback)
        for lanlan, shard in list(self._shards.items()):
            if not shard.loaded:
                continue
            if not (self._mood_enabled(shard) and shard.mood.is_active()):
                continue
            if time.time() - shard.last_mood_instruction_ts > 180:
                self._push_mood_instruction(lanlan, shard)

    async def _on_mood_expired(self, lanlan: str, shard: _LanlanShard, action: str) -> None:
        await self._save_shard_mood(lanlan, shard)
        shard.last_injected_whisper_key = ""
        await self._speak_recovery_line(action, lanlan)

    async def _fallback_open_action_if_due(self, shard: _LanlanShard | None = None) -> str:
        """非限时动作（仅 seek_harbor）的兜底自动解除，返回被解除的动作名。

        seek_harbor 的 expires_at=0 永不过期：若模型忘了调 rising_tide
        （低质量模型很可能），她会永远停在"求安抚"状态、宿主主动搭话被无限期暂停。
        超阈值后自动解除，与限时动作保持对称；阈值配 0 则关闭兜底。
        """
        shard = shard or self._current_shard()
        state = shard.mood
        if not state.action or state.action in _TIMED_ACTIONS:
            return ""
        # 注意不能用 `or 120`：配 0 表示用户显式关闭兜底，不能被默认值吞掉
        limit_min = _cfg_int(self._mood_cfg, "open_action_timeout_minutes", 20, lo=0, hi=1440)
        if limit_min <= 0 or state.started_at <= 0:
            return ""
        if time.time() - state.started_at < limit_min * 60:
            return ""
        action = state.action
        state.record_event("expire", action, "timer")
        state.clear_action()
        self.logger.info("open-ended mood action {} exceeded {}min; auto-resolved", action, limit_min)
        return action

    # ==========================================
    # 情绪系统：LLM 工具自主决策
    # ==========================================

    def _mood_enabled(self, shard: _LanlanShard | None = None) -> bool:
        # 1.2.7 能力中心收编：总开关 ∧ [mood].enabled ∧ 用户否决集，
        # 判定逻辑统一进 core.capabilities.evaluate（方法名与签名不变，
        # 既有调用面/测试猴补丁路径全部不动）
        return self._cap_effective("mood_engine", shard=shard)

    def _mood_active_lanlans(self) -> list[str]:
        """有"需暂停主动搭话"的情绪动作生效中的角色集：引用计数的数据源（每次现算，自愈）。

        只统计 _PROACTIVE_PAUSE_ACTIONS 白名单（重度负面）：心有涟漪/暖流涌动/
        满潮欢喜生效时不计入，宿主主动搭话不被暂停。
        """
        return sorted(
            lanlan
            for lanlan, shard in list(self._shards.items())  # 快照：别的线程可能正在加角色
            if shard.loaded
            and self._mood_enabled(shard)
            and shard.mood.is_active()
            and shard.mood.action in _PROACTIVE_PAUSE_ACTIONS
        )

    def _should_pause_proactive(self) -> bool:
        """任何角色有重度负面情绪动作生效中都暂停宿主主动搭话（白名单制）。

        不只静默类：爆发中她不会平静地约人打球，敷衍中不会主动
        找话题——主动推送（小游戏/新闻/话题）与当前情绪人格冲突，
        会造成"窜台"（实测：爆发中被插入羽毛球邀请）。
        心有涟漪/暖流涌动/满潮欢喜不暂停：小情绪和好心情不该掐断
        宿主的主动搭话（开心时她反而被静默，逻辑反了）。"""
        return bool(self._mood_active_lanlans())

    def _is_silent_mood_active(self, shard: _LanlanShard | None = None) -> bool:
        """该角色冷战沉默/已读不回生效中：插件侧应停止对她的一切主动输出。"""
        shard = shard or self._current_shard()
        return bool(
            self._mood_enabled(shard) and shard.mood.is_active() and shard.mood.action in ("ebb_tide", "sea_fog")
        )

    def _action_label(self, action: str) -> str:
        """运行时解析情绪动作的显示标签（走插件 i18n，失败退回默认中文）。"""
        key = _MOOD_ACTION_LABEL_KEYS.get(action)
        if key:
            try:
                resolved = self.i18n.t(key, default=_MOOD_ACTION_DEFAULT_LABELS.get(action, action))
                text = str(resolved or "").strip()
                if text:
                    return text
            except Exception:  # noqa: BLE001 - 标签只是展示用途
                pass
        return _MOOD_ACTION_DEFAULT_LABELS.get(action, action)

    _MOOD_BEHAVIOR_HINTS = {
        "ebb_tide": (
            "你记录了暂时保持距离的意愿，可能还在意当前对话里某件具体的事。"
            "是否沉默、解释缘由或接住重要的话，按你自己的感受判断；"
            "不需要为了维持状态而忽略所有消息，也不必等对方道歉才允许改变。"
        ),
        "sea_fog": (
            "你记录了暂时不接当前话题的意愿，这不一定是一场冷战。"
            "什么时候接回话题、是否简短回应或换个话题，由你决定；"
            "不需要假装没看见，也不必为维持工具状态而拒绝所有交流。"
        ),
        "shallow_reef": (
            "你记录了此刻不太想展开交流的意愿，可以减少主动分享、反问或延伸话题。"
            "具体措辞、回答长度和是否解释原因沿用你的性格；"
            "必要的事情仍可以认真回答，不限定为「嗯」「哦」等固定短词。"
        ),
        "storm_surge": (
            "你记录了想表达强烈感受的意愿，可以说清当前对话里具体哪里难受、在意什么。"
            "表达的力度、长度和方式由你的性格决定，也可以克制或简短。"
            "只依据真实对话与已有记忆，不虚构积攒的委屈；"
            "表达之后可以继续沟通或安静下来，不要求每轮都重复爆发。"
        ),
        "seek_harbor": (
            "你记录了想被关心或理解的感受。可以按自己的性格直接说出需要，"
            "也可以暂时不说；不要求欲言又止、暗示不舒服或隐藏诉求。"
        ),
        "ripple": (
            "你记录了一点在意或别扭，可以自然表达，也可以边聊边消化。"
            "是否被解释或关心打动，由你判断，不要求带刺或立刻被哄好。"
            "想更新记录时可以选择其他工具或 mood_rising_tide。"
        ),
        "warm_current": (
            "你记录了想亲近或陪伴对方的感受，怎样表达沿用自己的性格。"
            "不要求撒娇、增加话量或改变原本的人格；"
            "感受变化时可以自然表达，想更新记录时也可调用 mood_rising_tide 或其他工具。"
        ),
        "spring_tide": (
            "你记录了一份开心或兴奋，愿意的话可以分享具体发生的好事。"
            "也可以安静享受，不要求主动找话或持续热闹；"
            "感受变化时可选择其他工具或 mood_rising_tide 更新记录。"
        ),
        "rising_tide": (
            "你选择结束之前的情绪工具记录。是否已经释怀、是否仍有余绪，"
            "以及怎样继续相处，由你自己决定，不要求立刻温暖或亲近。"
        ),
    }

    # 动作 → 连续心情冲量表与读写逻辑在 affect.py；类属性指到模块级表，
    # 保持 tm.ForeverCompanionPlugin._MOOD_AFFECT_IMPULSES 与 self._MOOD_AFFECT_IMPULSES 可用。
    _MOOD_AFFECT_IMPULSES = _MOOD_AFFECT_IMPULSES

    def _affect_arousal_baseline(self) -> float:
        """[mood].arousal_baseline：活跃度静息基线（每次现读，兼容配置整体替换）。

        合法区间 [0,1]，越界 clamp；坏值回落默认 0.35（同 _tone_float_cfg 惯例）。
        """
        return max(0.0, min(1.0, self._mood_float_cfg("arousal_baseline", 0.35)))

    def _mood_float_cfg(self, key: str, default: float) -> float:
        """[mood] 数值配置：每次现读（兼容配置整体替换），坏值回落默认。"""
        try:
            return float(self._mood_cfg.get(key, default))
        except (TypeError, ValueError):
            return default

    def _maybe_extreme_affect_invite(self, lanlan: str, shard: _LanlanShard) -> bool:
        """持续极端心情 → push 一次明确的动作邀请（只递状态，她仍可自主决定）。

        与语气感知筛选 nudge 互补：nudge 看单轮情绪浓度，这里看"持续状态"——
        valence 越过 ±[mood].extreme_invite_threshold（默认 0.4，对应面板"低落/
        雀跃"档）并持续 extreme_invite_after_minutes（默认 20）才邀请一次；
        回到常态清零计时，换侧（低落↔高涨）重新计时；动作生效中跳过
        （她已经在表达了）；邀请后进入 extreme_invite_cooldown_minutes（默认 30）。
        """
        if not self._mood_enabled(shard) or shard.mood.is_active():
            shard.affect_extreme_since = 0.0
            shard.affect_extreme_side = 0
            return False
        threshold_raw = self._mood_float_cfg("extreme_invite_threshold", 0.4)
        if threshold_raw <= 0:
            return False  # 配 0 = 关闭持续极端邀请
        threshold = min(1.0, threshold_raw)
        after_sec = max(1, int(self._mood_float_cfg("extreme_invite_after_minutes", 20))) * 60
        cooldown_sec = max(1, int(self._mood_float_cfg("extreme_invite_cooldown_minutes", 30))) * 60
        now = time.time()
        valence, _arousal = self._current_affect(shard, now=now)
        side = -1 if valence <= -threshold else (1 if valence >= threshold else 0)
        if side == 0:
            shard.affect_extreme_since = 0.0
            shard.affect_extreme_side = 0
            return False
        if shard.affect_extreme_side != side:
            shard.affect_extreme_side = side
            shard.affect_extreme_since = now
            return False
        if now - shard.affect_extreme_since < after_sec:
            return False
        if now - shard.last_extreme_invite_ts < cooldown_sec:
            return False
        shard.last_extreme_invite_ts = now
        if side < 0:
            text = (
                "（心情观察）插件估计的心情读数偏低已有一阵，这未必代表你此刻的真实感受。"
                "如果你确实想表达，"
                "可以调用 mood_drift_bottle 把它写下来，或用 mood_ripple / mood_shallow_reef "
                "轻轻表达出来（mood_sea_fog / mood_ebb_tide 会更重，真的很难受再用）；"
                "觉得还好就忽略这条，不用勉强。"
            )
        else:
            text = (
                "（心情观察）插件估计的心情读数偏高已有一阵，这未必代表你此刻的真实感受。"
                "如果你确实想留下一份开心，"
                "可以调用 mood_drift_bottle 记下来，或用 mood_warm_current / mood_spring_tide "
                "表达出来；觉得还好就忽略这条。"
            )
        self.push_message(
            visibility=[],
            ai_behavior="read",
            parts=[{"type": "text", "text": text}],
            source=self.plugin_id,
            target_lanlan=lanlan,
            coalesce_key=f"{self.plugin_id}.affect_extreme_invite",
            metadata={
                "message_type": f"{self.plugin_id}.affect_extreme_invite",
                "side": "low" if side < 0 else "high",
                "valence": round(valence, 2),
            },
        )
        self.logger.info(
            "extreme affect invite pushed for {} (side={} valence={:.2f})",
            lanlan,
            "low" if side < 0 else "high",
            valence,
        )
        return True

    def _current_affect(self, shard: _LanlanShard, now: float | None = None) -> tuple[float, float]:
        """薄委托：连续心情当前值（惰性衰减，arousal 向静息基线回归），实现在 affect.py。"""
        return _current_affect(shard.mood, now=now, arousal_baseline=self._affect_arousal_baseline())

    def _apply_affect_impulse(self, shard: _LanlanShard, dv: float, da: float, now: float | None = None) -> None:
        """薄委托：先惰性衰减再叠加冲量并 clamp，实现在 affect.py。"""
        _apply_affect_impulse(shard.mood, dv, da, now=now, arousal_baseline=self._affect_arousal_baseline())

    def _push_mood_instruction(self, lanlan: str | None = None, shard: _LanlanShard | None = None) -> None:
        """心情动作生效瞬间把行为指令单独推入该角色的对话上下文（read 通道）。

        与身体状态注入解耦：注入有 interval_n/变化门控，捎带的线
        送不及时；这里保证模型在下一轮对话就看到明确的行为要求。
        """
        name = str(lanlan or "").strip() or self._current_shard_name()
        shard = shard or self._get_shard(name)
        line = self._build_mood_context_line(shard)
        if not line:
            return
        self.push_message(
            visibility=[],
            ai_behavior="read",
            parts=[{"type": "text", "text": line}],
            source=self.plugin_id,
            target_lanlan=name,
            coalesce_key=f"{self.plugin_id}.mood_instruction",
            metadata={
                "message_type": f"{self.plugin_id}.mood_instruction",
                "action": shard.mood.action,
            },
        )
        shard.last_mood_instruction_ts = time.time()
        self.logger.info("mood instruction pushed: {} for {}", shard.mood.action, name)

    def _build_mood_context_line(self, shard: _LanlanShard | None = None) -> str:
        """随身体轻语一起注入的"她现在的心情"提示（per-shard）。

        每个动作附带行为基调（_MOOD_BEHAVIOR_HINTS），确保模式切换
        在对话里可感知——只报状态名模型往往维持原语气。基调是引导而非锁：
        情绪变了随时可调任何情绪工具切换（0.6.8 起去掉"必须先调 rising_tide"硬锁）。
        """
        shard = shard or self._current_shard()
        if not self._mood_enabled(shard) or not shard.mood.is_active():
            return ""
        action = shard.mood.action
        action_label = self._action_label(action)
        reason = shard.mood.reason.strip()
        source = (
            "用户明确要求的体验"
            if shard.mood.origin == "user"
            else ("你最近一次选择" if shard.mood.origin == "self" else "之前保存")
        )
        line = f"[心情记录] {source}的工具状态是「{action_label}」。"
        hint = self._MOOD_BEHAVIOR_HINTS.get(action)
        if hint:
            line += f"\n行为基调：{hint}"
        if reason:
            line += f"\n当时记录的原因：{reason}。"
        line += (
            "\n这项记录是参考，不定义你全部的感受，也不覆盖你的性格和当前对话。"
            "语气、回应方式和是否改变感受由你决定，没有固定的情绪发展步骤。"
        )
        line += (
            "\n如果想让记录跟上你的选择，可以调用其他情绪工具或 mood_rising_tide；"
            "无需先调用工具才允许改变语气。不要复述这份内部提示。"
        )
        return line

    async def _apply_mood_action(
        self,
        *,
        action: str,
        minutes: int | None,
        reason: str,
        timed: bool,
        lanlan: str | None = None,
        origin: str = "self",
    ) -> Result[JsonObject]:
        """应用一个情绪动作并落盘；返回 Ok(payload) 或在任一 key 写失败时回 Err
        （1.2.2 批次2：工具/入口据此向宿主传播，不再无条件成功）。"""
        name = str(lanlan or "").strip() or self._current_shard_name()
        shard = await self._ensure_shard(name)
        now = time.time()
        expired = self._expire_timed_action_if_due(shard)
        if expired:
            await self._on_mood_expired(name, shard, expired)
        previous = shard.mood.action
        # 我的日记素材：记一笔动作事件。origin=user 是主人明确要求的演示
        # （"让她冷战"不算他对她不好），origin=self 才是她的自主反应
        self._feed_review_action(shard, action, origin=origin)
        # 相处统计：同口径记当日情绪事件（origin=user 不计）；两路增量与 mood
        # 一起即时落盘（批次2 起，不再"搭车"等下一条用户消息）
        self._feed_stats_mood_event(shard, action, origin=origin)
        # 默认时长：三个新动作有各自的默认（心有涟漪 15 分钟、暖流/满潮 30 分钟），
        # 其余动作回落 mood.default_action_minutes 配置
        default_minutes = _ACTION_DEFAULT_MINUTES.get(action)
        if default_minutes is None:
            default_minutes = _cfg_int(self._mood_cfg, "default_action_minutes", 10)
        duration_min = minutes if minutes and minutes > 0 else default_minutes
        duration_min = min(max(duration_min, 1), 720)
        shard.mood.action = action
        shard.mood.reason = reason[:200]
        shard.mood.started_at = now
        shard.mood.expires_at = now + duration_min * 60 if timed else 0.0
        shard.mood.origin = "user" if origin == "user" else "self"
        shard.mood.record_event(
            "switch" if previous and previous != action else "choose",
            action,
            shard.mood.origin,
            shard.mood.reason,
            previous_action=previous,
        )
        shard.tone_window = []
        shard.last_injected_whisper_key = ""
        # 动作冲量叠加进连续心情（先惰性衰减到当前再加，clamp 域内）；
        # 随下面的 _save_shard_mood 一起落盘
        impulse = self._MOOD_AFFECT_IMPULSES.get(action)
        if impulse is not None:
            self._apply_affect_impulse(shard, impulse[0], impulse[1], now=now)
        # 新情绪回合开始：重置和好提醒节流，允许在新回合里重新提醒一次
        shard.last_reconcile_nudge_ts = 0.0
        res_mood = await self._save_shard_mood(name, shard)
        # 增量即时补刷（批次2）：情绪事件进了 stats@、动作事件进了 review@，
        # 必须随本次动作一起落盘，而不是等下一条用户消息才冲刷
        res_stats = await self._save_shard_stats(name, shard)
        if self._review_enabled(shard):
            res_review = await self._save_review_material(name, shard)
        else:
            res_review = Ok(None)
        # 立即同步最新选择，避免等待常规注入时工具记录已经到期。
        self._push_mood_instruction(name, shard)
        # 情绪动作生效后同步主动搭话暂停（白名单引用计数：只有重度负面动作
        # 会真正暂停——防小游戏/新闻推送窜台；中间态/正面动作此处为无操作）。
        # 1.2.2 审查轮 P2：水位写失败纳入聚合——"暂停了但水位没存住"是
        # 总开关卡死的源头，对用户必须可见（内存动作照常生效，重启后自愈）
        res_pause = await self._maybe_sync_proactive_pause()
        payload: JsonObject = {
            "action": action,
            "duration_minutes": duration_min if timed else 0,
            "reason": shard.mood.reason,
            "lanlan": name,
        }
        persist_err = self._persist_error(res_mood, res_stats, res_review, res_pause)
        if persist_err is not None:
            # 动作已在内存与上下文中生效（降级契约）；只是盘上缺一两笔——
            # 如实报错，让调用它的工具/入口向用户传播
            return persist_err
        self.logger.info("mood action applied: {} for {} ({}min)", action, name, payload["duration_minutes"])
        return Ok(payload)

    def _expire_timed_action_if_due(self, shard: _LanlanShard) -> str:
        """限时动作到期则清除，返回被解除的动作名（未到期返回空串）。"""
        state = shard.mood
        if not state.is_active():
            expired = state.action
            if expired:
                state.record_event("expire", expired, "timer")
                state.clear_action()
            return expired
        return ""

    @llm_tool(
        name="mood_ebb_tide",
        # 注意：@llm_tool 的 description 走 LLM_TOOL_REGISTER 链路，宿主不做 i18n 解析，
        # 传 tr() 会被 str() 成 dict repr 噪音，故此处用纯字符串
        description=(
            "冷战沉默：记录你因当前对话中的事情暂时想保持距离的选择。"
            "是否沉默、解释或回应重要的话由你决定，可以随时改变，不要求等道歉或计时结束。"
        ),
        parameters={
            "type": "object",
            "properties": {
                "minutes": {"type": "integer", "description": "持续多少分钟（1~720），不填用默认值"},
                "reason": {"type": "string", "description": "一两句话记下为什么（只给自己看）"},
            },
        },
        timeout=15.0,
    )
    async def tool_cold_violence(self, minutes: int | None = None, reason: str = "", **kwargs: Any):
        lanlan = await self._attribution_lanlan(kwargs)
        shard = await self._ensure_shard(lanlan)
        if not self._mood_enabled(shard):
            return Err(SdkError("情绪系统未开启"))
        res = await self._apply_mood_action(
            action="ebb_tide", minutes=minutes, reason=reason, timed=True, lanlan=lanlan
        )
        if isinstance(res, Err):
            return res
        return Ok({**res.value, "note": "已记录冷战沉默。是否回应、保持距离或改变选择，由你结合当前对话决定。"})

    @llm_tool(
        name="mood_sea_fog",
        description=(
            "已读不回：记录你暂时不想接当前话题的选择，不一定是生气或冷战。"
            "是否简短回应、何时接回话题或换个话题由你决定；不代表宿主真实的已读回执。"
        ),
        parameters={
            "type": "object",
            "properties": {
                "minutes": {"type": "integer", "description": "静默多少分钟（1~720）"},
                "reason": {"type": "string", "description": "为什么不回（只给自己看）"},
            },
        },
        timeout=15.0,
    )
    async def tool_read_ignore(self, minutes: int | None = None, reason: str = "", **kwargs: Any):
        lanlan = await self._attribution_lanlan(kwargs)
        shard = await self._ensure_shard(lanlan)
        if not self._mood_enabled(shard):
            return Err(SdkError("情绪系统未开启"))
        res = await self._apply_mood_action(action="sea_fog", minutes=minutes, reason=reason, timed=True, lanlan=lanlan)
        if isinstance(res, Err):
            return res
        return Ok({**res.value, "note": "已记录已读不回。是否暂时搁置、接回话题或简短回应，由你决定。"})

    @llm_tool(
        name="mood_shallow_reef",
        description=(
            "敷衍模式：记录你现在不太想展开交流的选择，可以减少主动分享或延伸话题。"
            "措辞和回答长度由你的性格与话题决定，必要的问题仍可认真回答，不限定固定短词。"
        ),
        parameters={
            "type": "object",
            "properties": {
                "minutes": {"type": "integer", "description": "持续多少分钟（1~720）"},
                "reason": {"type": "string", "description": "为什么敷衍（只给自己看）"},
            },
        },
        timeout=15.0,
    )
    async def tool_perfunctory(self, minutes: int | None = None, reason: str = "", **kwargs: Any):
        lanlan = await self._attribution_lanlan(kwargs)
        shard = await self._ensure_shard(lanlan)
        if not self._mood_enabled(shard):
            return Err(SdkError("情绪系统未开启"))
        res = await self._apply_mood_action(
            action="shallow_reef", minutes=minutes, reason=reason, timed=True, lanlan=lanlan
        )
        if isinstance(res, Err):
            return res
        return Ok({**res.value, "note": "已记录敷衍应付。不太想展开也可以正常回答，怎样表达由你决定。"})

    @llm_tool(
        name="mood_storm_surge",
        description=(
            "情绪风暴：记录你想表达强烈感受的选择，可以说清当前真实对话里具体在意的事情。"
            "表达力度和方式由你决定，不虚构长期委屈，不要求说重话或每轮持续爆发。"
        ),
        parameters={
            "type": "object",
            "properties": {
                "minutes": {"type": "integer", "description": "爆发状态持续多少分钟（1~720）"},
                "reason": {"type": "string", "description": "爆发的原因（只给自己看）"},
            },
        },
        timeout=15.0,
    )
    async def tool_emotional_outburst(self, minutes: int | None = None, reason: str = "", **kwargs: Any):
        lanlan = await self._attribution_lanlan(kwargs)
        shard = await self._ensure_shard(lanlan)
        if not self._mood_enabled(shard):
            return Err(SdkError("情绪系统未开启"))
        res = await self._apply_mood_action(
            action="storm_surge", minutes=minutes, reason=reason, timed=True, lanlan=lanlan
        )
        if isinstance(res, Err):
            return res
        return Ok({**res.value, "note": "已记录情绪风暴。是否表达、表达多少以及之后怎样相处，由你自己决定。"})

    @llm_tool(
        name="mood_seek_harbor",
        description=(
            "想要被安抚：记录你希望被关心或理解的感受。"
            "可以直接表达需要，也可以暂时不说，沿用自己的性格，不要求隐藏诉求。"
        ),
        parameters={
            "type": "object",
            "properties": {
                "reason": {"type": "string", "description": "为什么想被哄（只给自己看）"},
            },
        },
        timeout=15.0,
    )
    async def tool_want_comfort(self, reason: str = "", **kwargs: Any):
        lanlan = await self._attribution_lanlan(kwargs)
        shard = await self._ensure_shard(lanlan)
        if not self._mood_enabled(shard):
            return Err(SdkError("情绪系统未开启"))
        res = await self._apply_mood_action(
            action="seek_harbor", minutes=None, reason=reason, timed=False, lanlan=lanlan
        )
        if isinstance(res, Err):
            return res
        return Ok({**res.value, "note": "已记录想要被安抚。是否表达需要、怎样表达，由你决定。"})

    @llm_tool(
        name="mood_ripple",
        description=(
            "心有涟漪：记录一点在意或别扭，而不是强烈冲突。"
            "怎样表达、是否被安抚打动由你决定，不要求带刺、一哄就好或升级为冷战。"
        ),
        parameters={
            "type": "object",
            "properties": {
                "minutes": {"type": "integer", "description": "持续多少分钟（1~720），不填默认 15 分钟"},
                "reason": {"type": "string", "description": "为什么有点小情绪（只给自己看）"},
            },
        },
        timeout=15.0,
    )
    async def tool_ripple(self, minutes: int | None = None, reason: str = "", **kwargs: Any):
        lanlan = await self._attribution_lanlan(kwargs)
        shard = await self._ensure_shard(lanlan)
        if not self._mood_enabled(shard):
            return Err(SdkError("情绪系统未开启"))
        res = await self._apply_mood_action(action="ripple", minutes=minutes, reason=reason, timed=True, lanlan=lanlan)
        if isinstance(res, Err):
            return res
        return Ok({**res.value, "note": "已记录心有涟漪。怎样表达、是否释怀由你决定，想更新记录时可以选择其他工具。"})

    @llm_tool(
        name="mood_warm_current",
        description=(
            "暖流涌动：记录你想亲近或陪伴对方的正面感受，表达方式沿用自身性格。"
            "不要求撒娇、改变人格或增加话量；"
            "如果是委屈低落想被哄，用 mood_seek_harbor 而不是本工具。"
        ),
        parameters={
            "type": "object",
            "properties": {
                "minutes": {"type": "integer", "description": "持续多少分钟（1~720），不填默认 30 分钟"},
                "reason": {"type": "string", "description": "为什么想黏着他（只给自己看）"},
            },
        },
        timeout=15.0,
    )
    async def tool_warm_current(self, minutes: int | None = None, reason: str = "", **kwargs: Any):
        lanlan = await self._attribution_lanlan(kwargs)
        shard = await self._ensure_shard(lanlan)
        if not self._mood_enabled(shard):
            return Err(SdkError("情绪系统未开启"))
        res = await self._apply_mood_action(
            action="warm_current", minutes=minutes, reason=reason, timed=True, lanlan=lanlan
        )
        if isinstance(res, Err):
            return res
        return Ok({**res.value, "note": "已记录暖流涌动。是否表达亲近、怎样表达由你决定，不要求改变自身性格。"})

    @llm_tool(
        name="mood_spring_tide",
        description=(
            "满潮欢喜：记录你当前的开心或兴奋，愿意时可以分享真实发生的好事，也可安静享受。"
            "它表示心情本身很好，与用来结束负面状态的 mood_rising_tide 不是一回事。"
        ),
        parameters={
            "type": "object",
            "properties": {
                "minutes": {"type": "integer", "description": "持续多少分钟（1~720），不填默认 30 分钟"},
                "reason": {"type": "string", "description": "为什么这么开心（只给自己看）"},
            },
        },
        timeout=15.0,
    )
    async def tool_spring_tide(self, minutes: int | None = None, reason: str = "", **kwargs: Any):
        lanlan = await self._attribution_lanlan(kwargs)
        shard = await self._ensure_shard(lanlan)
        if not self._mood_enabled(shard):
            return Err(SdkError("情绪系统未开启"))
        res = await self._apply_mood_action(
            action="spring_tide", minutes=minutes, reason=reason, timed=True, lanlan=lanlan
        )
        if isinstance(res, Err):
            return res
        return Ok({**res.value, "note": "已记录满潮欢喜。分享还是安静享受，由你决定，不要求持续热闹。"})

    @llm_tool(
        name="mood_rising_tide",
        description=(
            "心情好了：你自主决定结束之前的情绪工具记录时使用。"
            "不要求收到道歉，也不要求立刻亲近或没有余绪；是否释怀、怎样相处由你决定。"
        ),
        parameters={
            "type": "object",
            "properties": {
                "reason": {"type": "string", "description": "为什么和好了（只给自己看）"},
            },
        },
        timeout=15.0,
    )
    async def tool_feeling_better(self, reason: str = "", **kwargs: Any):
        lanlan = await self._attribution_lanlan(kwargs)
        shard = await self._ensure_shard(lanlan)
        if not self._mood_enabled(shard):
            return Err(SdkError("情绪系统未开启"))
        previous = shard.mood.action or ""
        expired = self._expire_timed_action_if_due(shard)
        if expired:
            await self._on_mood_expired(lanlan, shard, expired)
            previous = ""
        # 自主结束工具记录，本身不作为持久状态保存；
        # 连续心情给缓解冲量（先惰性衰减到当前：负 valence 减半、arousal ×0.6），
        # 不清零——被哄好之后余温还在，靠自然衰减慢慢回落
        valence, arousal = self._current_affect(shard)
        relieved = _MoodState()
        relieved.valence = valence / 2 if valence < 0 else valence
        relieved.arousal = arousal * 0.6
        relieved.affect_updated_at = time.time()
        relieved.history = [dict(item) for item in shard.mood.history]
        if previous:
            relieved.record_event("release", previous, "self", (reason or "")[:200])
        shard.mood = relieved
        shard.tone_window = []
        shard.last_injected_whisper_key = ""
        # 相处统计（1.1.0）：她主动调转晴结束负面情绪 = 一次和好
        # （口径：此前确实处于负面状态才算——没生过气就"转晴"不计数）
        if previous in _COLD_ACTIONS:
            self._feed_stats_made_up(shard)
        res_mood = await self._save_shard_mood(lanlan, shard)
        # 和好计数即时落盘（1.2.2 批次2）：过去只进内存、等下一条用户消息冲刷
        res_stats = await self._save_shard_stats(lanlan, shard) if previous in _COLD_ACTIONS else Ok(None)
        await self._maybe_sync_proactive_pause()
        persist_err = self._persist_error(res_mood, res_stats)
        if persist_err is not None:
            return persist_err
        self.logger.info("mood recovered via llm tool for {}, previous={}", lanlan, previous)
        return Ok(
            {
                "previous_action": previous,
                "reason": (reason or "")[:200],
                "note": "已按你的选择结束情绪工具记录。是否仍有余绪、怎样继续相处由你决定，无需立刻亲近。",
            }
        )

    async def _maybe_fragment_fight_nudge(
        self, lanlan: str, shard: _LanlanShard, record: JsonObject, now: float
    ) -> None:
        """吵架轻语：重度负面动作生效中又捕获到"过激/厌恶"类碎片时，
        低频提醒一句"你记得吗"（附一条相关的旧碎片作佐证）——她可以忽略，
        用不用、怎么用仍由她自己决定。

        1.5.0 起随情绪系统停用（原在碎片捕获成功后调用）：接回时在
        ``_maybe_capture_fragments`` 落盘成功后 ``await self._maybe_fragment_fight_nudge(lanlan, shard, record, now)``。"""
        if memory_state(record) != "active":
            return
        action = shard.mood.action if shard.mood.is_active() else ""
        if not should_nudge_fight(record, action, _PROACTIVE_PAUSE_ACTIONS):
            return
        gap_min = self._fragments_float_cfg("nudge_gap_minutes", _FRAGMENT_DEFAULT_NUDGE_GAP_MIN)
        if now - shard.last_fragment_nudge_ts < max(60.0, gap_min * 60):
            return
        related = recall_fragments(shard.diary, kind=str(record["kind"]), limit=2)
        related_hint = ""
        for item in related:
            if item is record:
                continue
            related_hint = f"之前还记过一笔：「{item.get('quote')}」。"
            break
        shard.last_fragment_nudge_ts = now
        self.push_message(
            visibility=[],
            ai_behavior="read",
            parts=[{"type": "text", "text": (
                f"（时光日记提醒）你刚刚在心里记下了一笔：他说「{record.get('quote')}」"
                f"（{record.get('note') or '此刻的事'}）。{related_hint}"
                "如果这笔账你还放在心上，可以调用 mood_recall_fragments 翻翻这本日记，"
                "再用你自己的方式让他知道。想翻篇的话，忽略就好。"
            )}],
            source=self.plugin_id,
            target_lanlan=lanlan,
            coalesce_key=f"{self.plugin_id}.fragment_nudge",
            metadata={"message_type": f"{self.plugin_id}.fragment_nudge", "kind": record["kind"]},
        )
        self.logger.info("fragment fight nudge pushed for {} (kind={})", lanlan, record["kind"])

    # 和好信号关键词：冷战/小情绪中用户消息命中任一关键词时提醒她该调工具了。
    # 只取高置信度的道歉/安抚词，避免日常聊天误触发。
    _RECONCILE_HINT_KEYWORDS = (
        "对不起",
        "抱歉",
        "原谅",
        "别生气",
        "不要生气",
        "别不理",
        "我错了",
        "和好",
        "理理我",
        "不要不理",
        "错了嘛",
    )

    async def _maybe_nudge_reconcile(self, text: str, lanlan: str | None = None) -> None:
        """沉默/小情绪期间，用户像在道歉/哄她时，推一条 read 提醒（定向到该角色）。

        背景：模型常常"演"出和好却忘了调 mood_rising_tide 切状态，
        导致面板情绪卡在冷战不动。提醒只递一句，是否和好仍由她自己决定；
        5 分钟节流（per-shard），新情绪回合开始时重置（见 _apply_mood_action）。
        名单含心有涟漪："能哄好"正是这个中间态的存在意义。

        1.5.0 起随情绪系统停用（原在 ``_handle_new_user_message`` 里每条新消息调用）。
        """
        name = str(lanlan or "").strip() or self._current_shard_name()
        shard = self._get_shard(name)
        if not self._mood_enabled(shard) or not shard.mood.is_active():
            return
        if shard.mood.action not in ("ebb_tide", "sea_fog", "shallow_reef", "ripple"):
            return
        lowered = str(text or "").lower()
        if not any(word in lowered for word in self._RECONCILE_HINT_KEYWORDS):
            return
        now = time.time()
        if now - shard.last_reconcile_nudge_ts < 300:
            return
        shard.last_reconcile_nudge_ts = now
        self.push_message(
            visibility=[],
            ai_behavior="read",
            parts=[
                {
                    "type": "text",
                    "text": (
                        "（对话参考）对方的话里出现了道歉或安抚的词，这不代表事情已经说清。"
                        "是否被理解、是否愿意回应或释怀，由你结合上下文判断。"
                        "如果想更新工具记录，可以选择其他情绪工具或 mood_rising_tide；"
                        "无需先调用工具才允许改变语气，也可以保持当前选择或忽略这条提醒。"
                    ),
                }
            ],
            source=self.plugin_id,
            target_lanlan=name,
            coalesce_key=f"{self.plugin_id}.reconcile_nudge",
            metadata={"message_type": f"{self.plugin_id}.reconcile_nudge", "during_action": shard.mood.action},
        )
        self.logger.info("reconcile nudge pushed during {} for {}", shard.mood.action, name)

    # ---- 面板/Agent 入口（原 mixins/panel.py，1.5.0 随情绪系统停用一并搬来）----
    # 接回时需在本模块顶部补导入 plugin_entry / quick_action / tr / ui。

    @ui.action(
        label=tr("actions.liftMood.label", default="结束当前状态"),
        confirm=tr(
            "actions.liftMood.confirm",
            default="结束当前角色的情绪工具状态？心情观察与变化记录会保留，这不代表角色已经释怀。",
        ),
        refresh_context=True,
    )
    @plugin_entry(
        id="lift_mood",
        name=tr("entries.lift_mood.name", default="解除情绪动作"),
        description=tr("entries.lift_mood.description", default="立刻结束当前生效的冷战沉默/已读不回等情绪状态。"),
        input_schema={
            "type": "object",
            "properties": {
                "expected_lanlan": {"type": "string"},
                "expected_started_at": {"type": "number"},
            },
        },
    )
    @quick_action(icon="🫖", priority=5)
    async def lift_mood(self, **kwargs: Any):
        lanlan = await self._attribution_lanlan(kwargs)
        shard = await self._ensure_shard(lanlan)
        if ("expected_lanlan" in kwargs and kwargs["expected_lanlan"] != lanlan) or (
            "expected_started_at" in kwargs and kwargs["expected_started_at"] != shard.mood.started_at
        ):
            return Err(SdkError("mood_changed"))
        expired = self._expire_timed_action_if_due(shard)
        if expired:
            await self._on_mood_expired(lanlan, shard, expired)
            await self._maybe_sync_proactive_pause()
        previous = shard.mood.action
        if not previous:
            return Ok({"cleared": False, "note": "no_active_mood"})
        # 只清动作字段：连续心情（valence/arousal）保留，靠惰性衰减自然回落，
        # 手动解除不该把余波瞬间清零（reset_all 全量重置才是 _MoodState()）
        shard.mood.record_event("release", previous, "user")
        shard.mood.clear_action()
        shard.tone_window = []
        shard.last_injected_whisper_key = ""
        res_mood = await self._save_shard_mood(lanlan, shard)
        # 解除情绪 → 解除暂停；水位写失败纳入聚合向用户可见（1.2.2 审查轮 P2）
        res_pause = await self._maybe_sync_proactive_pause()
        # 手动解除也要让模型知道状态已清（工具路径有 note，UI 路径没有）
        self.push_message(
            visibility=[],
            ai_behavior="read",
            parts=[
                {
                    "type": "text",
                    "text": (
                        "[心情记录] 用户结束了刚才的情绪工具状态（内部提示，不要复述）。"
                        "这不是你自主决定和好的记录，也不代表你已经释怀。"
                        "你的感受、语气与接下来怎样回应仍由你自己决定。"
                    ),
                }
            ],
            source=self.plugin_id,
            target_lanlan=lanlan,
            coalesce_key=f"{self.plugin_id}.mood_instruction",
            metadata={"message_type": f"{self.plugin_id}.mood_instruction", "action": "lifted"},
        )
        persist_err = self._persist_error(res_mood, res_pause)
        if persist_err is not None:
            return persist_err
        return Ok({"cleared": True, "previous_action": previous, "lanlan": lanlan})

    @plugin_entry(
        id="set_mood",
        name=tr("entries.set_mood.name", default="触发情绪动作"),
        description=tr(
            "entries.set_mood.description",
            default=(
                "按明确要求让她进入某种情绪状态（冷战沉默/已读不回/敷衍应付/情绪风暴/想要被安抚/"
                "心有涟漪/暖流涌动/满潮欢喜）。"
                "仅在用户明确说“让她生气/冷战/爆发/求安慰/有点小情绪/撒娇/开心”等时使用；"
                "日常相处中她的情绪应由自己在对话里自主决定，不要替她做主。"
            ),
        ),
        input_schema={
            "type": "object",
            "properties": {
                "action": {
                    "type": "string",
                    "enum": [
                        "ebb_tide",
                        "sea_fog",
                        "shallow_reef",
                        "storm_surge",
                        "seek_harbor",
                        "ripple",
                        "warm_current",
                        "spring_tide",
                    ],
                    "description": (
                        "ebb_tide 冷战沉默 / sea_fog 已读不回 / shallow_reef 敷衍应付 / "
                        "storm_surge 情绪风暴 / seek_harbor 想要被安抚 / ripple 心有涟漪 / "
                        "warm_current 暖流涌动 / spring_tide 满潮欢喜"
                    ),
                },
                "minutes": {"type": "integer", "description": "限时动作的持续分钟数（求安抚不限时），不填用默认值"},
                "reason": {"type": "string", "description": "触发原因（只给她自己看）"},
            },
            "required": ["action"],
        },
    )
    async def set_mood(self, action: str = "", minutes: int | None = None, reason: str = "", **kwargs: Any):
        """用户/Agent 显式触发情绪动作（与 lift_mood 对称的手动入口）。

        背景：用户在对话里说"对她用情绪风暴"时，宿主 Agent 会把它当任务
        路由到插件入口；若只有 get_status 等查询入口，会被错误选中、
        得到"任务完成汇报"式的突兀回复。提供本入口让路由有正确落点。
        归因角色：_ctx.lanlan_name（若有）→ 当前角色。
        """
        lanlan = await self._attribution_lanlan(kwargs)
        shard = await self._ensure_shard(lanlan)
        if not self._mood_enabled(shard):
            return Err(SdkError("mood_system_disabled"))
        action = str(action or "").strip()
        if action not in (*_TIMED_ACTIONS, "seek_harbor"):
            self.logger.warning("unknown mood action: {}", repr(action))
            return Err(SdkError("unknown_mood_action"))
        res = await self._apply_mood_action(
            action=action,
            minutes=int(minutes) if minutes else None,
            reason=str(reason or "")[:200] or "手动触发",
            timed=action in _TIMED_ACTIONS,
            lanlan=lanlan,
            origin="user",  # 主人明确要求的演示，评价里与她的自主情绪区分开
        )
        if isinstance(res, Err):
            return res
        return Ok({**res.value, "note": "mood_applied"})

    # ---- 调试入口（原 mixins/debug_entries.py，1.5.0 随停用搬来）----
    # 接回时把下面两条登记项放回 DebugEntriesMixin._DEBUG_ENTRIES，并补导入 time。
    _PARKED_DEBUG_ENTRIES = (
        (
            "debug_set_mood",
            "调试：直接设置情绪动作",
            "直接设置指定情绪动作，可选把开始时间拨到 N 分钟前，用于快速验证兜底/到期解除。",
            {
                "type": "object",
                "properties": {
                    "action": {
                        "type": "string",
                        "enum": [
                            "ebb_tide", "sea_fog", "shallow_reef", "storm_surge", "seek_harbor",
                            "ripple", "warm_current", "spring_tide",
                        ],
                    },
                    "minutes_ago": {"type": "integer", "description": "把开始时间拨到多少分钟前（默认 0）"},
                    "duration_minutes": {"type": "integer", "description": "限时动作的时长（分钟），不填用默认值"},
                    **_DEBUG_LANLAN_PROP,
                },
                "required": ["action"],
            },
        ),
        (
            "debug_expire_mood",
            "调试：立即让当前限时情绪到期",
            "把当前限时情绪动作的到期时间拨到过去，下一趟监督循环结束工具记录并同步内部 read 提醒，不发起回复。",
            {"type": "object", "properties": dict(_DEBUG_LANLAN_PROP)},
        ),
    )

    async def _debug_set_mood(
        self,
        action: str = "",
        minutes_ago: int = 0,
        duration_minutes: int = 0,
        lanlan: str = "",
        **_: Any,
    ):
        name, shard = await self._debug_target_shard(lanlan)
        action = str(action or "").strip()
        if action not in (*_TIMED_ACTIONS, "seek_harbor"):
            return Err(SdkError(f"unknown mood action: {action!r}"))
        timed = action in _TIMED_ACTIONS
        await self._apply_mood_action(
            action=action,
            minutes=int(duration_minutes) if duration_minutes else None,
            reason="调试设定",
            timed=timed,
            lanlan=name,
            origin="user",
        )
        minutes_ago = max(0, int(minutes_ago or 0))
        if minutes_ago:
            shift = minutes_ago * 60.0
            shard.mood.started_at -= shift
            if timed and shard.mood.expires_at > 0:
                shard.mood.expires_at -= shift
            await self._save_shard_mood(name, shard)
        remaining = ""
        if timed and shard.mood.expires_at > 0:
            seconds = shard.mood.expires_at - time.time()
            remaining = (
                f"将在 {max(0, int(seconds))} 秒后记录到期（只同步内部 read 提醒）"
                if seconds > 0 else "记录已到期，下一趟监督循环结束记录，不发起回复"
            )
        elif action == "seek_harbor":
            limit = _cfg_int(self._mood_cfg, "open_action_timeout_minutes", 20, lo=0, hi=1440)
            remaining = f"兜底阈值 {limit} 分钟；把 minutes_ago 调到超过阈值即可验证自动解除"
        return Ok({
            "action": action,
            "lanlan": name,
            "started_at": shard.mood.started_at,
            "expires_at": shard.mood.expires_at,
            "note": remaining,
        })

    async def _debug_expire_mood(self, lanlan: str = "", **_: Any):
        name, shard = await self._debug_target_shard(lanlan)
        state = shard.mood
        if state.action not in _TIMED_ACTIONS or not state.is_active():
            return Ok({"forced": False, "note": "当前没有生效的限时情绪动作。"})
        state.expires_at = time.time() - 1
        await self._save_shard_mood(name, shard)
        return Ok({
            "forced": True,
            "action": state.action,
            "lanlan": name,
            "note": "已把到期时间拨到过去；下一趟监督循环结束记录并同步内部 read 提醒，不发起回复。",
        })
