"""读取最近一轮对话 + 宿主 core_config 读取（碎片提取、日记成文共用）。

1.5.0 从原 ``services/emotion_sense.py``（语气感知服务）拆出：语气分析部分随情绪系统
一起停用、搬到 ``mood/tone_sense.py``；这里只留仍在运行的两块基建，逻辑一字未改。

硬约束（同原服务）：
1. 实例级 monkeypatch 兼容：主类能力经"调用时现取"的延迟解析回调注入，
   禁止构造期捕获 BoundMethod 快照；
2. time 猴补丁兼容：必须 ``import time`` 后调 ``time.monotonic()``，
   不得 ``from time import ...``。
"""

from __future__ import annotations

import asyncio
import time
from collections.abc import Awaitable, Callable
from pathlib import Path
from typing import Any

from ..core.state import _CORE_CONFIG_CACHE_TTL, _LanlanShard

JsonObject = dict[str, Any]


class RecentTurnsService:
    """recent 记忆轮询（按角色水位 diff）与宿主 core_config.json 缓存读取。"""

    def __init__(
        self,
        *,
        http: Callable[..., Awaitable[Any]],
        core_config_loader: Callable[[], JsonObject],
        core_config_path: Callable[[], Path | None],
        logger: Callable[[], Any],
    ) -> None:
        self._http = http
        self._core_config_loader = core_config_loader
        self._core_config_path = core_config_path
        self._logger = logger
        # recent 记忆拉取失败的节流槽：哨兵 -1000.0 防 time.monotonic() 以 0 为纪元的平台
        self._last_recent_error_logged = -1000.0
        # 宿主 core_config.json 的内存缓存（直连槽位解析用）：(时间戳, 内容)
        self._core_config_cache: tuple[float, JsonObject] = (-1000.0, {})
        # 多轮列表缓存（「状态」分析取最近几轮用）：角色 → (响应指纹, 轮次列表)
        self._turn_list_cache: dict[str, tuple[str, list[tuple[str, str]]]] = {}

    def _load_core_config(self) -> JsonObject:
        """读宿主 core_config.json（含明文 key），5 秒内存缓存；文件缺失/JSON 坏 → {}。"""
        cached_ts, cached_cfg = self._core_config_cache
        now_mono = time.monotonic()
        if now_mono - cached_ts < _CORE_CONFIG_CACHE_TTL:
            return cached_cfg
        cfg: JsonObject = {}
        path = self._core_config_path()
        if path is not None and path.is_file():
            import json as _json

            try:
                raw = _json.loads(path.read_text(encoding="utf-8"))
                if isinstance(raw, dict):
                    cfg = raw
            except Exception as exc:  # noqa: BLE001 - 坏配置按"无配置"降级，不炸分析链路
                self._logger().debug("load host core_config.json failed: {}", exc)
        self._core_config_cache = (now_mono, cfg)
        return cfg

    async def _aload_core_config(self) -> JsonObject:
        """`_load_core_config` 的 async 对偶：阻塞读盘丢回线程池。

        经注入的 `core_config_loader` 现取（不快照），所以测试在主类实例上
        monkeypatch `_load_core_config` 的链路照旧生效。与主类同名同语义，
        两层各有一个 `a*` 版而不是内联 `to_thread`——对偶性是硬要求。
        """
        return await asyncio.to_thread(self._core_config_loader)

    @staticmethod
    def _pair_turns(content: Any) -> list[tuple[str, str]] | None:
        """把 recent 记忆内容组对成 [(用户消息, 她的回复)]；格式不对返回 None。"""
        if isinstance(content, str):
            import json as _json

            try:
                content = _json.loads(content)
            except (ValueError, TypeError):
                return None
        if not isinstance(content, list) or not content:
            return None
        turns: list[tuple[str, str]] = []
        last_user = ""
        for item in content:
            if not isinstance(item, dict):
                continue
            data = item.get("data") if isinstance(item.get("data"), dict) else item
            text = str(data.get("content") or "")
            if item.get("type") == "human":
                last_user = text
            elif item.get("type") == "ai" and text:
                turns.append((last_user, text))
        return turns

    async def _recent_turn_list(self, lanlan: str) -> list[tuple[str, str]] | None:
        """最近对话窗口里的全部轮次（同一个 recent_file 端点，不新增宿主访问方式）。

        给「状态」分析用：它按自己的水位取多轮，不碰碎片/日记那套单轮水位。
        指纹未变时复用上次组对结果。拉取失败返回 None。
        """
        from urllib.parse import quote as _urlquote

        payload = await self._http(
            "GET", f"/api/memory/recent_file?filename={_urlquote(f'recent_{lanlan}.json')}"
        )
        if not isinstance(payload, dict):
            return None
        fingerprint = str(payload.get("fingerprint") or "")
        cached = self._turn_list_cache.get(lanlan)
        if fingerprint and cached is not None and cached[0] == fingerprint:
            return list(cached[1])
        turns = self._pair_turns(payload.get("content"))
        if turns is None:
            return None
        if fingerprint:
            self._turn_list_cache[lanlan] = (fingerprint, turns)
        return list(turns)

    # ---- 主链路：recent.json 水位 diff → 门控 → 分析 → 筛选/校正判定 ----

    async def _poll_recent_turns(
        self, shard: _LanlanShard, *, lanlan: str, peek: bool = False, advance: bool = True
    ) -> tuple[str, str] | None:
        """diff 宿主 recent 记忆文件，返回最新一轮 (用户消息, 她的回复)；无新轮返回 None。

        端点 /api/memory/recent_file 的逻辑文件名必须是 recent_<角色名>.json
        （宿主 resolve_recent_file_path 的正则 ^recent_(.+)\\.json$，裸 recent.json
        会 400 静默失败——语气感知全断的实测根因），按 lanlan 定向到该角色的
        memory/<角色>/recent.json；角色名含非 ASCII 时 URL 编码。

        水位 = "轮数:末轮对话hash"（per-shard）：recent.json 是滚动窗口，
        条目数不变时旧条目会被新回复挤掉，用户与角色文本一起参与 hash 兜底。
        - peek=True：只读最新一轮，完全不动水位（调试入口用）；
        - advance=False：判定是否新轮但不推进水位（门控未过的轮留给下趟，
          间隔节流不该吞掉这轮分析机会；概率抽查跳过的轮才推进水位——
          抽样语义就是"这轮不查"）；
        - 首趟只建基线不分析历史（插件启动时不该对旧对话补分析）。

        性能：宿主响应带 fingerprint 时，指纹未变 = 内容未变，跳过 json 解析与
        组对遍历直接复用上趟结果（peek 同样安全：返回的本就是同一轮，无副作用）；
        每趟算出的 marker/末轮缓存在 shard 上（last_recent_marker/last_recent_turn），
        供 _maybe_tone_sense 门控过后直接推进水位，不必再发起第二次 HTTP。
        """
        from urllib.parse import quote as _urlquote

        payload = await self._http(
            "GET", f"/api/memory/recent_file?filename={_urlquote(f'recent_{lanlan}.json')}"
        )
        if not isinstance(payload, dict):
            now_mono = time.monotonic()
            if now_mono - self._last_recent_error_logged > 300:
                self._last_recent_error_logged = now_mono
                self._logger().warning(
                    "recent memory poll failed (throttled 5min): lanlan={} —— 端点不可达/文件名不合法/返回非 JSON，碎片与日记素材暂停",
                    lanlan,
                )
            return None
        fingerprint = str(payload.get("fingerprint") or "")
        if fingerprint and fingerprint == shard.last_recent_fingerprint and shard.last_recent_turn is not None:
            # 指纹未变：跳过解析，复用上趟算出的 marker 与末轮，走同一套水位判定
            marker = shard.last_recent_marker
            latest = shard.last_recent_turn
        else:
            content = payload.get("content")
            if isinstance(content, str):
                # 部分版本 content 是 JSON 字符串而非已解析的 list
                import json as _json

                try:
                    content = _json.loads(content)
                except (ValueError, TypeError):
                    return None
            if not isinstance(content, list) or not content:
                return None
            turns: list[tuple[str, str]] = []
            last_user = ""
            for item in content:
                if not isinstance(item, dict):
                    continue
                data = item.get("data") if isinstance(item.get("data"), dict) else item
                text = str(data.get("content") or "")
                if item.get("type") == "human":
                    last_user = text
                elif item.get("type") == "ai" and text:
                    turns.append((last_user, text))
            if not turns:
                return None
            marker = f"{len(turns)}:{hash(turns[-1])}"
            latest = turns[-1]
            # 更新指纹缓存（peek 也更新：指纹相同 = 内容相同，无副作用）；
            # 宿主不带 fingerprint 时永不缓存，退回每趟全量解析
            shard.last_recent_marker = marker
            shard.last_recent_turn = latest
            if fingerprint:
                shard.last_recent_fingerprint = fingerprint
        if peek:
            return latest
        if not shard.last_turn_marker:
            # 基线是无条件水位初始化（不是分析机会），不受 advance 影响
            shard.last_turn_marker = marker
            shard.tone_window = []
            return None
        if marker == shard.last_turn_marker:
            return None
        if advance:
            shard.last_turn_marker = marker
        return latest
