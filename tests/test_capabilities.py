"""能力中心（1.2.7）测试：声明表解析 / 否决式开关 / 按角色隔离 / 工具显隐。

覆盖：
- core/capabilities.evaluate_capabilities 纯函数（含依赖链与原因词表）；
- set_capability 否决/撤否决语义（开不获强行点亮）、持久化往返（caps@<角色>）；
- 按角色隔离（A 关不影响 B）与全局份 caps@*；
- 1.5.0 起周期两项下架、情绪两项停用：剩余能力互不依赖，[mood] 配置不再参与判定；
- 工具显隐高级选项 hide_disabled_tools：温和模式零通知、隐藏模式按
  "所有角色都不生效"摘除、恢复重挂、巡检（_reemit_missing_tools）跳过；
- prune 清理 caps@ 键。

运行方式（插件目录内）：uv run python -m pytest tests -q
"""

import asyncio
from types import SimpleNamespace


def run(coro):
    return asyncio.run(coro)


# ---------- 纯解析函数 ----------


def test_evaluate_defaults_all_on_with_master():
    from forever_companion.core.capabilities import evaluate_capabilities

    states = evaluate_capabilities(True, {}, set())
    assert all(s.enabled for s in states.values())
    assert all(s.source == "on" for s in states.values())


def test_evaluate_master_off_blocks_everything():
    from forever_companion.core.capabilities import CAPABILITY_SPECS, evaluate_capabilities

    states = evaluate_capabilities(False, {}, set())
    assert set(states) == set(CAPABILITY_SPECS)
    assert all(s.source == "master_off" and not s.enabled for s in states.values())


def test_specs_after_cycle_and_mood_removal():
    """1.5.0：周期两项（whisper/phase_openers）下架、情绪两项（mood_engine/tone_sense）停用；
    剩下的能力互不依赖，旧 id 不再登记（用户否决集里的残留自然失效）。"""
    from forever_companion.core.capabilities import CAPABILITY_SPECS

    assert list(CAPABILITY_SPECS) == [
        "activity_sense", "anniversary", "birthday", "bond", "notes", "fragments", "journal", "review",
    ]
    assert all(spec.depends == () for spec in CAPABILITY_SPECS.values())
    for gone in ("whisper", "phase_openers", "mood_engine", "tone_sense"):
        assert gone not in CAPABILITY_SPECS
    assert {spec.group for spec in CAPABILITY_SPECS.values()} == {"rhythm", "diary"}


def test_evaluate_config_off_is_isolated():
    from forever_companion.core.capabilities import evaluate_capabilities

    states = evaluate_capabilities(True, {"fragments": False}, set())
    assert states["fragments"].source == "config_off"
    # 没有依赖链：其余能力不受牵连
    for other in ("notes", "journal", "review", "activity_sense"):
        assert states[other].enabled is True


def test_evaluate_user_veto_beats_config_on():
    from forever_companion.core.capabilities import evaluate_capabilities

    states = evaluate_capabilities(True, {"fragments": True}, {"fragments"})
    assert states["fragments"].source == "user_off"


def test_evaluate_stale_veto_ids_are_ignored():
    from forever_companion.core.capabilities import evaluate_capabilities

    states = evaluate_capabilities(True, {}, {"mood_engine", "whisper"})
    assert all(s.enabled for s in states.values())


def test_capability_tools_grouping():
    from forever_companion.core.capabilities import (
        CAPABILITY_SPECS,
        capability_tools_for,
        evaluate_capabilities,
    )

    states = evaluate_capabilities(True, {}, {"notes", "fragments"})
    on, hideable = capability_tools_for(states)
    assert hideable == {"mood_drift_bottle", "mood_recall_fragments", "mood_check_memory"}
    assert on == {"mood_journal_write"}
    # 声明表覆盖 4 个工具：手记 + 片段检索 + 记忆自检 + 写日记（情绪工具已随 mood/ 停用）
    all_tools = {t for s in CAPABILITY_SPECS.values() for t in s.tools}
    assert all_tools == {"mood_drift_bottle", "mood_recall_fragments", "mood_check_memory", "mood_journal_write"}


# ---------- 运行面：判定与收编等价 ----------


def _boot(plugin_factory_full, **kw):
    return plugin_factory_full(**kw)


def test_no_override_all_gates_on(plugin_factory_full):
    p = _boot(plugin_factory_full)
    run(p._ensure_shard("default"))
    assert p._fragments_enabled() is True
    assert p._review_enabled() is True
    assert p._journal_enabled() is True
    assert p._cap_effective("notes") is True
    assert p._cap_effective("activity_sense") is True


def test_parked_mood_config_does_not_gate_diaries(plugin_factory_full):
    """[mood].enabled 已停用：即使关着，日记与片段也照常生效。"""
    p = _boot(plugin_factory_full, mood_extra={"enabled": False})
    run(p._ensure_shard("default"))
    assert p._fragments_enabled() is True
    assert p._review_enabled() is True
    assert p._journal_enabled() is True
    assert p._cap_effective("notes") is True


def test_notes_veto_isolated_from_fragments(plugin_factory_full):
    p = _boot(plugin_factory_full)
    run(p.set_capability(capability_id="notes", enabled=False))
    assert p._cap_effective("notes") is False
    assert p._fragments_enabled() is True
    # 手记工具被拒，提示功能未开启
    from forever_companion import Err

    res = run(p.tool_write_diary(entry="今天很好"))
    assert isinstance(res, Err)
    # 撤否决回落默认
    run(p.set_capability(capability_id="notes", enabled=True))
    assert p._cap_effective("notes") is True
    assert not isinstance(run(p.tool_write_diary(entry="今天很好")), Err)


def test_enable_cannot_force_past_config_off(plugin_factory_full):
    p = _boot(plugin_factory_full)
    p._fragments_cfg["enabled"] = False
    res = run(p.set_capability(capability_id="fragments", enabled=True))
    assert res.value["enabled"] is False
    assert res.value["source"] == "config_off"
    assert res.value["note"] == "reverted_to_default"
    assert p._fragments_enabled() is False


def test_veto_persist_roundtrip(plugin_factory_full):
    p = _boot(plugin_factory_full)
    run(p.set_capability(capability_id="fragments", enabled=False))
    assert p.store.data["caps@default"] == {"fragments": True}
    # 新实例从同一 store 冷启动：否决仍在
    p.store.data.setdefault("lanlan_index", ["default"])
    p2 = _boot(plugin_factory_full, store_initial=dict(p.store.data))
    run(p2._ensure_shard("default"))
    assert p2._fragments_enabled() is False
    assert p2._review_enabled() is True


def test_caps_store_write_failure_surfaces(plugin_factory_full):
    p = _boot(plugin_factory_full)

    async def boom(*_a, **_k):
        from forever_companion import Err, SdkError

        return Err(SdkError("disk full"))

    p.store.set = boom
    res = run(p.set_capability(capability_id="fragments", enabled=False))
    # 内存当场生效 + 如实带 persist_error（既定契约）
    assert res.value["enabled"] is False
    assert "persist_error" in res.value
    assert p._fragments_enabled() is False


def test_per_role_isolation(plugin_factory_full):
    p = _boot(plugin_factory_full)
    run(p._ensure_shard("小灵"))
    run(p.set_capability(capability_id="notes", enabled=False, lanlan="YUI"))
    assert p._cap_effective("notes", lanlan="YUI") is False
    assert p._cap_effective("notes", lanlan="小灵") is True
    # 未知角色（无 shard 数据）也不受他人否决牵连
    assert p._cap_effective("notes", lanlan="别人") is True


def test_global_veto_hits_all_roles(plugin_factory_full):
    p = _boot(plugin_factory_full)
    p._caps_off["*"] = {"review"}
    run(p._ensure_shard("小灵"))
    assert p._cap_effective("review", lanlan="小灵") is False
    assert p._cap_effective("review", lanlan="default") is False
    # 角色撤否决解不开全局份（如实回弹），全局份只经维护入口改
    res = run(p.set_capability(capability_id="review", enabled=True, lanlan="小灵"))
    assert res.value["enabled"] is False
    assert res.value["source"] == "user_off"


def test_unknown_capability_rejected(plugin_factory_full):
    from forever_companion import Err

    p = _boot(plugin_factory_full)
    res = run(p.set_capability(capability_id="nope", enabled=False))
    assert isinstance(res, Err)


def test_list_capabilities_payload(plugin_factory_full):
    p = _boot(plugin_factory_full)
    p._review_cfg["enabled"] = False
    res = run(p.list_capabilities())
    data = res.value
    assert data["master_enabled"] is True
    by_id = {c["id"]: c for c in data["capabilities"]}
    assert by_id["review"]["source"] == "config_off"
    assert by_id["fragments"]["enabled"] is True
    assert not by_id["fragments"].get("blocked_by")
    assert by_id["activity_sense"]["enabled"] is True
    assert len(data["capabilities"]) == 8


def test_activity_veto_stops_injection_only(plugin_factory_full):
    p = _boot(plugin_factory_full)
    p._activity_override = {"idle": 3600, "privacy": "visible"}
    run(p.set_capability(capability_id="activity_sense", enabled=False))
    assert run(p._build_activity_context_line(p._get_shard("default"))) == ""
    assert run(p._inject_now("default")) == []
    # 日记链路不受牵连
    assert p._journal_enabled() is True


def test_journal_veto_stops_invites(plugin_factory_full):
    """journal 关 = 停递邀请。"""
    p = _boot(plugin_factory_full)
    run(p.set_capability(capability_id="journal", enabled=False))
    assert p._journal_enabled() is False
    assert p._fragments_enabled() is True
    due, _reason = run(p._maybe_journal_invite("default", p._get_shard("default")))
    assert due is False


def test_anniversary_veto(plugin_factory_full):
    p = _boot(plugin_factory_full)
    run(p.set_capability(capability_id="anniversary", enabled=False))
    assert run(p._maybe_anniversary_push("default", p._get_shard("default"))) is False


# ---------- 工具显隐（高级选项） ----------


def _install_fake_tools(p, names):
    p._llm_tools = {n: SimpleNamespace(name=n, role=None, description="", parameters={}, timeout_seconds=15.0) for n in names}
    p._notify_log = []

    def _on(meta):
        p._notify_log.append(("register", meta.name))

    def _off(name, role=None):
        p._notify_log.append(("unregister", name))

    p._notify_llm_tool_registered = _on
    p._notify_llm_tool_unregistered = _off
    return p


_CAP_TOOLS = ("mood_drift_bottle", "mood_recall_fragments", "mood_check_memory", "mood_journal_write")


def test_gentle_mode_no_tool_notices(plugin_factory_full):
    p = _boot(plugin_factory_full)
    run(p.set_capability(capability_id="notes", enabled=False))
    _install_fake_tools(p, _CAP_TOOLS)
    p._sync_tool_visibility()
    assert p._notify_log == []
    assert p._cap_hidden_tools == set()


def test_hide_mode_unregisters_disabled_and_rehangs(plugin_factory_full):
    p = _boot(plugin_factory_full)
    _install_fake_tools(p, _CAP_TOOLS)
    p._fragments_cfg["enabled"] = False
    run(p.set_capability_flags(hide_disabled_tools=True))
    assert ("unregister", "mood_recall_fragments") in p._notify_log
    assert p._cap_hidden_tools == {"mood_recall_fragments", "mood_check_memory"}
    # 巡检跳过隐藏名单：不抵消
    p._notify_log.clear()
    p._reemit_missing_tools(["mood_recall_fragments", "mood_check_memory"])
    assert p._notify_log == []
    # 恢复对话片段 → 重新挂上
    p._fragments_cfg["enabled"] = True
    p._sync_tool_visibility()
    assert ("register", "mood_recall_fragments") in p._notify_log
    assert p._cap_hidden_tools == set()
    # 再关掉 → 幂等重摘
    p._fragments_cfg["enabled"] = False
    p._sync_tool_visibility()
    assert ("unregister", "mood_recall_fragments") in p._notify_log


def test_hide_mode_keeps_tools_live_for_any_role(plugin_factory_full):
    p = _boot(plugin_factory_full)
    _install_fake_tools(p, _CAP_TOOLS)
    run(p._ensure_shard("小灵"))
    run(p.set_capability_flags(hide_disabled_tools=True))
    # 只有 default 关了手记：小灵仍在用 → 维持在位
    run(p.set_capability(capability_id="notes", enabled=False, lanlan="default"))
    p._sync_tool_visibility()
    assert "mood_drift_bottle" not in p._cap_hidden_tools
    # 两个角色都关 → 摘
    run(p.set_capability(capability_id="notes", enabled=False, lanlan="小灵"))
    p._sync_tool_visibility()
    assert "mood_drift_bottle" in p._cap_hidden_tools
    # 任一角色恢复 → 重挂
    run(p.set_capability(capability_id="notes", enabled=True, lanlan="小灵"))
    p._sync_tool_visibility()
    assert "mood_drift_bottle" not in p._cap_hidden_tools


def test_hide_flags_roundtrip_via_settings(plugin_factory_full):
    p = _boot(plugin_factory_full)
    run(p.set_capability_flags(hide_disabled_tools=True))
    assert p.store.data["settings"]["capabilities"]["hide_disabled_tools"] is True
    p2 = _boot(plugin_factory_full, store_initial=dict(p.store.data))
    run(p2._refresh_config())
    assert p2._cap_hide_tools_enabled() is True


def test_set_capability_flags_persist_error_propagates(plugin_factory_full):
    from forever_companion import Err

    p = _boot(plugin_factory_full)

    async def boom(*_a, **_k):
        from forever_companion import Err, SdkError

        return Err(SdkError("db locked"))

    p.store.set = boom
    res = run(p.set_capability_flags(hide_disabled_tools=True))
    assert isinstance(res, Err)


def test_dashboard_carries_capabilities_view(plugin_factory_full):
    """1.2.7：功能页数据源改随 dashboard 5s 轮询下发——总开关/否决变更同帧翻转
    （修"拨了总开关、功能页横幅还挂着旧态"的陈旧窗口）。"""
    p = _boot(plugin_factory_full)
    view = run(p.dashboard())["capabilities"]
    assert view["master_enabled"] is True
    by_id = {c["id"]: c for c in view["capabilities"]}
    assert by_id["notes"]["enabled"] is True
    # 功能页否决 → 下一帧 dashboard 即如实反映（无需另拉 list_capabilities）
    run(p.set_capability(capability_id="notes", enabled=False))
    view2 = run(p.dashboard())["capabilities"]
    by_id2 = {c["id"]: c for c in view2["capabilities"]}
    assert by_id2["notes"]["enabled"] is False
    assert by_id2["notes"]["source"] == "user_off"
    # 总开关关 → 下一帧 master_off 全灭
    p._get_shard(view2["lanlan"] or "default").cycle["enabled"] = False
    view3 = run(p.dashboard())["capabilities"]
    assert view3["master_enabled"] is False
    assert all(not c["enabled"] for c in view3["capabilities"])
    # 情绪系统已停用：dashboard 不再下发情绪载荷
    assert "mood" not in run(p.dashboard())


def test_list_capabilities_and_dashboard_same_builder(plugin_factory_full):
    """入口与轮询共用 _cap_view：两份载荷必须逐字段一致（口径唯一）。"""
    p = _boot(plugin_factory_full)
    entry = run(p.list_capabilities()).value
    polled = run(p.dashboard())["capabilities"]
    assert entry == polled


def test_prune_removes_caps_key(plugin_factory_full):
    async def http(method, path, body=None, headers=None):
        if path == "/api/characters/current_catgirl":
            return {"current_catgirl": "default"}
        if path == "/api/characters":
            # 宿主现存名单只有 default：小灵是孤儿可清
            return {"猫娘": {"default": {}}}
        return None

    p = _boot(plugin_factory_full, http=http)
    run(p._ensure_shard("小灵"))
    run(p.set_capability(capability_id="review", enabled=False, lanlan="小灵"))
    assert p.store.data["caps@小灵"] == {"review": True}
    from forever_companion import Ok

    res = run(p.prune_lanlan(lanlan="小灵"))
    assert isinstance(res, Ok)
    assert "caps@小灵" not in p.store.data
    assert "小灵" not in p._caps_off
