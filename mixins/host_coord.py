"""与宿主主动搭话的协调 + LLM 工具注册韧性 + 宿主 HTTP 直连胶水。

拆分自 __init__.py（方法逐字搬移，仅换文件与导入）；经 Mixin 组合回
ForeverCompanionPlugin——SDK 的 entry 发现遍历 type(self)，与定义文件无关。

与宿主主动搭话的协调——最小侵入原则：暂停/恢复只写 proactiveChatEnabled
这一个总开关字段（前端与引擎里所有主动搭话路径都是 总开关 && 子开关 的与门，
关总开关即完全静默），绝不触碰用户的任何子开关/间隔配置。
多角色后是引用计数：paused_by = 有生效情绪的角色集，非空暂停、
空则恢复；原值水位 prev 存 proactive_state（不再放 _MoodState）。
1.5.0 起情绪系统停用，paused_by 恒为空：只保留把旧版借走的开关还回去的恢复路径。
优先经 proactive_controller（官方协调入口），它未运行时直连宿主
HTTP API（proactive_controller 内部调用的同一批端点）。
"""

from __future__ import annotations

import asyncio
import time
import urllib.request
from typing import Any

from plugin.sdk.plugin import Err, Ok, Result

from ..core.state import _snapshot_proactive
from ..services import locks

JsonObject = dict[str, Any]

# 本机回环专用 opener：显式空代理表。默认 urlopen 会读系统代理（Windows 注册表 /
# HTTP(S)_PROXY），用户开着 Clash/v2rayN 且例外列表没含 127.0.0.1 时，访问宿主的
# 请求会被转给代理而静默失败（主动搭话暂停/恢复、工具巡检全断）。
# 只用于 127.0.0.1；直连远端服务商（tone_slot）仍走默认 opener，保留用户代理。
_LOOPBACK_OPENER = urllib.request.build_opener(urllib.request.ProxyHandler({}))


class HostCoordMixin:
    """宿主协调：主动搭话暂停/恢复（引用计数）、HTTP 直连、工具健康扫描重注册。"""

    # 主动搭话水位的串行锁最长等多久（秒）：持锁方最坏是"读开关 4s+兜底 3s、写开关 4s+兜底 3s"
    _PROACTIVE_LOCK_WAIT_SEC = 15.0
    # 停止时还开关的 HTTP 超时：宿主只给插件进程约 1 秒退出（PROCESS_SHUTDOWN_TIMEOUT）
    _SHUTDOWN_HTTP_TIMEOUT_SEC = 0.6

    def _proactive_api_base(self) -> str:
        # 首次解析后缓存到实例：宿主端口运行期不变，独立/测试环境每次调用都
        # 白构造一次 ImportError；config_change 时清缓存重解析。
        # 保持运行时延迟 import（不提顶层）：测试靠打桩 sys.modules 工作
        if self._proactive_api_base_cache is not None:
            return self._proactive_api_base_cache
        port = 48911
        try:
            from config import MAIN_SERVER_PORT

            port = int(MAIN_SERVER_PORT)
        except Exception:  # noqa: BLE001 - 缺省端口即可
            pass
        base = f"http://127.0.0.1:{port}"
        self._proactive_api_base_cache = base
        return base

    async def _proactive_http(
        self,
        method: str,
        path: str,
        body: JsonObject | None = None,
        headers: dict[str, str] | None = None,
        timeout: float = 4.0,
    ) -> JsonObject | None:
        """直连宿主 HTTP API（stdlib urllib，零外部依赖；to_thread 不阻塞事件循环）。

        返回解析后的 JSON dict；任何失败返回 None（调用方按 best-effort 处理）。
        """
        import json as _json

        url = f"{self._proactive_api_base()}{path}"
        data = _json.dumps(body).encode("utf-8") if body is not None else None
        req_headers = {"Content-Type": "application/json"}
        if headers:
            req_headers.update(headers)
        req = urllib.request.Request(
            url,
            data=data,
            method=method,
            headers=req_headers,
        )

        def _do() -> JsonObject:
            with _LOOPBACK_OPENER.open(req, timeout=timeout) as resp:
                payload = _json.loads(resp.read().decode("utf-8"))
                return payload if isinstance(payload, dict) else {}

        try:
            return await asyncio.to_thread(_do)
        except Exception as exc:  # noqa: BLE001 - best-effort
            self.logger.debug("proactive http {} {} failed: {}", method, path, exc)
            return None

    async def _tool_health_scan(self) -> tuple[bool, list[str]]:
        """返回 (main_server 是否可达, 缺失的本插件工具名列表)。

        注意 GET /api/tools 的实际返回结构是
        ``{"ok": true, "tools_by_role": {"<lanlan>": [{"name": ...}]}}``，
        工具列表嵌在 tools_by_role 下；平铺结构仅作兜底兼容。

        tool_registry 是 LLMSessionManager 的内存属性，main_server 重启即全丢
        （docs/plugins/tool-calling.md）；插件周期性校验在位情况，缺失则重新
        广播 LLM_TOOL_REGISTER IPC（宿主侧 replace 语义，重复注册幂等）。
        """
        llm_tools = getattr(self, "_llm_tools", None)
        if not isinstance(llm_tools, dict) or not llm_tools:
            return True, []
        payload = await self._proactive_http("GET", "/api/tools")
        if not isinstance(payload, dict):
            return False, []  # main_server 不可达：等下一趟再试，不盲重注册
        by_role = payload.get("tools_by_role")
        groups = by_role.values() if isinstance(by_role, dict) else payload.values()
        present: set[str] = set()
        for tools in groups:
            if isinstance(tools, list):
                for item in tools:
                    if isinstance(item, dict) and item.get("name"):
                        present.add(str(item["name"]))
        return True, [name for name in llm_tools if name not in present]

    def _reemit_missing_tools(self, missing: list[str]) -> None:
        llm_tools = getattr(self, "_llm_tools", None)
        notify = getattr(self, "_notify_llm_tool_registered", None)
        if not isinstance(llm_tools, dict) or not callable(notify):
            return
        # 能力中心（1.2.7）：被高级选项故意摘除的工具不在重挂范围——它们在
        # 宿主侧本就该缺席，巡检若补挂会把[关闭即隐]每 5 分钟抵消一次
        hidden = getattr(self, "_cap_hidden_tools", None) or set()
        for name in missing:
            if name in hidden:
                continue
            meta = llm_tools.get(name)
            if meta is None:
                continue
            try:
                notify(meta)
            except Exception as exc:  # noqa: BLE001 - 单工具失败不影响其余
                self.logger.debug("re-emit tool register failed for {}: {}", name, exc)

    async def _ensure_tools_registered(self) -> None:
        if time.time() - self._last_tool_health_ts < 300:
            return
        self._last_tool_health_ts = time.time()
        # 情绪系统关闭时工具调用会被拒绝，但仍在位即可，无需校验在位性之外的动作
        reachable, missing = await self._tool_health_scan()
        if not reachable or not missing:
            return
        self._reemit_missing_tools(missing)
        self.logger.info("re-registered {} missing llm tools: {}", len(missing), ", ".join(missing))

    async def _proactive_get_master(self) -> bool | None:
        """读总开关 proactiveChatEnabled 当前值；读取失败返回 None。"""
        payload = await self._proactive_http("GET", "/api/proactive/settings")
        settings = payload.get("settings") if isinstance(payload, dict) else None
        if isinstance(settings, dict) and "proactiveChatEnabled" in settings:
            return bool(settings["proactiveChatEnabled"])
        # HTTP 失败时尝试官方协调入口兜底
        state_res = await self.plugins.call_entry_json("proactive_controller:get_state", timeout=3.0)
        if isinstance(state_res, Ok) and isinstance(state_res.value, dict):
            settings = state_res.value.get("settings")
            if isinstance(settings, dict) and "proactiveChatEnabled" in settings:
                return bool(settings["proactiveChatEnabled"])
        return None

    async def _proactive_set_master(self, enabled: bool) -> bool:
        """只写总开关一个字段；任何子开关/间隔都不碰。HTTP 优先。

        注意：该端点的请求体要求字段平铺在顶层
        （``{"proactiveChatEnabled": false}``），不是嵌套在 "settings" 下。
        """
        patch = {"proactiveChatEnabled": bool(enabled)}
        payload = await self._proactive_http("POST", "/api/proactive/settings", patch)
        if payload is not None and payload.get("success") is not False:
            return True
        res = await self.plugins.call_entry(
            "proactive_controller:set_settings",
            {"settings": patch},
            timeout=3.0,
        )
        return isinstance(res, Ok)

    async def _persist_proactive_state(self) -> Result[None]:
        """水位落盘唯一出口（1.2.2 审查轮 P2）：脏检查 + 失败留脏待重试。

        水位只在水面以下起作用（断电/强杀后恢复总开关原值），丢了就是
        "总开关卡在关闭态没人恢复"这种用户无从排查的事故——所以写入结果
        一律回传调用方聚合上报；成功后才同步快照，失败时快照不动，
        监督循环每趟的收尾重试（_maybe_sync_proactive_pause）会补写，
        直到落稳。快照比对让"没变化"的调用零成本。
        """
        current = _snapshot_proactive(self._proactive_state)
        if current == self._proactive_persisted:
            return Ok(None)
        res = await self._save_proactive_state()
        if not isinstance(res, Err):
            self._proactive_persisted = current
        return res

    async def _pause_host_proactive(self) -> Result | None:
        """任一角色情绪动作开始时临时关闭主动搭话总开关（引用计数见 _maybe_sync_proactive_pause）。

        只记录总开关的原值：恢复时原样写回——原本开着就恢复开，
        原本关着就保持关。不套任何预设，不动任何子设置。

        顺序是 1.2.2 审查轮 P2 的要点：**水位先落盘，才准翻开关**。
        旧顺序（先翻开关后存水位且丢弃结果）在"水位真失败 + 随即强杀"时
        留下"总开关已关 + 盘上无水位"的死局：重启后读到 master=False、
        prev=None，被当成"用户本来就没开"，冷战解除也不再替他恢复。
        水位写失败时本方法放弃翻转并回传 Err（情绪动作入口据此向用户
        报错），下一趟监督自动重来——此刻开关原封未动，不存在无据可查的关闭。
        返回 None = 本次未发生水位写（已在暂停中 / master 读不到待下趟）。
        """
        if self._proactive_state.get("prev") is not None:
            return None  # 已在暂停中，避免覆盖原始值
        master = await self._proactive_get_master()
        if master is None:
            self.logger.debug("proactive master unreadable; will retry next tick")
            return None
        if self._proactive_state.get("prev") is not None:
            return None  # 读开关期间已有人记下原值（调用方本应持 _proactive_lock，这里再兜一次）
        if not master:
            # 本来就没开：无需暂停，也不必在结束后替用户打开。
            # False 水位本身就是"这是用户自己的选择"的凭据，同样先写后认
            self._proactive_state["prev"] = {"master": False}
            res = await self._persist_proactive_state()
            if isinstance(res, Err):
                # 凭据没存住：撤销内存标记，下趟监督重读重记（不落错误的水位快照）
                self._proactive_state["prev"] = None
                return res
            self.logger.info("proactive already off; nothing to pause")
            return None
        self._proactive_state["prev"] = {"master": True}
        res = await self._persist_proactive_state()
        if isinstance(res, Err):
            # 水位没落盘就绝不翻开关：撤销标记等下趟重试（总开关原封未动）
            self._proactive_state["prev"] = None
            self.logger.warning("pause host proactive aborted: watermark persist failed")
            return res
        if not await self._proactive_set_master(False):
            # 开关没关掉但水位已落：内存保留 prev 标记，监督循环的
            # _reassert_proactive_off 会代偿重试翻转；重启场景下盘上水位
            # 配合 paused_by 自愈逻辑同样能接上（多写一次 False→True 恢复无害）
            self.logger.warning("pause host proactive failed (both paths); retry next tick")
            return None
        self.logger.info("host proactive master switched off for active mood action")
        return None

    async def _resume_host_proactive(self) -> Result | None:
        """所有角色的情绪动作都解除后，把总开关恢复为进入前的原值。

        与暂停侧对称（1.2.2 审查轮 P2）：**开关先恢复，再清水位**——
        恢复失败时保留水位下趟重试；恢复成功而清除失败时，重启读到
        "暂停中"水位会再恢复一次（幂等）+ 补清，不会出现反向死局。
        """
        prev = self._proactive_state.get("prev")
        if not prev:
            # 内存无水位（如清除写失败后的后续趟）：仍走脏检查出口补清盘上残留
            return await self._persist_proactive_state()
        was_on = bool(prev.get("master"))
        if was_on:
            if not await self._proactive_set_master(True):
                self.logger.warning("restore proactive master on failed; watermark kept for retry")
                return None
            self.logger.info("host proactive master restored to on")
        else:
            # 原本就是关着的：什么都不做，只把"用户自己的选择"这条凭据收走
            self.logger.info("proactive was off before; keep it off")
        self._proactive_state["prev"] = None
        return await self._persist_proactive_state()

    async def _reassert_proactive_off(self) -> None:
        """情绪期内周期加固：若服务端总开关被外部（如前端陈旧的 60s 周期
        同步）写回 true，则重新关掉。不动水位，幂等。与暂停/恢复同一把锁：
        否则恢复刚写回 true，这里读到 true 又把它关掉，水位却已清空，再没人打开。"""
        if self._shutting_down or self._proactive_state.get("prev") is None:
            return
        if not await locks.acquire(self._proactive_lock, self._PROACTIVE_LOCK_WAIT_SEC):
            return
        try:
            if self._shutting_down or self._proactive_state.get("prev") is None:
                return
            master = await self._proactive_get_master()
            if master is True and self._proactive_state.get("prev") is not None:
                if await self._proactive_set_master(False):
                    self.logger.info("proactive master drifted back on during silence; re-asserted off")
            elif master is None:
                self.logger.debug("proactive master unreadable during re-assert")
        finally:
            self._proactive_lock.release()

    async def _supervise_once(self) -> None:
        """统一监督步骤（幂等），遍历所有已载入 shard。

        必须同步 await：插件子进程对每次操作使用临时事件循环
        （host.py: asyncio.run per op），后台任务/常驻循环在操作结束后
        随循环一起销毁。因此监督由每个入口调用驱动——面板轮询、
        模型工具调用、入口触发都会推进。不受总开关拦截：旧版借走的
        主动搭话开关任何状态下都要能还回去。
        驱动源：SDK 定时器（每 10s）+ 各入口调用。非阻塞线程锁串行化。

        1.5.0 起情绪系统停用（见 ``mood/``），这里只剩：不可信载入的自愈、
        个人日记邀请、主动搭话开关对账（不再有角色触发暂停，所以只会走恢复分支，
        把升级前被情绪动作借走的开关还给用户）。
        """
        if self._shutting_down:
            return  # 停止中：开关已还给用户，不能再被这一趟改动
        if not self._state_trusted and not self._retrusting and self._store_ready:
            await self._retrust_state()
        if not self._supervise_lock.acquire(blocking=False):
            return
        try:
            for lanlan, shard in list(self._shards.items()):
                if not shard.loaded:
                    continue
                await self._maybe_journal_invite(lanlan, shard)
            await self._maybe_sync_proactive_pause()
            if self._proactive_state.get("prev") is not None:
                await self._reassert_proactive_off()
        except Exception as exc:  # noqa: BLE001 - 监督失败不拖垮宿主入口
            self.logger.warning("supervise pass failed: {}", exc)
        finally:
            self._supervise_lock.release()

    def _mood_active_lanlans(self) -> list[str]:
        """需要暂停主动搭话的角色集。情绪系统停用后恒为空（接回时由 mood/ 覆盖）。"""
        return []

    async def _maybe_sync_proactive_pause(self) -> Result | None:
        """引用计数同步（同步 await，见 _supervise_once 注释）。

        paused_by = 当前有生效情绪的角色集（现算而非增量维护，崩溃重启后
        也能从 shard 状态自愈）；非空且未暂停→暂停，空且暂停中→恢复。

        返回本次同步涉及的水位写 Err（None = 无失败）：用户可见入口据此
        聚合上报（_apply_mood_action / lift_mood / reset_all）；后台路径
        （监督循环）丢弃返回值也无妨——失败已留脏，收尾的脏检查重试每趟
        （10s）补写，直到落稳。

        调用方横跨三条线程（情绪工具/面板入口在命令循环，监督在 tide_tick 线程），
        全部经 _proactive_lock 串行：两路交错时，后读开关的一方会读到前一方刚写的
        False，把它当成"用户原本就关着"记进水位，解除后就再也不替用户打开了。
        拿不到锁（另一路正在连发宿主 HTTP）本趟跳过，监督循环 10 秒后再对一次表。
        """
        if self._shutting_down:
            return None
        if not await locks.acquire(self._proactive_lock, self._PROACTIVE_LOCK_WAIT_SEC):
            self.logger.debug("proactive sync skipped: another caller holds the lock")
            return None
        try:
            if self._shutting_down:
                return None
            paused_by = self._mood_active_lanlans()
            res: Result | None = None
            if paused_by and self._proactive_state.get("prev") is None:
                res = await self._pause_host_proactive()
            elif not paused_by and self._proactive_state.get("prev") is not None:
                res = await self._resume_host_proactive()
            if paused_by != list(self._proactive_state.get("paused_by") or []):
                self._proactive_state["paused_by"] = paused_by
            res2 = await self._persist_proactive_state()
            return self._persist_error(res, res2)
        finally:
            self._proactive_lock.release()

    async def _begin_shutdown(self) -> None:
        """停止的第一步（由数据闸在 shutdown 进门前调用，与闸是否放行无关）。

        先立 _shutting_down：宿主停插件时只给定时器发停止信号、不等线程退出，正在跑的
        一趟 tick 还会走到监督循环，不挡住的话会在下面还完开关后又把它关掉。
        """
        self._shutting_down = True
        await self._restore_proactive_on_shutdown()

    async def _restore_proactive_on_shutdown(self) -> None:
        """插件停止前把被借走的主动搭话总开关还给用户。

        暂停借的是宿主的全局开关：插件被停用/卸载、或启动卡在备份恢复阻塞里时，再没有
        谁会替用户打开它。宿主只给插件进程约 1 秒退出，所以只发一次短超时 HTTP、不走
        proactive_controller 兜底；没还上就保留水位，下次启动由监督循环照常对账。
        重启场景（切角色卡等）下次启动若情绪仍生效，监督循环会重新暂停。
        """
        prev = self._proactive_state.get("prev")
        if not prev or not prev.get("master"):
            return  # 没在暂停中，或用户原本就关着：都不该替他打开
        held = await locks.acquire(self._proactive_lock, 0.2)
        try:
            payload = await self._proactive_http(
                "POST", "/api/proactive/settings", {"proactiveChatEnabled": True},
                timeout=self._SHUTDOWN_HTTP_TIMEOUT_SEC,
            )
            if payload is None or payload.get("success") is False:
                self.logger.warning("could not restore proactive chat on shutdown; next start reconciles it")
                return
            self._proactive_state["prev"] = None
            self.logger.info("host proactive master restored on shutdown")
        finally:
            if held:
                self._proactive_lock.release()
