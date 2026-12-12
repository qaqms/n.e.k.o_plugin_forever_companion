"""「状态」模块（内部 id bond）的单测：纯函数计分 + 分析链路 + 面板入口。

依赖 tests/conftest.py 注入的宿主 SDK 桩与 ``plugin_factory`` fixture。
"""

import asyncio
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from forever_companion.core import bond as B  # noqa: E402
from forever_companion.core.state import _CYCLE_AGENT_BUDGET_LAST_TS  # noqa: E402

NOW = "2026-12-12T10:00:00+00:00"
DAY = "2026-12-12"


def run(coro):
    return asyncio.run(coro)


def analysis(warmth=0, romance="neutral", boundary="none", moments=(), confidence=0.9):
    return {
        "warmth": warmth, "romance": romance, "boundary": boundary,
        "moments": list(moments), "confidence": confidence, "reason": "r",
    }


def state(**kw):
    bond = B.new_bond()
    bond.update(kw)
    return B.norm_bond(bond)


# ---------- 档位 ----------


def test_tier_thresholds_and_hysteresis() -> None:
    assert B.tier_for(19.9, 0) == 0
    assert B.tier_for(20, 0) == 1
    assert B.tier_for(45, 1) == 2
    assert B.tier_for(75, 2) == 3
    # 降档要再退 5 分
    assert B.tier_for(16, 1) == 1
    assert B.tier_for(14.9, 1) == 0
    assert B.tier_for(70.5, 3) == 3
    assert B.tier_for(69.9, 3) == 2


def test_progress_within_tier() -> None:
    assert B.tier_progress(state(closeness=10)) == 0.5
    assert B.tier_progress(state(closeness=32.5, tier=1, side="pure")) == 0.5
    assert B.tier_progress(state(closeness=90, tier=3, side="love")) == 1.0


# ---------- 亲近度计分 ----------


def test_warmth_gain_is_discounted_by_tier_and_capped_daily() -> None:
    fresh, _ = B.apply_analysis(state(), analysis(warmth=2), day=DAY, now_iso=NOW)
    assert fresh["closeness"] == 6
    fresh, _ = B.apply_analysis(state(closeness=50, tier=2, side="pure"), analysis(warmth=2), day=DAY, now_iso=NOW)
    assert round(fresh["closeness"], 2) == 53.6  # 二档 ×0.6
    # 当日加分上限 15
    bond = state()
    for _ in range(5):
        bond, _ = B.apply_analysis(bond, analysis(warmth=2), day=DAY, now_iso=NOW)
    assert bond["closeness"] == 15
    bond, _ = B.apply_analysis(bond, analysis(warmth=2), day="2026-12-13", now_iso=NOW)
    assert bond["closeness"] == 21  # 第二天重新计


def test_losses_and_boundary_ignore_cap_and_discount() -> None:
    fresh, _ = B.apply_analysis(state(closeness=30, tier=1, side="pure"), analysis(warmth=-2), day=DAY, now_iso=NOW)
    assert fresh["closeness"] == 18
    bond = state(gain_day=DAY, gain_today=15)
    fresh, _ = B.apply_analysis(bond, analysis(boundary="respected"), day=DAY, now_iso=NOW)
    assert fresh["closeness"] == 4  # 尊重她不占当日上限
    fresh, _ = B.apply_analysis(state(closeness=10), analysis(boundary="pushed"), day=DAY, now_iso=NOW)
    assert fresh["closeness"] == 2


def test_low_confidence_records_reason_without_scoring() -> None:
    fresh, events = B.apply_analysis(state(), analysis(warmth=2, confidence=0.3), day=DAY, now_iso=NOW)
    assert fresh["closeness"] == 0 and events == []
    assert fresh["reasons"][-1]["low_confidence"] is True


# ---------- 心意 ----------


def test_heart_rules() -> None:
    # 正常档 ×1，但恋慕方向再减半
    assert B.heart_delta(state(), analysis(romance="love")) == 5
    assert B.heart_delta(state(), analysis(romance="friend")) == -4
    # 受伤不动
    assert B.heart_delta(state(), analysis(warmth=-1, romance="love")) == 0
    # 档位可塑性
    assert B.heart_delta(state(closeness=50, tier=2, side="pure"), analysis(romance="love")) == 2.5
    assert B.heart_delta(state(closeness=80, tier=3, side="pure", locked=True), analysis(romance="love")) == 0
    # 懂了难忘：恋慕侧往纯真方向减半
    assert B.heart_delta(state(closeness=25, tier=1, side="love", heart=30), analysis(romance="line")) == -3
    # 手动路线：反方向归零
    assert B.heart_delta(state(route="pure"), analysis(romance="love")) == 0
    assert B.heart_delta(state(route="love"), analysis(romance="friend")) == 0


def test_entering_tier1_picks_side_and_awaken_flips() -> None:
    bond, events = B.apply_analysis(state(closeness=18), analysis(warmth=1), day=DAY, now_iso=NOW)
    assert bond["tier"] == 1 and bond["side"] == "pure"
    assert [e["kind"] for e in events if e["kind"] != "halfway"] == ["up"]
    assert "tier1" in bond["reached"]
    # 纯真侧心意越过 +20 → 开窍，亲近度不变
    bond["heart"] = 18
    bond, events = B.apply_analysis(bond, analysis(romance="love"), day=DAY, now_iso=NOW)
    assert bond["side"] == "love" and bond["heart"] == 24
    assert "awaken" in [e["kind"] for e in events]
    # 恋慕侧跌破 −20 才回纯真
    bond["heart"] = -18
    bond, events = B.apply_analysis(bond, analysis(romance="line"), day=DAY, now_iso=NOW)
    assert bond["side"] == "pure" and "back_pure" in [e["kind"] for e in events]


def test_entering_tier1_with_high_heart_goes_love_unless_pure_route() -> None:
    bond, events = B.apply_analysis(state(closeness=18, heart=30), analysis(warmth=1), day=DAY, now_iso=NOW)
    assert bond["side"] == "love" and "awaken" in [e["kind"] for e in events]
    bond, _ = B.apply_analysis(state(closeness=18, heart=30, route="pure"), analysis(warmth=1), day=DAY, now_iso=NOW)
    assert bond["side"] == "pure"


def test_tier3_locks_side_and_heart_until_dropping_back() -> None:
    bond = state(closeness=74, tier=2, side="pure", heart=-10)
    bond, events = B.apply_analysis(bond, analysis(warmth=1), day=DAY, now_iso=NOW)
    assert bond["tier"] == 3 and bond["locked"] is True
    assert "lock" in [e["kind"] for e in events] and "locked" in bond["reached"]
    bond, _ = B.apply_analysis(bond, analysis(romance="love"), day=DAY, now_iso=NOW)
    assert bond["heart"] == -10 and bond["side"] == "pure"
    bond, events = B.apply_analysis(bond, analysis(warmth=-2), day=DAY, now_iso=NOW)
    assert bond["tier"] == 2 and bond["locked"] is False and "unlock" in [e["kind"] for e in events]


def test_moments_only_count_when_she_accepts_them() -> None:
    bond = state(closeness=25, tier=1, side="pure")
    bond, events = B.apply_analysis(bond, analysis(moments=["headpat", "hug", "blush_praise", "nuzzle"]),
                                    day=DAY, now_iso=NOW)
    assert set(bond["firsts"]) == {"headpat", "nuzzle"}
    assert {e["item"] for e in events if e["kind"] == "first"} == {"headpat", "nuzzle"}
    bond, events = B.apply_analysis(bond, analysis(moments=["headpat"]), day=DAY, now_iso=NOW)
    assert not [e for e in events if e["kind"] == "first"]  # 第一次只记一次


def test_halfway_once_per_tier_entry() -> None:
    bond, events = B.apply_analysis(state(closeness=5), analysis(warmth=2), day=DAY, now_iso=NOW)
    assert [e["kind"] for e in events] == ["halfway"]
    bond, events = B.apply_analysis(bond, analysis(warmth=1), day=DAY, now_iso=NOW)
    assert events == []


def test_decay_respects_idle_days_and_tier_floor() -> None:
    bond = state(closeness=21, tier=1, side="pure")
    same, changed = B.apply_decay(bond, today=DAY, idle_days=6)
    assert not changed
    bond, changed = B.apply_decay(bond, today=DAY, idle_days=8)
    assert changed and bond["closeness"] == 20
    bond, changed = B.apply_decay(bond, today=DAY, idle_days=9)
    assert not changed  # 每天最多一次
    bond, _ = B.apply_decay(bond, today="2026-12-13", idle_days=9)
    assert bond["closeness"] == 20  # 不跌出档位下限


def test_reset_keeps_watermark_but_clears_progress() -> None:
    bond = state(closeness=60, tier=2, side="love", route="love", mark="abc", firsts={"hug": NOW})
    fresh = B.reset_bond(bond, NOW)
    assert fresh["closeness"] == 0 and fresh["tier"] == 0 and fresh["route"] == "natural"
    assert fresh["firsts"] == {} and fresh["mark"] == "abc"
    assert fresh["events"][0]["kind"] == "reset"


def test_norm_bond_tolerates_garbage() -> None:
    bond = B.norm_bond({"closeness": "x", "heart": 500, "tier": 9, "side": "evil", "firsts": {"nope": 1}})
    assert bond["closeness"] == 0 and bond["heart"] == 100 and bond["tier"] == 3
    assert bond["side"] == "pure" and bond["firsts"] == {}
    assert B.norm_bond(None) == B.new_bond()


# ---------- 过滤与解析 ----------


def test_local_filter() -> None:
    for text in ("", "   ", "嗯", "哈哈哈", "ok", "😀😀", "/help", "https://a.b/c", "12345", "```code"):
        assert not B.turn_passes(text), text
    assert not B.turn_passes("今天去哪", "今天去哪")
    for text in ("抱", "笨蛋", "想你", "今天工作好累啊"):
        assert B.turn_passes(text), text


def test_new_turns_follow_watermark() -> None:
    turns = [("a", "1"), ("b", "2"), ("c", "3")]
    assert B.new_turns(turns, "") == []
    assert B.new_turns(turns, B.turn_key(turns[0])) == turns[1:]
    assert B.new_turns(turns, B.turn_key(turns[-1])) == []
    assert B.new_turns(turns, "gone") == turns  # 水位滚出窗口：整窗都算新的


def test_parse_screen_and_deep() -> None:
    assert B.parse_screen(None) is None
    assert B.parse_screen("否") is False
    assert B.parse_screen("是") is True
    assert B.parse_screen("嗯……") is True  # 拿不准判相关
    parsed = B.parse_deep('xx {"warmth": 5, "romance": "LOVE", "boundary": "?", "moments": ["hug", "fly"], '
                          '"confidence": 2, "reason": "  很好  "} yy')
    assert parsed == {"warmth": 2, "romance": "love", "boundary": "none", "moments": ["hug"],
                      "confidence": 1.0, "reason": "很好"}
    assert B.parse_deep("not json") is None


def test_prompts_mark_judged_turns_and_ignore_claims() -> None:
    prompt = B.build_deep_prompt(state(), [("嗯", "好"), ("抱抱", "诶")], [False, True])
    assert " 用户：嗯" in prompt and "*用户：抱抱" in prompt
    assert "给我加好感" in prompt
    assert "是 或 否" in B.build_screen_prompt([("抱抱", "诶")])


def test_push_text_never_mentions_numbers_or_routes() -> None:
    for kind in ("up", "down", "awaken", "lock", "halfway", "back_pure", "lost", "remind"):
        text = B.push_text(kind, state(closeness=50, tier=2, side="love"))
        assert text and "路线" not in text and "亲近度" not in text and "档" not in text


# ---------- 分析链路 ----------


def _wire(p, turns, replies):
    """挂上多轮对话与模型回复桩；replies 依次被消费（None = 请求失败）。"""
    box = {"turns": list(turns), "calls": []}

    async def fake_turns(lanlan):
        return list(box["turns"])

    async def fake_chat(resolved, prompt, **kwargs):
        box["calls"].append(kwargs.get("call_type"))
        return replies.pop(0) if replies else None

    p._bond_turn_list = fake_turns
    p._resolve_tone_slot = lambda cfg, slot, _seen=frozenset(): {"model": "m", "api_key": "k", "base_url": "http://x"}
    p._channel_chat = fake_chat
    return box


def _ready_for_next(shard):
    bond = shard.cycle["bond"]
    bond["last_screen_ts"] = 0.0
    shard.cycle[_CYCLE_AGENT_BUDGET_LAST_TS] = 0.0


DEEP_WARM = '{"warmth": 2, "romance": "friend", "boundary": "none", "moments": ["chat"], "confidence": 0.9, "reason": "陪她"}'


def test_pipeline_baseline_filter_screen_and_score(plugin_factory) -> None:
    p = plugin_factory()
    shard = p._current_shard()
    box = _wire(p, [("你好", "你好呀")], [])
    assert run(p._maybe_bond_analysis("default", shard)) == "baseline"
    # 只有应答词：本地过滤略过，不调模型
    box["turns"].append(("嗯", "嗯嗯"))
    assert run(p._maybe_bond_analysis("default", shard)) == "filtered"
    assert box["calls"] == []
    # 筛选判无关：略过，不算完整分析
    box["turns"].append(("今天天气怎么样", "晴天哦"))
    box_replies = ["否"]
    p._channel_chat = _chat_from(box, box_replies)
    assert run(p._maybe_bond_analysis("default", shard)) == "irrelevant"
    assert shard.cycle["bond"]["analyses"] == 0
    # 间隔内：素材留着
    box["turns"].append(("今天好累，陪我一会儿", "好呀"))
    assert run(p._maybe_bond_analysis("default", shard)) == "interval"
    _ready_for_next(shard)
    p._channel_chat = _chat_from(box, ["是", DEEP_WARM])
    assert run(p._maybe_bond_analysis("default", shard)) == "analyzed"
    bond = shard.cycle["bond"]
    assert bond["analyses"] == 1 and bond["closeness"] == 6
    assert bond["mark"] == B.turn_key(box["turns"][-1])
    assert box["calls"][-2:] == ["plugin_bond_screen", "plugin_bond_analysis"]
    assert "chat" in bond["firsts"]
    # 正常档的「第一次」只点亮阶梯，不进时光日记
    assert not [d for d in shard.diary if d.get("kind") == "bond_first"]


def _chat_from(box, replies):
    async def fake_chat(resolved, prompt, **kwargs):
        box["calls"].append(kwargs.get("call_type"))
        return replies.pop(0) if replies else None
    return fake_chat


def test_deep_failure_retries_once_without_rescreening(plugin_factory) -> None:
    p = plugin_factory()
    shard = p._current_shard()
    box = _wire(p, [("你好", "你好呀")], [])
    run(p._maybe_bond_analysis("default", shard))
    box["turns"].append(("抱抱我", "诶？"))
    p._channel_chat = _chat_from(box, ["是", None])
    assert run(p._maybe_bond_analysis("default", shard)) == "deep_retry"
    assert shard.cycle["bond"]["retry_mark"]
    p._channel_chat = _chat_from(box, [DEEP_WARM])
    assert run(p._maybe_bond_analysis("default", shard)) == "analyzed"
    assert box["calls"].count("plugin_bond_screen") == 1
    assert shard.cycle["bond"]["retry_mark"] == ""


def test_tier_up_pushes_respond_and_records_rewards(plugin_factory) -> None:
    p = plugin_factory()
    shard = p._current_shard()
    shard.cycle["bond"] = state(closeness=18, mark="m")
    deep = '{"warmth": 1, "romance": "neutral", "boundary": "none", "moments": ["headpat"], "confidence": 0.9, "reason": "x"}'
    run(p._bond_commit("default", shard, p._bond_state(shard), B.parse_deep(deep)))
    bond = shard.cycle["bond"]
    assert bond["tier"] == 1 and bond["pending_push"] == ""
    push = p._pushed[-1]
    assert push["visibility"] == [] and push["ai_behavior"] == "respond"
    assert push["metadata"]["event"] == "up"
    assert shard.stats["milestones"]["bond_tier1"]
    assert [d for d in shard.diary if d.get("kind") == "bond_first"]


def test_failed_push_is_retried_next_tick(plugin_factory) -> None:
    p = plugin_factory()
    shard = p._current_shard()
    shard.cycle["bond"] = state(closeness=18, mark="m")
    p.push_message = lambda **kw: {"submitted": False, "reason": "busy"}
    run(p._bond_commit("default", shard, p._bond_state(shard), analysis(warmth=1)))
    assert shard.cycle["bond"]["pending_push"] == "up"
    sent = []
    p.push_message = lambda **kw: sent.append(kw) or {"submitted": True}
    _wire(p, [], [])
    run(p._maybe_bond_analysis("default", shard))
    assert sent and shard.cycle["bond"]["pending_push"] == ""


def test_budget_and_daily_limit_pause_analysis(plugin_factory) -> None:
    p = plugin_factory()
    shard = p._current_shard()
    box = _wire(p, [("你好", "你好呀")], [])
    run(p._maybe_bond_analysis("default", shard))
    p._bond_cfg["daily_limit"] = 0
    box["turns"].append(("想你了", "我也是"))
    assert run(p._maybe_bond_analysis("default", shard)) == "limit"
    assert p._bond_view("default", shard)["status"] == "limit"
    assert box["calls"] == []
    p._bond_cfg["daily_limit"] = 50
    p._agent_tier_cfg["daily_budget"] = 5
    from forever_companion.core.state import tier_budget_spend
    for _ in range(5):
        tier_budget_spend(shard.cycle, str(p._today_str()))
    box["turns"].append(("抱抱", "嗯"))
    assert run(p._maybe_bond_analysis("default", shard)) == "budget"
    assert p._bond_view("default", shard)["status"] == "budget"


def test_disabled_capability_does_nothing(plugin_factory) -> None:
    p = plugin_factory()
    shard = p._current_shard()
    p._bond_cfg["enabled"] = False
    box = _wire(p, [("你好", "你好呀")], [])
    assert run(p._maybe_bond_analysis("default", shard)) == "disabled"
    assert "bond" not in shard.cycle
    view = p._bond_view("default", shard)
    assert view["enabled"] is False and view["source"] == "config_off"
    assert box["calls"] == []


# ---------- 面板入口 ----------


def test_route_entry_and_lock(plugin_factory) -> None:
    p = plugin_factory()
    shard = p._current_shard()
    res = run(p.bond_set_route(route="love"))
    assert res.value["route"] == "love" and shard.cycle["bond"]["side"] == ""
    assert str(run(p.bond_set_route(route="evil")).error) == "invalid_bond_route"
    shard.cycle["bond"] = state(closeness=80, tier=3, side="love", locked=True)
    assert str(run(p.bond_set_route(route="pure")).error) == "bond_route_locked"


def test_reset_and_clear_log_entries(plugin_factory) -> None:
    p = plugin_factory()
    shard = p._current_shard()
    shard.cycle["bond"] = state(closeness=50, tier=2, side="pure", mark="m",
                                events=[{"kind": "up", "ts": NOW}], reasons=[{"ts": NOW}])
    run(p.bond_clear_log())
    assert shard.cycle["bond"]["events"] == [] and shard.cycle["bond"]["tier"] == 2
    run(p.bond_reset())
    assert shard.cycle["bond"]["tier"] == 0 and shard.cycle["bond"]["mark"] == "m"


def test_reset_all_clears_bond(plugin_factory) -> None:
    p = plugin_factory()
    shard = p._current_shard()
    shard.cycle["bond"] = state(closeness=50, tier=2, side="pure")
    run(p.reset_all())
    assert "bond" not in p._current_shard().cycle


def test_update_settings_clamps_bond_fields(plugin_factory) -> None:
    p = plugin_factory()
    res = run(p.update_settings(bond_interval_minutes=1, bond_daily_limit=99))
    assert res.value["bond_interval_minutes"] == 5 and res.value["bond_daily_limit"] == 50
    assert p._settings_override["bond"] == {"interval_minutes": 5, "daily_limit": 50}


def test_dashboard_carries_bond_view(plugin_factory) -> None:
    p = plugin_factory()
    snap = run(p.dashboard())
    view = snap["bond"]
    assert view["enabled"] is True and view["tier"] == 0
    assert len(view["ladder"]) == len(B.LADDER)
    assert snap["settings"]["bond_interval_minutes"] == 7
