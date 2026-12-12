"""情绪系统（1.5.0 起暂停使用，独立存放，插件不导入本包）。

1.5.0 把情绪从主流程中抽离：插件不再计算心情、不注册情绪工具、面板不显示情绪页。
代码与已存的 ``mood@<角色>`` 数据都保留，以后需要时可以按下面的清单接回。

本包内容
--------
- ``affect.py``：连续心情（valence/arousal）衰减、动作冲量与语气积分的纯函数。
- ``actions.py``：``MoodActionsMixin``——9 个情绪工具（``mood_*``，不含手记）、
  supervise 到期收尾、冷战和好提醒、``lift_mood`` / ``set_mood`` 面板入口，
  以及 ``_PARKED_DEBUG_ENTRIES``（调试：设置/到期情绪）。
- ``tone_sense.py``：``ToneSenseService`` / ``ToneSenseMixin``——互动语气分析，
  以及 ``_PARKED_DEBUG_ENTRIES``（调试：立即分析语气）。
- ``intros.py``：``PARKED_INTROS``——mood_engine、tone_sense 两项能力介绍。

仍在主流程里、接回时直接复用的部分
--------------------------------
- ``core/state.py`` 的 ``_MoodState`` 与 ``mood@<角色>`` 存取；
  重置、清除孤儿角色、备份仍会处理这份数据。
- ``[mood]``、``[emotion_sense]`` 配置段与 ``[plugin.models.tone]`` 模型槽位（已标注暂停使用）。
- ``services/tone_slot.py`` 与面板里的模型槽位下拉选项（日记通道也在用）。
- i18n 中的 ``tools.mood_*``、``entries.lift_mood`` / ``set_mood`` / ``debug_emotion_sense`` 等键。

接回清单
--------
1. ``__init__.py``：把 ``MoodActionsMixin`` / ``ToneSenseMixin`` 加回 ``ForeverCompanionPlugin``
   的基类，并在 ``__init__`` 里创建 ``ToneSenseService``。SDK 按 ``type(self)`` 收集
   ``@llm_tool`` / ``@plugin_entry``，加回基类后工具与入口才会注册。
2. tick：恢复语气分析与情绪到期收尾的调用。
3. ``core/capabilities.py``：加回 mood 分组及 mood_engine / tone_sense 能力；
   ``core/intros.py`` 合并 ``PARKED_INTROS``。
4. ``mixins/debug_entries.py``：合并两个 ``_PARKED_DEBUG_ENTRIES``。
5. ``mixins/panel.py`` / ``mixins/dashboard.py``：恢复设置项、情绪 payload 与语气通道状态。
6. 面板 UI（情绪页、情绪摘要卡、语气统计、日记心情趋势）与对应 i18n 键在 1.5.0 中已删除，
   可从本地 git 提交 ``9a2a833``（1.4.8 快照）或
   ``backup/forever_companion_1.4.8_before_cycle_mood_refactor`` 找回；测试同样在那里。
"""
