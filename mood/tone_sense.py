"""【已停用 · 独立模块】语气感知（emotion_sense）：回复完成后的互动情绪分析。

1.5.0 起随情绪系统一起停用：本模块**不被任何运行代码导入**。
它分析她的回复与用户消息的语气，喂进连续心情、按筛选/校正两种模式递提醒，
离开情绪系统就没有用途，所以和 ``mood/actions.py`` 一起搁置。
共用的"读取最近一轮对话"与宿主 core_config 读取留在
``services/recent_turns.py``（碎片与日记仍在用）。接回步骤见 ``mood/__init__.py``。

原服务（``services/emotion_sense.py`` 的 EmotionSenseService）的三条硬约束照旧：
回调延迟解析、配置每次经 cfg_getter() 现读、``import time`` 后调 ``time.time()``。
"""

from __future__ import annotations

import asyncio
import random
import time
from collections.abc import Awaitable, Callable
from typing import Any

from plugin.sdk.plugin import Ok, Result

from ..core.state import (
    _AGENT_TIER_SLOT,
    _HOST_LLM_TIMEOUT_FRAGMENT_SEC,
    _POSITIVE_ACTIONS,
    _PROACTIVE_PAUSE_ACTIONS,
    _TONE_AFFECT_MIN_CONFIDENCE,
    _TONE_COLD_LABELS,
    _TONE_DIRECT_PROMPT,
    _TONE_SCREEN_NUDGE_SEC,
    _TONE_WARM_LABELS,
    _LanlanShard,
    tier_budget_spend,
)
from ..services.tone_slot import _parse_tone_result
from .affect import _feed_tone_affect, normalize_tone_signal

# 停用期的调试登记项引用（与 DebugEntriesMixin._DEBUG_LANLAN_PROP 同值）
_DEBUG_LANLAN_PROP = {
    "lanlan": {"type": "string", "description": "目标角色名（缺省 = 宿主当前角色）"},
}

JsonObject = dict[str, Any]


class ToneSenseService:
    """语气感知服务（已停用）。构造参数全部是主类能力的延迟解析回调。"""

    def __init__(
        self,
        *,
        http: Callable[..., Awaitable[Any]],
        api_base: Callable[[], str],
        push: Callable[..., Any],
        cfg_getter: Callable[[], JsonObject],
        mood_enabled: Callable[..., bool],
        save_mood: Callable[..., Awaitable[Any]],
        feed_affect: Callable[..., None],
        core_config_loader: Callable[[], JsonObject],
        resolve_slot: Callable[..., JsonObject | None],
        post_chat: Callable[..., str | None],
        parse_result: Callable[..., tuple[str, float] | None],
        poll_recent: Callable[..., Awaitable[Any]],
        analyze_tone: Callable[..., Awaitable[Any]],
        correction_check: Callable[..., bool],
        screen_check: Callable[..., bool],
        plugin_id: Callable[[], str],
        logger: Callable[[], Any],
        cap_enabled: Callable[..., bool] | None = None,
        gateway_tone: Callable[..., Awaitable[Any]] | None = None,
    ) -> None:
        self._http = http
        self._gateway_tone = gateway_tone
        self._api_base = api_base
        self._push = push
        self._cfg_getter = cfg_getter
        self._mood_enabled = mood_enabled
        self._save_mood = save_mood
        self._feed_affect = feed_affect
        self._core_config_loader = core_config_loader
        self._resolve_slot = resolve_slot
        self._post_chat = post_chat
        self._parse_result = parse_result
        self._poll_recent = poll_recent
        self._analyze_tone = analyze_tone
        self._correction_check = correction_check
        self._screen_check = screen_check
        self._plugin_id = plugin_id
        self._logger = logger
        self._cap_enabled = cap_enabled
        self._csrf_token: str | None = None
        self._last_tone_error_logged = -1000.0
        self._last_csrf_error_logged = -1000.0

    # ---- 配置读取（每次经 cfg_getter() 现读，兼容配置整体替换）----

    def _tone_float_cfg(self, key: str, default: float) -> float:
        try:
            return float(self._cfg_getter().get(key, default))
        except (TypeError, ValueError):
            return default

    def _tone_int_cfg(self, key: str, default: int) -> int:
        try:
            return max(1, int(self._cfg_getter().get(key, default)))
        except (TypeError, ValueError):
            return default

    # ---- 开关与生效阈值 ----

    def _emotion_sense_enabled(self, shard: _LanlanShard | None = None) -> bool:
        # 1.2.7 能力中心：tone_sense 闸统一经主类判定（总开关 ∧ 情绪引擎 ∧
        # [emotion_sense].enabled ∧ 用户否决）；无回调时保持旧公式
        if self._cap_enabled is not None:
            return bool(self._cap_enabled("tone_sense", shard=shard))
        return bool(self._mood_enabled(shard) and self._cfg_getter().get("enabled", True))

    def _effective_tone_threshold(self, shard: _LanlanShard) -> float:
        """筛选模式的置信度阈值。

        1.5.0 起周期功能已移除，原"阶段灵敏度"（潮汐期/回升期/活跃期阈值下移）随之取消。
        """
        return self._tone_float_cfg("confidence_threshold", 0.6)

    # ---- HTTP 分析通道：CSRF token / 宿主情感槽 / core_config 加载 / 槽位直连 ----

    async def _get_csrf_token(self) -> str | None:
        """宿主 CSRF token = GET /health 的 instance_id（本机回环设计如此）；缓存复用。"""
        if self._csrf_token:
            return self._csrf_token
        payload = await self._http("GET", "/health")
        token = str(payload.get("instance_id") or "") if isinstance(payload, dict) else ""
        if token:
            self._csrf_token = token
            return token
        now_mono = time.monotonic()
        if now_mono - self._last_csrf_error_logged > 300:
            self._last_csrf_error_logged = now_mono
            self._logger().warning(
                "emotion sense: GET /health 未拿到 instance_id（CSRF token），语气分析暂停 (throttled 5min)"
            )
        return None

    async def _analyze_turn_tone(self, text: str, lanlan: str) -> tuple[str, float] | None:
        """分析文本情绪，返回 (label, confidence)；失败/降级返回 None。

        [emotion_sense].slot 为空或 "emotion"（默认）→ 走宿主 /api/emotion/analysis
        （宿主情感模型槽）；选其他文本槽位 → 读宿主本地 core_config.json 解析
        该槽位的 model/base_url/api_key 直连其端点（见 _analyze_turn_tone_direct）。
        宿主未配模型时端点返回 200+error 字段——检测到即休眠（节流 warning），不当异常处理。
        请求体只带 text、不带 lanlan_name：纯静默分析，不触发宿主把结果推给前端
        改头像表情的副作用（本插件只收集情绪信号，不接管表情）。
        """
        slot = str(self._cfg_getter().get("slot") or "").strip()
        if slot == "gateway":
            if self._gateway_tone is None:
                return None
            raw = await self._gateway_tone(text, lanlan)
            return self._parse_result(raw) if raw else None
        if slot and slot != "emotion":
            return await self._analyze_turn_tone_direct(text, slot)
        token = await self._get_csrf_token()
        if not token:
            return None
        # 不带 lanlan_name：避免宿主把分析结果推给前端更新头像表情（副作用）
        body: JsonObject = {"text": text}
        # Origin 跟着实际请求 base 走（不写死端口）：自定义 MAIN_SERVER_PORT 下仍与
        # 宿主 allowed_origins 里的 request.base_url 逐项相等，不依赖 hostname 降级分支
        headers = {"X-CSRF-Token": token, "Origin": self._api_base()}
        payload = await self._http("POST", "/api/emotion/analysis", body, headers=headers)
        if not isinstance(payload, dict):
            # 403 等失败：token 可能失效，清缓存下趟重取
            self._csrf_token = None
            return None
        if payload.get("error"):
            now_mono = time.monotonic()
            if now_mono - self._last_tone_error_logged > 300:
                self._last_tone_error_logged = now_mono
                self._logger().warning(
                    "emotion sense dormant: analysis endpoint error: {}", payload.get("error")
                )
            return None
        return normalize_tone_signal(payload.get("emotion"), payload.get("confidence"))

    async def _analyze_turn_tone_direct(self, text: str, slot: str) -> tuple[str, float] | None:
        """直连所选槽位的端点做五分类分析；解析不出可用端点/请求失败/回复坏 → None 静默降级。"""
        resolved = self._resolve_slot(await asyncio.to_thread(self._core_config_loader), slot)
        if resolved is None:
            self._logger().debug("tone slot {} unresolved in host core_config, skip analysis", slot)
            return None
        raw = await asyncio.to_thread(
            self._post_chat,
            resolved["base_url"], resolved["api_key"], resolved["model"],
            _TONE_DIRECT_PROMPT + text,
        )
        if not raw:
            return None
        return self._parse_result(raw)

    async def _maybe_tone_sense(self, lanlan: str, shard: _LanlanShard) -> bool:
        """语气感知主入口（tick 驱动，只对当前角色 shard）：门控链 → 分析 → 分模式判定。"""
        if not self._emotion_sense_enabled(shard):
            return False
        now = time.time()
        min_interval = self._tone_int_cfg("min_interval_sec", 20)
        if now - shard.last_tone_analysis_ts < min_interval:
            # 间隔节流前移到 poll 之前：空闲期不再每 tick 白拉一次 HTTP；
            # 不推进水位（也尚未拉取），这轮留给节流过后再分析。
            # 基线尚未建立时 last_tone_analysis_ts 恒为 0.0，门控必然放行，首趟不受影响
            return False
        turn = await self._poll_recent(shard, lanlan=lanlan, advance=False)
        if turn is None:
            return False
        user_text, her_text = turn
        # 门控后的水位推进一律复用本次 poll 算出的 marker（存于 shard.last_recent_marker），
        # 不再发起第二次 HTTP；与原先"再 poll 一次推进"语义等价
        mood_active = self._mood_enabled(shard) and shard.mood.is_active()
        if not mood_active:
            # 筛选模式的概率抽查（校正模式不受此限：生效期间量小且不能漏关键轮）
            rate = min(1.0, max(0.0, self._tone_float_cfg("check_rate", 1.0)))
            if rate < 1.0 and random.random() >= rate:
                shard.last_turn_marker = shard.last_recent_marker  # 抽样跳过：推进水位，这轮不查
                return False
            if rate <= 0.0:
                shard.last_turn_marker = shard.last_recent_marker
                return False
        shard.last_turn_marker = shard.last_recent_marker  # 门控全过：推进水位
        shard.last_tone_analysis_ts = now
        # 她的回复单独分析（此前非校正模式把用户消息合并进同一段文本出单 label，
        # 用户侧没有独立权重，她的语气被误判时用户的话毫无制衡能力——0.6.8 拆开）
        result = await self._analyze_tone(her_text[:500], lanlan)
        if result is None:
            return False
        signal = normalize_tone_signal(*result)
        if signal is None:
            return False
        label, confidence = signal
        reliable = confidence >= _TONE_AFFECT_MIN_CONFIDENCE
        if reliable:
            # 先计低权重的互动氛围，再计角色自己的回复，避免上限裁切后用户侧反向拉低。
            if not mood_active:
                await self._maybe_feed_user_tone(lanlan, shard, user_text, now)
            self._feed_affect(shard, label, confidence, now=time.time())
            await self._save_mood(lanlan, shard)
            self._logger().info(
                "tone fed affect: lanlan={} label={} conf={:.2f} -> valence={:.2f} arousal={:.2f}",
                lanlan, label, confidence, shard.mood.valence, shard.mood.arousal,
            )
        if mood_active:
            return self._correction_check(lanlan, shard, label) if reliable else False
        # 阶段灵敏度仍只影响提醒；不能降低连续数值和校正趋势的可靠性门槛。
        return self._screen_check(lanlan, shard, label, confidence)

    async def _maybe_feed_user_tone(self, lanlan: str, shard: _LanlanShard, user_text: str, now: float) -> None:
        """用户侧情绪同向传导（低权重）：分析用户消息并按 [emotion_sense].user_affect_weight
        （默认 0.25）缩放步长喂入连续心情——互动氛围纳入考虑，但她的情绪表达绝对主导
        （她的回复权重 1.0）；配 0 关闭。只喂心情，不参与筛选/校正判定；
        校正模式不调用（校正只看她的表现，不该被用户侧稀释）。
        低置信度和中性用户消息不积分，写入时使用实际完成时间。
        """
        weight = max(0.0, min(1.0, self._tone_float_cfg("user_affect_weight", 0.25)))
        user_text = (user_text or "").strip()
        if weight <= 0.0 or not user_text:
            return
        result = await self._analyze_tone(user_text[:300], lanlan)
        if result is None:
            return  # 用户分析失败不影响随后合入角色主信号
        signal = normalize_tone_signal(*result)
        if signal is None:
            return
        label, confidence = signal
        if confidence < _TONE_AFFECT_MIN_CONFIDENCE or label == "neutral":
            return
        self._feed_affect(shard, label, confidence, now=time.time(), weight=weight)
        self._logger().info(
            "user tone fed affect: lanlan={} label={} conf={:.2f} w={:.2f} -> valence={:.2f} arousal={:.2f}",
            lanlan, label, confidence, weight, shard.mood.valence, shard.mood.arousal,
        )

    def _tone_correction_check(self, lanlan: str, shard: _LanlanShard, label: str) -> bool:
        """校正模式：label 入趋势窗口，攒满 window_turns 判定一次（多数派），判定后清空。"""
        shard.tone_window.append(label)
        window = self._tone_int_cfg("window_turns", 2)
        if len(shard.tone_window) < window:
            return False
        labels, shard.tone_window = shard.tone_window[-window:], []
        action = shard.mood.action
        warm = sum(1 for item in labels if item in _TONE_WARM_LABELS)
        cold = sum(1 for item in labels if item in _TONE_COLD_LABELS)
        majority = window // 2 + 1
        if action in _PROACTIVE_PAUSE_ACTIONS and warm >= majority:
            text = (
                "（语气观察）插件估计这几轮的语气偏暖，但温和表达不代表矛盾已经解决。"
                "你的真实感受和怎样回应由你自己判断。"
                "如果想更新工具记录，可以选择其他情绪工具或 mood_rising_tide；"
                "不需要为了匹配观察结果而和好，也无需先调用工具才允许改变语气。"
            )
        elif action in (*_POSITIVE_ACTIONS, "ripple", "rising_tide") and cold >= majority:
            text = (
                "（语气观察）插件估计这几轮的语气好像沉下来了，但这未必代表你的感受改变。"
                "如果你确实想更新记录，可以选择合适的情绪工具或 mood_drift_bottle；"
                "也可以保持当前选择，不必为了匹配观察结果而改变回应。"
            )
        else:
            return False
        self._push(
            visibility=[],
            ai_behavior="read",
            parts=[{"type": "text", "text": text}],
            source=self._plugin_id(),
            target_lanlan=lanlan,
            coalesce_key=f"{self._plugin_id()}.tone_correction",
            metadata={
                "message_type": f"{self._plugin_id()}.tone_correction",
                "during_action": action,
                "window": labels,
            },
        )
        self._logger().info("tone correction nudge pushed for {} (action={}, window={})", lanlan, action, labels)
        return True

    def _tone_screen_check(
        self, lanlan: str, shard: _LanlanShard, label: str, confidence: float
    ) -> bool:
        """筛选模式：互动情绪浓度超阈值（敏感期下移）→ 中性提醒，10 分钟节流。"""
        if confidence < self._effective_tone_threshold(shard):
            return False
        now = time.time()
        if now - shard.last_screen_nudge_ts < _TONE_SCREEN_NUDGE_SEC:
            return False
        if label in _TONE_COLD_LABELS:
            # 文案保持中性：只陈述"有波动"，不诱导具体动作——敏感期阈值下移
            # 不能变成负面工具的放大器
            text = (
                "（语气感知提醒）刚才那轮互动里情绪有些波动。如果此刻心里确实有感受，"
                "可以调用情绪动作（比如 mood_ripple 心有涟漪）或 mood_drift_bottle 把它记下来；"
                "觉得没什么就忽略这条，不用勉强。"
            )
        elif label == "happy":
            text = (
                "（语气感知提醒）刚才那轮互动气氛很好。如果你想留住这份开心，"
                "可以调用 mood_spring_tide / mood_warm_current 或 mood_drift_bottle 记下来；"
                "觉得没什么就忽略这条。"
            )
        else:
            return False
        shard.last_screen_nudge_ts = now
        self._push(
            visibility=[],
            ai_behavior="read",
            parts=[{"type": "text", "text": text}],
            source=self._plugin_id(),
            target_lanlan=lanlan,
            coalesce_key=f"{self._plugin_id()}.tone_screen",
            metadata={
                "message_type": f"{self._plugin_id()}.tone_screen",
                "emotion": label,
                "confidence": confidence,
            },
        )
        self._logger().info("tone screen nudge pushed for {} ({}@{:.2f})", lanlan, label, confidence)
        return True


class ToneSenseMixin:
    """语气感知在主类上的薄委托（已停用，不参与组合）。

    接回时：主类组合本 Mixin，并在 ``__init__`` 里构造 ``self._tone_sense = ToneSenseService(...)``
    （回调接线参考 1.4.8 的 EmotionSenseService 构造，改为 ``mood_enabled``/``cap_enabled``
    指向情绪引擎），tick 里在碎片捕获之前调用 ``_maybe_tone_sense``。
    """

    def _emotion_sense_enabled(self, shard: _LanlanShard | None = None) -> bool:
        return self._tone_sense._emotion_sense_enabled(shard)

    def _tone_float_cfg(self, key: str, default: float) -> float:
        return self._tone_sense._tone_float_cfg(key, default)

    def _tone_int_cfg(self, key: str, default: int) -> int:
        return self._tone_sense._tone_int_cfg(key, default)

    # CSRF token 缓存随服务持有；主类留 property 代理（tests 直读 p._csrf_token）
    @property
    def _csrf_token(self) -> str | None:
        return self._tone_sense._csrf_token

    @_csrf_token.setter
    def _csrf_token(self, value: str | None) -> None:
        self._tone_sense._csrf_token = value

    async def _get_csrf_token(self) -> str | None:
        """宿主 CSRF token = GET /health 的 instance_id（本机回环设计如此）；缓存复用。"""
        return await self._tone_sense._get_csrf_token()

    async def _analyze_turn_tone(self, text: str, lanlan: str) -> tuple[str, float] | None:
        """分析文本情绪，返回 (label, confidence)；失败/降级返回 None。

        [emotion_sense].slot 为空或 "emotion"（默认）→ 走宿主 /api/emotion/analysis
        （宿主情感模型槽）；选其他文本槽位 → 读宿主本地 core_config.json 解析
        该槽位的 model/base_url/api_key 直连其端点（见 _analyze_turn_tone_direct）。
        宿主未配模型时端点返回 200+error 字段——检测到即休眠（节流 warning），不当异常处理。
        请求体只带 text、不带 lanlan_name：纯静默分析，不触发宿主把结果推给前端
        改头像表情的副作用（本插件只收集情绪信号，不接管表情）。
        """
        return await self._tone_sense._analyze_turn_tone(text, lanlan)

    def _parse_tone_result(self, raw: str) -> tuple[str, float] | None:
        """解析直连模型的五分类 JSON 回复（容错与归一化逻辑在 tone_slot.py）。"""
        return _parse_tone_result(raw)

    async def _analyze_turn_tone_direct(self, text: str, slot: str) -> tuple[str, float] | None:
        """直连所选槽位的端点做五分类分析；解析不出可用端点/请求失败/回复坏 → None 静默降级。"""
        return await self._tone_sense._analyze_turn_tone_direct(text, slot)

    async def _gateway_tone_chat(self, text: str, lanlan: str) -> str | None:
        shard = await self._ensure_shard(lanlan)
        if self._agent_tier_gate(shard, _AGENT_TIER_SLOT, ignore_pace=True):
            return None
        # Tone shares the daily ceiling, but must not continually postpone the
        # fragment channel's five-minute pacing window.
        tier_budget_spend(shard.cycle, str(self._today_str()))
        await self._save_shard_cycle(lanlan, shard)
        from ..core.state import _TONE_DIRECT_PROMPT

        return await self._model_gateway.chat(
            "tone", _TONE_DIRECT_PROMPT + text,
            timeout_sec=_HOST_LLM_TIMEOUT_FRAGMENT_SEC,
            max_completion_tokens=160,
        )

    # 已迁入 emotion_sense.py（A5 服务化第 1 批），同名薄委托
    def _effective_tone_threshold(self, shard: _LanlanShard) -> float:
        """筛选模式的置信度阈值 × 阶段灵敏度：潮汐期/回升期/活跃期阈值下移（更激进）。

        这是"阶段×情绪"的机制层耦合形态：阶段不改触发概率，改筛选灵敏度。
        """
        return self._tone_sense._effective_tone_threshold(shard)

    def _feed_tone_affect(
        self, shard: _LanlanShard, label: str, confidence: float, now: float | None = None,
        weight: float = 1.0,
    ) -> None:
        """语气信号积分进连续心情（筛选/校正两种模式都喂；积分数学在 affect.py）。"""
        signal = normalize_tone_signal(label, confidence)
        if signal is None or signal[1] < _TONE_AFFECT_MIN_CONFIDENCE:
            return
        label, confidence = signal
        _feed_tone_affect(
            shard.mood, label, confidence, now=now,
            arousal_baseline=self._affect_arousal_baseline(), weight=weight,
        )
        # 我的日记素材：她的语气分布（weight<1 的用户侧传导不计——评价看
        # 的是"她的回复是什么语气"，不是用户的语气被如何传导）
        if weight >= 1.0:
            self._feed_review_tone(shard, label)
            # 相处统计：当日语气分布（热力图悬停/月报语气主色），同口径只记主路径
            self._feed_stats_tone(shard, label)

    async def _save_tone_sense_state(self, lanlan: str, shard: _LanlanShard) -> Result[None]:
        """语气感知收尾落盘（1.2.2 批次2）：mood 之外补刷 stats 与我的日记素材。

        _feed_tone_affect 把当日语气分布喂进 stats 与 review 素材（纯内存），
        过去"落盘随 mood 保存搭车"的说法是失真的——_save_shard_mood 只写 mood@
        一个 key，这批增量实际要等下一条用户消息（whisper）或 shutdown 才被
        冲刷。这里在语气分析收尾随 mood 一起即时补刷，消灭"内存有、盘上没有"
        的窗口。stats/review 写失败仅留 warning（_store_write）：感知是后台
        链路，不该变成会失败的入口；入口语义的 Err 传播见面板与情绪工具。
        """
        res = await self._save_shard_mood(lanlan, shard)
        await self._save_shard_stats(lanlan, shard)
        if self._review_enabled(shard) and (shard.review or shard.review_stats):
            await self._save_review_material(lanlan, shard)
        return res

    async def _maybe_tone_sense(self, lanlan: str, shard: _LanlanShard) -> bool:
        """语气感知主入口（tick 驱动，只对当前角色 shard）：门控链 → 分析 → 分模式判定。"""
        return await self._tone_sense._maybe_tone_sense(lanlan, shard)

    def _tone_correction_check(self, lanlan: str, shard: _LanlanShard, label: str) -> bool:
        """校正模式：label 入趋势窗口，攒满 window_turns 判定一次（多数派），判定后清空。"""
        return self._tone_sense._tone_correction_check(lanlan, shard, label)

    def _tone_screen_check(
        self, lanlan: str, shard: _LanlanShard, label: str, confidence: float
    ) -> bool:
        """筛选模式：互动情绪浓度超阈值（敏感期下移）→ 中性提醒，10 分钟节流。"""
        return self._tone_sense._tone_screen_check(lanlan, shard, label, confidence)

    # ---- 调试入口（原 mixins/debug_entries.py，1.5.0 随停用搬来）----
    _PARKED_DEBUG_ENTRIES = (
        (
            "debug_emotion_sense",
            "调试：立即分析最近一轮互动的语气",
            "绕过水位/概率/节流门控，立即对最近一轮回复做语气分析，返回 label/置信度/生效阈值/命中分支等全链路判定细节。",
            {"type": "object", "properties": dict(_DEBUG_LANLAN_PROP)},
        ),
    )

    async def _debug_emotion_sense(self, lanlan: str = "", **_: Any):
        """立即对最近一轮互动做语气分析（peek 不推进水位），返回全链路判定细节。"""
        name, shard = await self._debug_target_shard(lanlan)
        turn = await self._poll_recent_turns(shard, lanlan=name, peek=True)
        if turn is None:
            return Ok({"analyzed": False, "lanlan": name, "note": "recent.json 里没有可分析的回复。"})
        user_text, her_text = turn
        mood_active = self._mood_enabled(shard) and shard.mood.is_active()
        text = her_text[:500] if mood_active else f"用户：{user_text[:300]}\n她：{her_text[:500]}"
        result = await self._analyze_turn_tone(text, name)
        slot = str(self._emotion_sense_cfg.get("slot") or "").strip()
        payload: JsonObject = {
            "analyzed": result is not None,
            "lanlan": name,
            "mode": "correction" if mood_active else "screen",
            "mood_action": shard.mood.action if mood_active else "",
            "enabled": self._emotion_sense_enabled(shard),
            "check_rate": self._tone_float_cfg("check_rate", 1.0),
            "effective_threshold": self._effective_tone_threshold(shard),
            "tone_window": list(shard.tone_window),
            "her_reply_preview": her_text[:80],
            "slot": slot,
        }
        if slot and slot != "emotion":
            # 直连路径：回显解析出的 model/脱敏 base_url（只留协议+主机），永不输出 key
            resolved = self._resolve_tone_slot(await self._aload_core_config(), slot)
            if resolved is not None:
                from urllib.parse import urlparse

                host = urlparse(str(resolved["base_url"]))
                payload["resolved_model"] = resolved["model"]
                payload["resolved_base_url"] = (
                    f"{host.scheme}://{host.netloc}/…" if host.netloc else "（已配置）"
                )
            else:
                payload["resolved"] = None
        if result is not None:
            label, confidence = result
            payload["emotion"] = label
            payload["confidence"] = confidence
            payload["would_screen_nudge"] = (
                not mood_active
                and confidence >= self._effective_tone_threshold(shard)
                and (label in _TONE_COLD_LABELS or label == "happy")
            )
        else:
            payload["note"] = (
                "分析失败/降级：检查宿主情感模型配置（或 [emotion_sense].slot 所选槽位的"
                "端点可达性）、CSRF token 获取；详见插件日志。"
            )
        return Ok(payload)
