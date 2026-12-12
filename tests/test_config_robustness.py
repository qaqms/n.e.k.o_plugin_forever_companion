"""读取侧配置容错 / 监督锁不阻塞 / 本机 HTTP 绕过系统代理。"""

import asyncio
import http.server
import threading
import time

import pytest
from forever_companion.core.state import _cfg_int


def run(coro):
    return asyncio.run(coro)


# ---------- _cfg_int ----------


@pytest.mark.parametrize(
    ("raw", "expected"),
    [(None, 3), ("", 3), ("3次", 3), ("abc", 3), (True, 3), ([1], 3), ("7", 7), (7.9, 7), (0, 1), (999, 50)],
)
def test_cfg_int_falls_back_and_clamps(raw, expected) -> None:
    assert _cfg_int({"k": raw}, "k", 3, lo=1, hi=50) == expected


def test_cfg_int_tolerates_non_dict_section() -> None:
    assert _cfg_int(None, "k", 5) == 5


# ---------- 手改配置写坏值：tick 链路不再抛异常 ----------


def test_bad_inject_interval_n_does_not_raise(plugin_factory) -> None:
    p = plugin_factory({"inject_mode": "interval_n", "inject_interval_n": "3次"})
    p._activity_override = {"idle": 3600, "privacy": "visible"}
    # 坏值回落默认 3：前两条不注入，第三条注入
    assert run(p._handle_new_user_message(1.0, "你好")) is False
    assert run(p._handle_new_user_message(2.0, "你好")) is False
    assert run(p._handle_new_user_message(3.0, "你好")) is True


def test_inject_interval_matches_snapshot_when_above_limit(plugin_factory) -> None:
    p = plugin_factory({"inject_mode": "interval_n", "inject_interval_n": 999})
    shard = p._current_shard()
    interval = p._settings_snapshot()["inject_interval_n"]
    assert interval == 50
    for _ in range(interval - 1):
        assert p._should_inject(shard, "hello") is False
    assert p._should_inject(shard, "hello") is True


def test_legacy_cycle_keys_in_config_are_ignored(plugin_factory) -> None:
    """1.5.0 移除周期：旧配置里残留的周期键（含坏值）不报错、不进设置快照。"""
    p = plugin_factory(
        {
            "anchor_date": "",
            "auto_derive": True,
            "cycle_length": "28days",
            "period_length": [],
            "ovulation_day": True,
            "ovulation_window": float("inf"),
            "phases": {"menstrual": {"prompt": "旧文案"}},
        }
    )
    snapshot = p._settings_snapshot()
    for key in ("anchor_date", "auto_derive", "cycle_length", "period_length", "ovulation_day", "ovulation_window"):
        assert key not in snapshot
    assert run(p.tick()).value["injected"] is False


def test_settings_snapshot_tolerates_bad_values(plugin_factory) -> None:
    p = plugin_factory({"inject_interval_n": "abc"})
    snap = p._settings_snapshot()
    assert snap["inject_interval_n"] == 3


def test_infinite_timeout_does_not_interrupt_supervision(plugin_factory, monkeypatch) -> None:
    p = plugin_factory(None, {"open_action_timeout_minutes": float("inf")})
    shard = p._current_shard()
    shard.mood.action = "seek_harbor"
    shard.mood.started_at = time.time()
    sync_calls = []

    async def sync():
        sync_calls.append(True)

    monkeypatch.setattr(p, "_maybe_sync_proactive_pause", sync)
    run(p._supervise_once())
    assert sync_calls == [True]
    assert not p._supervise_lock.locked()


# ---------- 监督锁：被占用时立即跳过，不阻塞事件循环 ----------


def test_supervise_skips_immediately_when_lock_held(plugin_factory) -> None:
    p = plugin_factory()
    assert p._supervise_lock.acquire(blocking=False)
    try:
        started = time.monotonic()
        run(p._supervise_once())
        assert time.monotonic() - started < 1.0
    finally:
        p._supervise_lock.release()
    # 锁释放后照常可再次进入
    run(p._supervise_once())
    assert not p._supervise_lock.locked()


# ---------- 本机 HTTP：不受系统代理环境变量影响 ----------


class _JsonHandler(http.server.BaseHTTPRequestHandler):
    def do_GET(self):  # noqa: N802 - stdlib 约定
        body = b'{"ok": true}'
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, format, *args):  # noqa: A002 - 签名须与基类一致
        pass


def test_proactive_http_bypasses_system_proxy(plugin_factory, monkeypatch) -> None:
    server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), _JsonHandler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        # 指向一个不存在的代理：默认 urlopen 会转发给它而失败
        for name in ("HTTP_PROXY", "http_proxy", "HTTPS_PROXY", "https_proxy"):
            monkeypatch.setenv(name, "http://127.0.0.1:9")
        for name in ("NO_PROXY", "no_proxy"):
            monkeypatch.delenv(name, raising=False)
        p = plugin_factory()
        p._proactive_api_base_cache = f"http://127.0.0.1:{server.server_address[1]}"
        # conftest 在实例上桩掉了 _proactive_http，这里直接调类上的真实实现
        payload = run(type(p)._proactive_http(p, "GET", "/api/tools"))
        assert payload == {"ok": True}
    finally:
        server.shutdown()
        server.server_close()
