"""多角色（per-lanlan）分片状态测试（0.5.0 重构的核心语义）。

覆盖：两角色开关/手记隔离、旧版单份数据一次性迁移（含 proactive_prev
水位搬运与幂等）、per-shard interval_n 计数独立、push_message 定向
（target_lanlan）、面板自动跟随宿主当前角色（dashboard 的 lanlan / lanlan_list 字段）。

依赖 tests/conftest.py 的 ``plugin_factory_full`` fixture（可指定宿主 HTTP 桩
与 ctx._current_lanlan）。运行方式（插件目录内）：uv run python -m pytest tests -q
"""

import asyncio


def run(coro):
    return asyncio.run(coro)


class _HostHttp:
    """宿主 HTTP 桩：current_catgirl 解析 + 主动搭话总开关读写 + 角色名单。

    known：宿主现存角色名单（["猫娘"] keys）；None = /api/characters 返回 None
    （模拟名单不可达，孤儿判定应按"未知"处理）。
    """

    def __init__(self, current="YUI", master=True, known=...):
        self.current = current
        self.master = master
        # 缺省（...）：名单可用且只含当前角色；显式 None 模拟不可达
        self.known = {current} if known is ... else known
        self.calls = []

    async def __call__(self, method, path, body=None, headers=None):
        self.calls.append((method, path, body))
        if path == "/api/characters/current_catgirl":
            return {"current_catgirl": self.current}
        if path == "/api/characters":
            if self.known is None:
                return None
            return {"猫娘": {name: {} for name in self.known}}
        if path == "/api/proactive/settings" and method == "GET":
            return {"settings": {"proactiveChatEnabled": self.master}}
        if path == "/api/proactive/settings" and method == "POST":
            self.master = bool(body.get("proactiveChatEnabled"))
            return {"success": True}
        return None


def _pushes_of(p, message_type):
    return [m for m in p._pushed if m.get("metadata", {}).get("message_type") == f"forever_companion.{message_type}"]


# ---------- 两角色状态隔离 ----------


def test_two_lanlan_switch_and_diary_isolated(plugin_factory_full, tm) -> None:
    p = plugin_factory_full(http=_HostHttp(current="YUI"))
    run(p._ensure_shard("小灵"))
    assert set(p._lanlan_index) == {"YUI", "小灵"}
    yui = p._get_shard("YUI")
    ling = p._get_shard("小灵")

    # 手记：写小灵的，不进 YUI 的；镜像推送定向到归属角色
    run(p.tool_write_diary(entry="小灵的手记", mood="开心", _ctx={"lanlan_name": "小灵"}))
    assert len(ling.diary) == 1
    assert len(yui.diary) == 0
    assert p.store.data[tm._diary_key("小灵")][0]["entry"] == "小灵的手记"
    mirror = _pushes_of(p, "diary_entry")
    assert mirror and mirror[-1].get("target_lanlan") == "小灵"

    # 开关：关 YUI（面板入口跟随宿主当前角色，HTTP 桩解析为 YUI）不影响小灵
    run(p.toggle())
    assert p._enabled(yui) is False
    assert p._enabled(ling) is True


# ---------- 旧版单角色数据迁移 ----------


def test_legacy_state_migrates_to_current_lanlan(plugin_factory_full, tm) -> None:
    legacy_cycle = {
        "enabled": True,
        "anchor_date": "2026-08-01",
        "advance_days": 2,
        "phase_seen": "follicular",
        "settings": {"tide": {"inject_mode": "interval_n"}, "mood": {"enabled": True}},
    }
    legacy_mood = {"action": "ebb_tide", "reason": "旧情绪", "started_at": 1.0, "expires_at": 10.0**12}
    legacy_diary = [{"ts": "2026-08-01T00:00:00+00:00", "mood": "委屈", "entry": "旧手记"}]
    # 宿主 HTTP 不可达（http=None 默认桩），经 ctx._current_lanlan 回落解析当前角色
    p = plugin_factory_full(
        current_lanlan="小灵",
        store_initial={
            "cycle_state": legacy_cycle,
            "mood_state": legacy_mood,
            "mood_diary": legacy_diary,
        },
    )
    shard = p._get_shard("小灵")
    assert shard.cycle["anchor_date"] == "2026-08-01"
    assert shard.cycle["advance_days"] == 2
    assert shard.cycle["enabled"] is True
    assert shard.mood.action == "ebb_tide"
    assert shard.mood.reason == "旧情绪"
    assert shard.diary[0]["entry"] == "旧手记"
    # settings 抽进全局覆盖层
    assert p._settings_override["tide"]["inject_mode"] == "interval_n"
    assert p.store.data[tm._STORE_SETTINGS]["mood"]["enabled"] is True
    assert p._lanlan_index == ["小灵"]
    # 新 key 已落盘；旧 key 保留作备份、内容不变
    assert p.store.data[tm._cycle_key("小灵")]["anchor_date"] == "2026-08-01"
    assert p.store.data["cycle_state"]["anchor_date"] == "2026-08-01"
    assert p.store.data["mood_diary"][0]["entry"] == "旧手记"
    # 幂等：再次载入不重复迁移、不丢数据
    run(p._load_state())
    assert p._lanlan_index == ["小灵"]
    assert p._get_shard("小灵").cycle["advance_days"] == 2


def test_legacy_proactive_prev_migrates_to_proactive_state(plugin_factory_full, tm) -> None:
    """旧 mood_state 带 proactive_prev 说明升级瞬间正处于"情绪暂停主动搭话"中：
    水位必须搬进 proactive_state，否则升级后总开关永远卡死。"""
    legacy_mood = {
        "action": "ebb_tide",
        "reason": "",
        "started_at": 1.0,
        "expires_at": 10.0**12,
        "proactive_prev": {"master": True},
    }
    p = plugin_factory_full(
        current_lanlan="YUI",
        store_initial={
            "cycle_state": {"enabled": True, "anchor_date": "2026-08-01"},
            "mood_state": legacy_mood,
        },
    )
    assert p._proactive_state["prev"] == {"master": True}
    assert p._proactive_state["paused_by"] == ["YUI"]
    assert p.store.data[tm._STORE_PROACTIVE]["prev"] == {"master": True}
    # _MoodState 不再携带 proactive_prev 字段
    assert not hasattr(p._get_shard("YUI").mood, "proactive_prev")


def test_fresh_install_has_no_legacy_state(plugin_factory_full, tm) -> None:
    p = plugin_factory_full(http=_HostHttp(current="YUI"))
    # 全新安装：无旧 key，只固定本次升级默认值，索引只含当前角色。
    assert "cycle_state" not in p.store.data
    assert p._settings_override == {"review": {"slot": "agent"}, "agent_tier": {"daily_budget": 100}}
    assert p._lanlan_index == ["YUI"]


# ---------- per-shard interval_n 计数独立 ----------


def test_interval_n_counters_are_per_shard(plugin_factory_full) -> None:
    p = plugin_factory_full(
        http=_HostHttp(current="YUI"),
        tide_extra={"inject_mode": "interval_n", "inject_interval_n": 2},
    )
    p._activity_override = {"idle": 3600, "privacy": "visible"}
    assert run(p._handle_new_user_message(1.0, "早", "YUI")) is False      # YUI count=1
    assert run(p._handle_new_user_message(2.0, "在吗", "小灵")) is False   # 小灵 count=1（独立计）
    assert run(p._handle_new_user_message(3.0, "第二句", "YUI")) is True   # YUI count=2 → 注入并清零
    yui = p._get_shard("YUI")
    ling = p._get_shard("小灵")
    assert yui.user_message_count_since_inject == 0
    assert ling.user_message_count_since_inject == 1
    assert run(p._handle_new_user_message(4.0, "第二句", "小灵")) is True
    assert ling.user_message_count_since_inject == 0
    # 水位也各自独立：YUI 已推进到 3.0，小灵只到 4.0，互不回退
    assert yui.last_injected_message_ts == 3.0
    assert ling.last_injected_message_ts == 4.0


# ---------- push_message 定向（target_lanlan） ----------


def test_activity_context_carries_target_lanlan(plugin_factory_full) -> None:
    p = plugin_factory_full(http=_HostHttp(current="YUI"))
    p._activity_override = {"idle": 3600, "privacy": "visible"}
    run(p._handle_new_user_message(1.0, "你好", "YUI"))  # every_user_message → 立即注入
    run(p._handle_new_user_message(2.0, "你好", "小灵"))
    pushes = _pushes_of(p, "activity_context")
    assert [m.get("target_lanlan") for m in pushes] == ["YUI", "小灵"]


# ---------- 面板跟随宿主当前角色 / 设置拆分 ----------


def test_dashboard_follows_current_lanlan(plugin_factory_full) -> None:
    http = _HostHttp(current="YUI")
    p = plugin_factory_full(http=http)
    run(p._ensure_shard("小灵"))  # 已知角色进只读列表，但面板不看它
    ctx = run(p.dashboard())
    assert ctx["lanlan"] == "YUI"
    assert "is_current" not in ctx  # 无手动选中态，不再返回该字段
    assert {item["name"] for item in ctx["lanlan_list"]} == {"YUI", "小灵"}

    # 宿主切卡后面板自动跟上（清掉 15s 解析缓存模拟下一次轮询）
    http.current = "小灵"
    p._current_lanlan_cache = ("", -1000.0)
    ctx2 = run(p.dashboard())
    assert ctx2["lanlan"] == "小灵"
    assert "is_current" not in ctx2

    # 无 select_lanlan 入口（手动切换已取消）
    assert not hasattr(p, "select_lanlan")


def test_update_settings_splits_per_char_and_global(plugin_factory_full, tm) -> None:
    p = plugin_factory_full(http=_HostHttp(current="YUI"))
    p._activity_override = {"idle": 3600, "privacy": "visible"}
    res = run(p.update_settings(inject_interval_n=5))
    assert getattr(res, "value", None)
    yui = p._get_shard("YUI")
    # 全局字段进 settings 覆盖层
    assert p._settings_override["tide"]["inject_interval_n"] == 5
    assert p._tide_cfg["inject_interval_n"] == 5
    assert p.store.data[tm._STORE_SETTINGS]["tide"]["inject_interval_n"] == 5
    # 周期参数已移除：旧字段不再被接受为设置项
    assert "cycle_length" not in p._settings_snapshot()
    # enabled 走 shard（按角色），其他角色不受影响，且 prime 注入定向
    run(p.update_settings(enabled=False))
    assert yui.cycle["enabled"] is False
    assert p._enabled(yui) is False
    ling = run(p._ensure_shard("小灵"))
    assert p._enabled(ling) is True
    run(p.update_settings(enabled=True))
    pushes = _pushes_of(p, "activity_context")
    assert pushes and pushes[-1].get("target_lanlan") == "YUI"


# ---------- 角色数据轻量管理：摘要列表 / 孤儿标注 / 清除孤儿 ----------


def _summary_of(ctx, name):
    return next(item for item in ctx["lanlan_list"] if item["name"] == name)


def test_dashboard_lanlan_list_summary_and_orphan(plugin_factory_full, tm) -> None:
    """lanlan_list 为摘要对象列表 {name, enabled, orphan}；在索引但不在宿主名单的角色标 orphan=True。"""
    http = _HostHttp(current="YUI", known={"YUI", "小灵"})
    p = plugin_factory_full(http=http)
    run(p._ensure_shard("小灵"))
    run(p._ensure_shard("幽灵"))  # 已从宿主删除的残留角色

    ctx = run(p.dashboard())
    yui = _summary_of(ctx, "YUI")
    assert set(yui) == {"name", "enabled", "orphan"}
    assert yui["enabled"] is True
    assert yui["orphan"] is False
    assert _summary_of(ctx, "小灵")["orphan"] is False
    ghost = _summary_of(ctx, "幽灵")
    assert ghost["orphan"] is True
    assert ghost["enabled"] is True  # 无 shard 覆写时回落全局 enabled

    # 名单 60s 缓存：两次面板轮询只打一次 /api/characters
    run(p.dashboard())
    chars_calls = [c for c in http.calls if c[1] == "/api/characters"]
    assert len(chars_calls) == 1


def test_dashboard_orphan_unknown_when_roster_unavailable(plugin_factory_full) -> None:
    """宿主名单不可达（None=未知）时一律标 False，绝不可误标孤儿。"""
    p = plugin_factory_full(http=_HostHttp(current="YUI", known=None))
    run(p._ensure_shard("小灵"))
    ctx = run(p.dashboard())
    assert all(item["orphan"] is False for item in ctx["lanlan_list"])


def _make_orphan(p, tm, name="幽灵"):
    """造一个带完整残留数据的孤儿 shard（索引 + 三个 Store key + 内存 shard）。"""
    shard = run(p._ensure_shard(name))
    shard.cycle["advance_days"] = 2
    shard.mood.action = "ebb_tide"
    shard.diary.append({"ts": "t", "mood": "委屈", "entry": "残留手记"})
    run(p._save_shard_cycle(name, shard))
    run(p._save_shard_mood(name, shard))
    run(p._save_shard_diary(name, shard))
    return shard


def test_prune_lanlan_success(plugin_factory_full, tm) -> None:
    p = plugin_factory_full(http=_HostHttp(current="YUI", known={"YUI"}))
    _make_orphan(p, tm)

    res = run(p.prune_lanlan(lanlan="幽灵"))
    assert getattr(res, "value", None) == {"pruned": "幽灵"}
    # 三个分片 key 全部删除
    for key in (tm._cycle_key("幽灵"), tm._mood_key("幽灵"), tm._diary_key("幽灵")):
        assert key not in p.store.data
    # 索引移除并落盘；内存 shard 丢弃
    assert "幽灵" not in p._lanlan_index
    assert p.store.data[tm._STORE_LANLAN_INDEX] == ["YUI"]
    assert "幽灵" not in p._shards


def test_prune_lanlan_sweeps_debug_backups(plugin_factory_full, tm) -> None:
    """prune 必须扫掉调试注入备份：新键与 1.3.0 旧 `|pre-debug` 键名都算。

    1.3.0 第六轮之前 prune 完全不碰这些键——删掉角色后备份永久孤儿，且同名
    重建角色会被上一世的注入档污染（restore 还原出别人的日记）。
    """
    p = plugin_factory_full(http=_HostHttp(current="YUI", known={"YUI"}))
    _make_orphan(p, tm)
    ghost = "幽灵"
    for key in (
        tm._debug_backup_key("journal", ghost), tm._debug_backup_key("review", ghost),
        tm._debug_backup_key("stats", ghost),
        tm._legacy_debug_backup_key(tm._journal_key(ghost)),
    ):
        p.store.data[key] = {"journal": [], "archive": []}

    res = run(p.prune_lanlan(lanlan=ghost))
    assert getattr(res, "value", None) == {"pruned": ghost}
    for key in (
        tm._debug_backup_key("journal", ghost), tm._debug_backup_key("review", ghost),
        tm._debug_backup_key("stats", ghost),
        tm._legacy_debug_backup_key(tm._journal_key(ghost)),
        tm._legacy_debug_backup_key(tm._review_key(ghost)),
        tm._legacy_debug_backup_key(tm._stats_key(ghost)),
    ):
        assert key not in p.store.data, f"prune 后残留孤儿备份键：{key}"


def test_prune_lanlan_rejects_still_existing(plugin_factory_full) -> None:
    p = plugin_factory_full(http=_HostHttp(current="YUI", known={"YUI", "小灵"}))
    run(p._ensure_shard("小灵"))
    res = run(p.prune_lanlan(lanlan="小灵"))
    assert getattr(res, "error", None) is not None
    assert "小灵" in p._lanlan_index
    assert "小灵" in p._shards


def test_prune_lanlan_rejects_when_roster_unavailable(plugin_factory_full) -> None:
    p = plugin_factory_full(http=_HostHttp(current="YUI", known=None))
    run(p._ensure_shard("小灵"))
    res = run(p.prune_lanlan(lanlan="小灵"))
    assert getattr(res, "error", None) is not None
    assert "小灵" in p._lanlan_index


def test_prune_lanlan_rejects_current_lanlan(plugin_factory_full) -> None:
    # 当前角色恰为孤儿（宿主名单为空但 current_catgirl 仍是它）：仍拒绝清除
    p = plugin_factory_full(http=_HostHttp(current="YUI", known=set()))
    assert "YUI" in p._lanlan_index
    res = run(p.prune_lanlan(lanlan="YUI"))
    assert getattr(res, "error", None) is not None
    assert "YUI" in p._lanlan_index
    assert "YUI" in p._shards


def test_prune_lanlan_rejects_unknown_name(plugin_factory_full) -> None:
    p = plugin_factory_full(http=_HostHttp(current="YUI", known={"YUI"}))
    res = run(p.prune_lanlan(lanlan="不存在"))
    assert getattr(res, "error", None) is not None


# ---------- 破坏性入口的角色核对（确认框弹着时换了角色） ----------


def test_toggle_rejects_stale_expected_lanlan(plugin_factory_full) -> None:
    host = _HostHttp(current="YUI", known={"YUI", "小灵"})
    p = plugin_factory_full(http=host)
    yui = run(p._ensure_shard("YUI"))
    ling = run(p._ensure_shard("小灵"))
    yui.cycle["enabled"] = True
    ling.cycle["enabled"] = False
    run(p._resolve_current_lanlan())  # 面板最近一帧还是 YUI（缓存 15s）
    host.current = "小灵"  # 确认框弹着时用户在宿主里换了角色

    res = run(p.toggle(expected_lanlan="YUI", enabled=False))
    assert str(res.error) == "mood_changed"
    assert yui.cycle["enabled"] is True
    assert ling.cycle["enabled"] is False


def test_toggle_sets_target_state_instead_of_flipping(plugin_factory_full) -> None:
    p = plugin_factory_full(http=_HostHttp(current="YUI"))
    yui = run(p._ensure_shard("YUI"))
    yui.cycle["enabled"] = False
    # 面板以为是开着的、要关：目标值已是 False，不能被翻成 True
    res = run(p.toggle(expected_lanlan="YUI", enabled=False))
    assert not hasattr(res, "error")
    assert p._enabled(yui) is False
    # 不带目标值的旧调用方仍按翻转处理
    run(p.toggle())
    assert p._enabled(yui) is True


def test_clear_entries_reject_stale_expected_lanlan(plugin_factory_full, tm) -> None:
    host = _HostHttp(current="小灵", known={"YUI", "小灵"})
    p = plugin_factory_full(http=host)
    yui = run(p._ensure_shard("YUI"))
    yui.diary = [{"ts": "2026-11-01T00:00:00+00:00", "entry": "YUI 的手记"}]
    yui.stats = {"first_seen": "2026-10-01T00:00:00+00:00", "days": {"2026-10-01": {"turns": 3}}}
    yui.review = [{"ts": "2026-11-01T00:00:00+00:00", "text": "一篇"}]
    for entry in (p.clear_diary, p.clear_stats, p.clear_review):
        res = run(entry(expected_lanlan="YUI"))
        assert str(res.error) == "mood_changed", entry.__name__
    assert yui.diary and yui.stats.get("days") and yui.review


def test_clear_entries_resolve_role_fresh_past_cache(plugin_factory_full) -> None:
    host = _HostHttp(current="YUI", known={"YUI", "小灵"})
    p = plugin_factory_full(http=host)
    yui = run(p._ensure_shard("YUI"))
    ling = run(p._ensure_shard("小灵"))
    yui.diary = [{"ts": "2026-11-01T00:00:00+00:00", "entry": "YUI 的手记"}]
    ling.diary = [{"ts": "2026-11-01T00:00:00+00:00", "entry": "小灵的手记"}]
    run(p._resolve_current_lanlan())
    host.current = "小灵"
    # 宿主动作列表不传角色名：也要按此刻的当前角色执行，而不是 15s 前缓存的 YUI
    res = run(p.clear_diary())
    assert res.value["lanlan"] == "小灵"
    assert yui.diary and not ling.diary
