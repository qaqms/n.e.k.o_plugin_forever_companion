"""1.5.0：情绪系统暂停使用后的边界测试。

- 插件主流程不导入 ``mood`` 包，情绪工具与入口都不注册；她的手记（mood_drift_bottle）照常可用。
- 暂停的 ``mood`` 包本身仍可导入，纯函数行为不变，便于以后接回。
"""

import math
import pathlib

ROOT = pathlib.Path(__file__).resolve().parents[1]


def test_main_code_does_not_import_parked_mood_package() -> None:
    offenders = []
    for path in ROOT.rglob("*.py"):
        parts = set(path.relative_to(ROOT).parts)
        if parts & {".venv", "tests", "mood", "tools"}:
            continue
        text = path.read_text(encoding="utf-8")
        if "from .mood" in text or "from ..mood" in text or "import mood" in text:
            offenders.append(str(path.relative_to(ROOT)))
    assert offenders == []


def test_plugin_class_has_no_mood_mixins(tm) -> None:
    bases = {cls.__name__ for cls in tm.ForeverCompanionPlugin.__mro__}
    assert "MoodActionsMixin" not in bases
    assert "ToneSenseMixin" not in bases
    assert "DiaryToolsMixin" in bases


def test_mood_tools_are_not_defined_on_plugin(tm) -> None:
    attrs = set(dir(tm.ForeverCompanionPlugin))
    for name in ("tool_cold_violence", "tool_feeling_better", "tool_spring_tide"):
        assert name not in attrs
    assert "tool_write_diary" in attrs


def test_parked_affect_math_still_works() -> None:
    from forever_companion.core.state import _MoodState
    from forever_companion.mood.affect import _apply_affect_impulse, _current_affect, normalize_tone_signal

    mood = _MoodState()
    assert _current_affect(mood, now=1000.0, arousal_baseline=0.35) == (0.0, 0.35)
    _apply_affect_impulse(mood, 0.5, 0.5, now=1000.0, arousal_baseline=0.35)
    v, a = _current_affect(mood, now=1000.0, arousal_baseline=0.35)
    assert math.isclose(v, 0.5) and math.isclose(a, 0.85)
    v2, a2 = _current_affect(mood, now=1000.0 + 3600, arousal_baseline=0.35)
    assert 0 < v2 < v and 0.35 < a2 < a
    assert normalize_tone_signal("happy", 0.9) is not None
    assert normalize_tone_signal("nonsense", 0.9) is None


def test_parked_modules_import() -> None:
    import forever_companion.mood.actions as actions
    import forever_companion.mood.intros as intros
    import forever_companion.mood.tone_sense as tone_sense

    assert hasattr(actions, "MoodActionsMixin")
    assert hasattr(tone_sense, "ToneSenseService")
    assert set(intros.PARKED_INTROS) == {"mood_engine", "tone_sense"}
