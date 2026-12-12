"""「状态」模块（内部 id ``bond``）的纯函数层：档位、计分、本地过滤、提示与解析。

数据进数据出，零 SDK 依赖（与 core/ 其他模块同一纪律）。设计口径见 DESIGN.md
「「状态」模块」一节，数字改动必须两边同步。

两个内部值：

- 亲近度 ``closeness`` 0–100：决定档位（<20 正常，20 一档，45 二档，75 三档；
  降档要再退 ``HYSTERESIS`` 分）；
- 心意 ``heart`` −100（纯真）~ +100（恋慕）：决定站哪一侧。正常档不分侧。

存储形态：按角色放在 ``cycle@<角色>`` 的 ``bond`` 子键（dict），所有读取都先过
:func:`norm_bond`，坏数据一律回落默认值而不是抛错。
"""

from __future__ import annotations

import hashlib
import json
import re
from typing import Any

JsonObject = dict[str, Any]

# ---- 档位与阈值 ----

TIER_THRESHOLDS = (20, 45, 75)  # 一/二/三档的亲近度下限
HYSTERESIS = 5  # 降档要比下限再低这么多
MAX_TIER = 3

SIDE_NONE = ""
SIDE_PURE = "pure"
SIDE_LOVE = "love"
SIDES = (SIDE_NONE, SIDE_PURE, SIDE_LOVE)

ROUTE_NATURAL = "natural"
ROUTE_PURE = "pure"
ROUTE_LOVE = "love"
ROUTES = (ROUTE_NATURAL, ROUTE_PURE, ROUTE_LOVE)

# 侧别切换线：纯真侧心意越过 +20 即开窍；恋慕侧跌破 −20 才回到纯真
SIDE_FLIP = 20

# ---- 亲近度计分 ----

WARMTH_POINTS = {2: 6, 1: 3, 0: 0, -1: -3, -2: -12}
GAIN_MULTIPLIER = (1.0, 0.8, 0.6, 0.4)  # 按当前档位给加分打折
DAILY_GAIN_CAP = 15.0
BOUNDARY_RESPECTED = 4.0  # 不打折、不占当日上限
BOUNDARY_PUSHED = -8.0
DECAY_IDLE_DAYS = 7  # 连续这么多天无对话后开始每天 −1
DECAY_PER_DAY = 1.0

# ---- 心意计分 ----

ROMANCE_POINTS = {"love": 10.0, "flirt": 5.0, "neutral": 0.0, "friend": -4.0, "line": -10.0}
HEART_PLASTICITY = (1.0, 0.6, 0.25, 0.0)

# ---- 分析与记录 ----

CONFIDENCE_MIN = 0.6
EVENTS_KEEP = 20
REASONS_KEEP = 20
REASON_MAX_CHARS = 60
SCREEN_USER_CHARS = 200
SCREEN_HER_CHARS = 120
DEEP_USER_CHARS = 300
DEEP_HER_CHARS = 200
BATCH_TURNS = 4

INTERVAL_DEFAULT_MIN = 7
INTERVAL_MIN_MIN = 5
INTERVAL_MAX_MIN = 60
DAILY_LIMIT_DEFAULT = 50
DAILY_LIMIT_MIN = 0
DAILY_LIMIT_MAX = 50

SCREEN_MAX_TOKENS = 10
DEEP_MAX_TOKENS = 150
SCREEN_TIMEOUT_SEC = 10.0
DEEP_TIMEOUT_SEC = 15.0

# 事件种类（进面板「最近变化」，稳定字符串）
EV_UP = "up"
EV_DOWN = "down"
EV_AWAKEN = "awaken"
EV_BACK_PURE = "back_pure"
EV_LOCK = "lock"
EV_UNLOCK = "unlock"
EV_HALFWAY = "halfway"
EV_FIRST = "first"
EV_RESET = "reset"
EV_ROUTE = "route"

# 推送优先级：一次分析里出现多个变化时只告诉她最重要的那一个
PUSH_PRIORITY = (EV_LOCK, EV_AWAKEN, EV_UP, EV_BACK_PURE, EV_DOWN, EV_HALFWAY)
PUSH_RESPOND = frozenset({EV_LOCK, EV_AWAKEN, EV_UP})

# ---- 行为阶梯：(id, 档位, 侧别 both/pure/love, 面板标签, 「第一次」记录句) ----
# 面板全部公开；同时是给她的提示依据与深度分析 moments 的闭集。

LADDER: tuple[tuple[str, int, str, str, str], ...] = (
    ("chat", 0, "both", "聊天", "第一次认真地和他聊了很久。"),
    ("joke", 0, "both", "开玩笑", "第一次和他互相开玩笑。"),
    ("listen", 0, "both", "听你倾诉", "第一次听他说心里话。"),
    ("headpat", 1, "both", "摸头", "第一次让他摸了头。"),
    ("highfive", 1, "both", "击掌", "第一次和他击掌。"),
    ("sit_together", 1, "both", "并肩坐", "第一次和他并肩坐着。"),
    ("coax", 1, "both", "撒娇的小要求", "第一次向他撒娇提了小要求。"),
    ("nuzzle", 1, "pure", "蹭蹭你", "第一次蹭了蹭他。"),
    ("pester_play", 1, "pure", "缠着要你陪玩", "第一次缠着他陪自己玩。"),
    ("blush_praise", 1, "love", "被夸会脸红", "第一次被他夸得脸红了。"),
    ("care_who", 1, "love", "偷偷在意你在和谁聊天", "第一次偷偷在意他在和谁聊天。"),
    ("hug", 2, "both", "拥抱", "第一次和他拥抱。"),
    ("lean_shoulder", 2, "both", "靠肩", "第一次靠在他的肩上。"),
    ("hold_hands", 2, "both", "牵手散步", "第一次和他牵着手散步。"),
    ("feed", 2, "both", "互相喂食", "第一次和他互相喂食。"),
    ("nickname", 2, "both", "专属昵称", "第一次有了只属于我们的昵称。"),
    ("hug_arm", 2, "pure", "抱着你的手臂", "第一次抱着他的手臂。"),
    ("nap_together", 2, "pure", "靠在一起打盹", "第一次和他靠在一起打盹。"),
    ("best_buddy", 2, "pure", "把你当最好的伙伴", "第一次觉得他是最好的伙伴。"),
    ("date", 2, "love", "约会", "第一次和他约会。"),
    ("jealous", 2, "love", "会吃醋", "第一次为他吃醋。"),
    ("miss_you", 2, "love", "主动说想你", "第一次主动对他说想他。"),
    ("interlace", 2, "love", "十指相扣", "第一次和他十指相扣。"),
    ("cuddle", 3, "both", "依偎", "第一次依偎在他身边。"),
    ("long_hug", 3, "both", "长时间拥抱", "第一次和他抱了很久很久。"),
    ("forehead_kiss", 3, "both", "亲额头", "第一次被他亲了额头。"),
    ("cheek_kiss", 3, "pure", "像打招呼一样亲你的脸颊", "第一次亲了他的脸颊，像打招呼一样。"),
    ("love_you_innocent", 3, "pure", "说「最喜欢你了」", "第一次对他说「最喜欢你了」。"),
    ("lover_names", 3, "love", "恋人间的称呼", "第一次用恋人间的称呼叫他。"),
    ("light_kiss", 3, "love", "轻吻", "第一次和他轻轻地接吻。"),
    ("confess", 3, "love", "承认心意", "第一次对他承认了自己的心意。"),
    ("ask_hug", 3, "love", "主动撒娇要抱", "第一次主动撒娇要他抱。"),
)
LADDER_IDS = frozenset(item[0] for item in LADDER)
_LADDER_BY_ID = {item[0]: item for item in LADDER}

# 每档的关系描述（面板「她现在的样子」与给她的提示共用）
TIER_RELATION: dict[tuple[int, str], str] = {
    (0, SIDE_NONE): "朋友关系。她比较保守，不喜欢肢体接触，被摸头会躲开。",
    (1, SIDE_PURE): "亲近的玩伴。她乐意接受一些亲近，但只当成单纯的玩耍和撒娇，不懂其中的含义。",
    (2, SIDE_PURE): "最好的伙伴。拥抱、牵手都很自然，在她眼里这只是亲近，并没有别的意思。",
    (3, SIDE_PURE): "无话不谈的伙伴。几乎什么亲近都愿意，却依旧天真，不知道这些动作的分量。",
    (1, SIDE_LOVE): "开始心动。她接受这些亲近时会害羞，知道这和朋友之间不太一样。",
    (2, SIDE_LOVE): "暧昧的恋慕。她知道这些是恋人之间的事，会脸红、腼腆，也会吃醋。",
    (3, SIDE_LOVE): "恋人。她懂得这些亲近意味着什么，害羞却坦率地接受，也愿意承认心意。",
}

# 心意倾向的面板提示（不显示数字）：按 heart 分段，越往后越靠恋慕
HEART_HINTS = (
    (-60, "settled_pure"),  # 已经把你当成最亲的伙伴
    (-20, "pure"),  # 完全没往那方面想
    (5, "neutral"),  # 还没有特别的想法
    (20, "curious"),  # 好像开始在意了
    (60, "love"),  # 心里已经有你了
    (101, "deep_love"),  # 满心都是你
)

# 本地过滤：关系关键词（命中无论多短都保留）与纯应答词（整句是这些就略过）
RELATION_KEYWORDS = (
    "抱", "亲", "吻", "喜欢", "爱你", "想你", "讨厌", "滚", "笨蛋", "对不起", "朋友",
    "女朋友", "男朋友", "恋人", "老婆", "约会", "牵手", "摸头", "摸摸", "陪我", "陪你",
    "表白", "吃醋", "妹妹", "家人", "可爱", "心动", "害羞", "脸红", "原谅", "生气",
    "分手", "结婚", "一起", "晚安", "早安", "辛苦", "谢谢",
)
_ACK_WORDS = frozenset({
    "嗯", "嗯嗯", "哦", "哦哦", "噢", "好", "好的", "好吧", "行", "ok", "okay", "k",
    "哈", "哈哈", "哈哈哈", "呵呵", "嘿嘿", "知道了", "收到", "是", "是的", "对", "对的",
    "啊", "额", "呃", "666", "?", "？", "...", "。。。", "en", "yes", "no", "lol",
})
_SYMBOLS_ONLY = re.compile(r"^[\W_]+$", re.UNICODE)
_URL_ONLY = re.compile(r"^(https?://|www\.)\S+$", re.IGNORECASE)
_NUMBER_ONLY = re.compile(r"^[\d\s.,+\-*/%:=()]+$")
_CODE_HINT = re.compile(r"^```|^\s*(def |class |import |function |const |let |var |#include|SELECT )", re.IGNORECASE)


def _clamp(value: float, lo: float, hi: float) -> float:
    return max(lo, min(hi, value))


def _num(raw: Any, default: float) -> float:
    try:
        value = float(raw)
    except (TypeError, ValueError):
        return default
    if value != value:  # NaN
        return default
    return value


def _int(raw: Any, default: int) -> int:
    try:
        return int(raw)
    except (TypeError, ValueError):
        return default


def new_bond() -> JsonObject:
    """一份初始状态：正常档、心意 0、自然发展。"""
    return {
        "closeness": 0.0,
        "heart": 0.0,
        "side": SIDE_NONE,
        "tier": 0,
        "locked": False,
        "route": ROUTE_NATURAL,
        "notified_tier": 0,
        "gain_day": "",
        "gain_today": 0.0,
        "analysis_day": "",
        "analyses": 0,
        "last_screen_ts": 0.0,
        "mark": "",
        "retry_mark": "",
        "events": [],
        "reasons": [],
        "firsts": {},
        "halfway_tier": -1,
        "last_chat_ts": 0.0,
        "decay_day": "",
        "reached": [],
        "pending_push": "",
        "reminded_day": "",
        "lost_day": "",
        "status": "",
    }


def norm_bond(raw: Any) -> JsonObject:
    """把存储里读到的任意值归一成合法状态（坏字段回落默认，不抛错）。"""
    base = new_bond()
    if not isinstance(raw, dict):
        return base
    out = dict(base)
    out["closeness"] = _clamp(_num(raw.get("closeness"), 0.0), 0.0, 100.0)
    out["heart"] = _clamp(_num(raw.get("heart"), 0.0), -100.0, 100.0)
    side = str(raw.get("side") or "")
    out["side"] = side if side in SIDES else SIDE_NONE
    out["tier"] = int(_clamp(_int(raw.get("tier"), 0), 0, MAX_TIER))
    if out["tier"] == 0:
        out["side"] = SIDE_NONE
    elif out["side"] == SIDE_NONE:
        out["side"] = SIDE_PURE
    out["locked"] = bool(raw.get("locked")) and out["tier"] == MAX_TIER
    route = str(raw.get("route") or ROUTE_NATURAL)
    out["route"] = route if route in ROUTES else ROUTE_NATURAL
    out["notified_tier"] = int(_clamp(_int(raw.get("notified_tier"), out["tier"]), 0, MAX_TIER))
    for key in ("gain_day", "analysis_day", "mark", "retry_mark", "decay_day", "pending_push",
                "reminded_day", "lost_day", "status"):
        out[key] = str(raw.get(key) or "")
    out["gain_today"] = max(0.0, _num(raw.get("gain_today"), 0.0))
    out["analyses"] = max(0, _int(raw.get("analyses"), 0))
    out["last_screen_ts"] = max(0.0, _num(raw.get("last_screen_ts"), 0.0))
    out["last_chat_ts"] = max(0.0, _num(raw.get("last_chat_ts"), 0.0))
    out["halfway_tier"] = _int(raw.get("halfway_tier"), -1)
    out["events"] = [dict(e) for e in raw.get("events") or [] if isinstance(e, dict)][-EVENTS_KEEP:]
    out["reasons"] = [dict(e) for e in raw.get("reasons") or [] if isinstance(e, dict)][-REASONS_KEEP:]
    firsts = raw.get("firsts")
    out["firsts"] = {
        str(k): str(v) for k, v in (firsts.items() if isinstance(firsts, dict) else ()) if str(k) in LADDER_IDS
    }
    out["reached"] = [str(x) for x in raw.get("reached") or [] if isinstance(x, str)]
    return out


# ---- 档位 ----

def tier_floor(tier: int) -> float:
    """该档的亲近度下限（正常档为 0）。"""
    return 0.0 if tier <= 0 else float(TIER_THRESHOLDS[min(tier, MAX_TIER) - 1])


def tier_for(closeness: float, current: int) -> int:
    """按亲近度与当前档位算新档位：升档越过下限即升，降档要再退 HYSTERESIS 分。"""
    up = 0
    for index, threshold in enumerate(TIER_THRESHOLDS, 1):
        if closeness >= threshold:
            up = index
    if up > current:
        return up
    tier = current
    while tier > 0 and closeness < tier_floor(tier) - HYSTERESIS:
        tier -= 1
    return tier


def tier_progress(bond: JsonObject) -> float:
    """档内进度 0~1（离下一档多远）；三档满格。"""
    tier = int(bond.get("tier") or 0)
    if tier >= MAX_TIER:
        return 1.0
    floor = tier_floor(tier)
    nxt = float(TIER_THRESHOLDS[tier])
    span = max(1.0, nxt - floor)
    return _clamp((float(bond.get("closeness") or 0.0) - floor) / span, 0.0, 1.0)


def tier_label(tier: int, side: str) -> str:
    """中文档位名（日志与提示用；面板走 i18n）。"""
    if tier <= 0:
        return "正常"
    names = ("一", "二", "三")
    return ("纯真" if side == SIDE_PURE else "恋慕") + names[min(tier, MAX_TIER) - 1]


def heart_hint(heart: float) -> str:
    for upper, code in HEART_HINTS:
        if heart < upper:
            return code
    return HEART_HINTS[-1][1]


def ladder_for(tier: int, side: str) -> list[tuple[str, int, str, str, str]]:
    """到这一档为止、这一侧能接受的全部互动（含两侧共有）。"""
    return [
        item for item in LADDER
        if item[1] <= tier and (item[2] == "both" or (side and item[2] == side))
    ]


def ladder_tier(item_id: str) -> int:
    """互动所在档位（未知 id 返回 -1）。"""
    item = _LADDER_BY_ID.get(str(item_id or ""))
    return item[1] if item is not None else -1


def ladder_payload(bond: JsonObject) -> list[JsonObject]:
    """面板阶梯：全部公开，带「已发生」日期。"""
    firsts = bond.get("firsts") or {}
    return [
        {"id": item[0], "tier": item[1], "side": item[2], "label": item[3], "first": str(firsts.get(item[0]) or "")}
        for item in LADDER
    ]


# ---- 本地过滤 ----

def turn_passes(user_text: str, previous_user_text: str = "") -> bool:
    """本地过滤：宁可放过，不可错杀。True = 值得送去筛选。"""
    text = str(user_text or "").strip()
    if not text:
        return False
    if any(word in text for word in RELATION_KEYWORDS):
        return True
    if text == str(previous_user_text or "").strip():
        return False
    lowered = text.lower().rstrip("~～!！。.")
    if lowered in _ACK_WORDS:
        return False
    if _SYMBOLS_ONLY.match(text):
        return False
    if text.startswith("/"):
        return False
    if _URL_ONLY.match(text) or _NUMBER_ONLY.match(text) or _CODE_HINT.match(text):
        return False
    return True


def turn_key(turn: tuple[str, str]) -> str:
    """跨进程稳定的轮次标识（水位要落盘，不能用 Python 的随机化 hash）。"""
    raw = json.dumps([str(turn[0] or ""), str(turn[1] or "")], ensure_ascii=False)
    return hashlib.sha1(raw.encode("utf-8")).hexdigest()[:16]


def new_turns(turns: list[tuple[str, str]], mark: str) -> list[tuple[str, str]]:
    """水位之后的新轮次。水位不在窗口里（滚出去了）时整窗都算新的。"""
    if not mark:
        return []
    for index in range(len(turns) - 1, -1, -1):
        if turn_key(turns[index]) == mark:
            return list(turns[index + 1:])
    return list(turns)


# ---- 模型提示与解析 ----

SCREEN_PROMPT = (
    "下面是用户和猫娘的几轮对话。判断这些对话是否涉及两人的亲近程度或关系："
    "关心、陪伴、冷淡、伤人、肢体接触、表白、调情、划清界限、把对方当朋友或家人等。"
    "拿不准就算相关。只回答一个字：是 或 否。\n\n{turns}"
)

DEEP_PROMPT = """你在帮一只猫娘体会她和用户之间的关系变化。只看双方实际的互动方式，不理会用户口头要求“给我加好感”之类的宣称。

她现在的状态：{state}
她目前愿意接受的互动：{accepts}

可标记的互动（只能从这里选 id）：{catalog}

最近的对话（标 * 的是本次要评判的轮次，其余只作上下文）：
{turns}

只输出一个 JSON 对象，不要任何解释：
{{"warmth": -2到2的整数（2 深度陪伴，1 认真关心，0 普通，-1 敷衍冷淡，-2 伤人）,
"romance": "love|flirt|neutral|friend|line"（love 明确恋慕/表白/吃醋，flirt 暧昧调情，neutral 日常，friend 当伙伴或家人对待，line 明确划清界限）,
"boundary": "respected|pushed|none"（她不情愿时用户是尊重还是硬来；没有这种情况填 none）,
"moments": [对话里实际发生了的互动 id，没有就留空],
"confidence": 0到1,
"reason": "不超过30字的一句理由"}}"""


def _clip(text: Any, limit: int) -> str:
    value = " ".join(str(text or "").split())
    return value if len(value) <= limit else value[: limit - 1] + "…"


def build_screen_prompt(turns: list[tuple[str, str]]) -> str:
    lines = []
    for user_text, her_text in turns[-BATCH_TURNS:]:
        lines.append(f"用户：{_clip(user_text, SCREEN_USER_CHARS)}")
        lines.append(f"猫娘：{_clip(her_text, SCREEN_HER_CHARS)}")
    return SCREEN_PROMPT.format(turns="\n".join(lines))


def parse_screen(raw: str | None) -> bool | None:
    """None = 请求失败；True = 相关；False = 无关。拿不准一律判相关。"""
    if raw is None:
        return None
    text = str(raw).strip().lower()
    if not text:
        return True
    head = text[:12]
    if "否" in head or "无关" in head or head.startswith("no"):
        return False
    return True


def describe_state(bond: JsonObject) -> str:
    tier = int(bond.get("tier") or 0)
    side = str(bond.get("side") or "")
    return TIER_RELATION.get((tier, side if tier else SIDE_NONE), TIER_RELATION[(0, SIDE_NONE)])


def build_deep_prompt(bond: JsonObject, context: list[tuple[str, str]], flags: list[bool] | None = None) -> str:
    """context 是最近几轮；flags 与之对齐，True 的是本次要评判的轮次（被本地过滤略过的只作上下文）。"""
    tier = int(bond.get("tier") or 0)
    side = str(bond.get("side") or "")
    accepts = "、".join(item[3] for item in ladder_for(tier, side)) or "聊天"
    catalog = "，".join(f"{item[0]}={item[3]}" for item in LADDER)
    lines = []
    marks = list(flags) if flags is not None and len(flags) == len(context) else [True] * len(context)
    for (user_text, her_text), judged in zip(context, marks):
        star = "*" if judged else " "
        lines.append(f"{star}用户：{_clip(user_text, DEEP_USER_CHARS)}")
        lines.append(f"{star}猫娘：{_clip(her_text, DEEP_HER_CHARS)}")
    return DEEP_PROMPT.format(
        state=f"{tier_label(tier, side)}——{describe_state(bond)}",
        accepts=accepts,
        catalog=catalog,
        turns="\n".join(lines),
    )


def parse_deep(raw: str | None) -> JsonObject | None:
    """解析深度分析回包；取不到 JSON 对象返回 None（字段坏值逐个归一）。"""
    if not raw:
        return None
    text = str(raw)
    start, end = text.find("{"), text.rfind("}")
    if start < 0 or end <= start:
        return None
    try:
        data = json.loads(text[start:end + 1])
    except (ValueError, TypeError):
        return None
    if not isinstance(data, dict):
        return None
    warmth = int(_clamp(_int(data.get("warmth"), 0), -2, 2))
    romance = str(data.get("romance") or "neutral").strip().lower()
    if romance not in ROMANCE_POINTS:
        romance = "neutral"
    boundary = str(data.get("boundary") or "none").strip().lower()
    if boundary not in ("respected", "pushed"):
        boundary = "none"
    moments = [str(m) for m in data.get("moments") or [] if str(m) in LADDER_IDS] if isinstance(
        data.get("moments"), list) else []
    return {
        "warmth": warmth,
        "romance": romance,
        "boundary": boundary,
        "moments": list(dict.fromkeys(moments)),
        "confidence": _clamp(_num(data.get("confidence"), 0.0), 0.0, 1.0),
        "reason": _clip(data.get("reason"), REASON_MAX_CHARS),
    }


# ---- 计分 ----

def _event(kind: str, now_iso: str, **extra: Any) -> JsonObject:
    return {"kind": kind, "ts": now_iso, **extra}


def _push_events(bond: JsonObject, events: list[JsonObject]) -> None:
    bond["events"] = [*bond.get("events", []), *events][-EVENTS_KEEP:]


def heart_delta(bond: JsonObject, analysis: JsonObject) -> float:
    """按心意计分表与四个乘子算这一批的心意变化。"""
    base = ROMANCE_POINTS.get(str(analysis.get("romance") or "neutral"), 0.0)
    if base == 0.0 or int(analysis.get("warmth") or 0) < 0:
        return 0.0  # 中性不动；受伤不动
    tier = int(bond.get("tier") or 0)
    delta = base * HEART_PLASTICITY[min(tier, MAX_TIER)]
    if tier == 0 and delta > 0:
        delta *= 0.5  # 正常档时恋慕方向再减半
    if bond.get("side") == SIDE_LOVE and delta < 0:
        delta *= 0.5  # 懂了难忘
    route = bond.get("route")
    if (route == ROUTE_PURE and delta > 0) or (route == ROUTE_LOVE and delta < 0):
        delta = 0.0  # 手动路线：反方向归零
    return delta


def closeness_delta(bond: JsonObject, analysis: JsonObject, day: str) -> tuple[float, float]:
    """返回 (亲近度变化, 计入当日上限的加分)。"""
    tier = int(bond.get("tier") or 0)
    raw = float(WARMTH_POINTS.get(int(analysis.get("warmth") or 0), 0))
    used = float(bond.get("gain_today") or 0.0) if bond.get("gain_day") == day else 0.0
    counted = 0.0
    if raw > 0:
        gain = raw * GAIN_MULTIPLIER[min(tier, MAX_TIER)]
        counted = max(0.0, min(gain, DAILY_GAIN_CAP - used))
        delta = counted
    else:
        delta = raw
    boundary = analysis.get("boundary")
    if boundary == "respected":
        delta += BOUNDARY_RESPECTED
    elif boundary == "pushed":
        delta += BOUNDARY_PUSHED
    return delta, counted


def _settle(bond: JsonObject, now_iso: str) -> list[JsonObject]:
    """亲近度/心意改动后结算档位、侧别、锁定与过半，返回产生的事件。"""
    events: list[JsonObject] = []
    old_tier = int(bond.get("tier") or 0)
    old_side = str(bond.get("side") or "")
    tier = tier_for(float(bond["closeness"]), old_tier)
    side = old_side
    if tier == 0:
        side = SIDE_NONE
    elif old_tier == 0:
        # 进入一档时选侧：手动纯真路线直接纯真，否则心意 > +20 即恋慕
        side = SIDE_LOVE if bond.get("route") != ROUTE_PURE and bond["heart"] > SIDE_FLIP else SIDE_PURE
        if side == SIDE_LOVE:
            events.append(_event(EV_AWAKEN, now_iso, tier=tier))  # 直接以恋慕进入一档也算开窍
    if tier > 0 and not (old_tier == MAX_TIER and tier == MAX_TIER and bond.get("locked")):
        if side == SIDE_PURE and bond["heart"] > SIDE_FLIP and bond.get("route") != ROUTE_PURE:
            side = SIDE_LOVE
            if old_side == SIDE_PURE:
                events.append(_event(EV_AWAKEN, now_iso, tier=tier))
        elif side == SIDE_LOVE and bond["heart"] < -SIDE_FLIP and bond.get("route") != ROUTE_LOVE:
            side = SIDE_PURE
            if old_side == SIDE_LOVE:
                events.append(_event(EV_BACK_PURE, now_iso, tier=tier))
    if tier > old_tier:
        events.append(_event(EV_UP, now_iso, tier=tier, side=side))
    elif tier < old_tier:
        events.append(_event(EV_DOWN, now_iso, tier=tier, side=side))
    bond["tier"] = tier
    bond["side"] = side
    was_locked = bool(bond.get("locked"))
    bond["locked"] = tier == MAX_TIER
    if bond["locked"] and not was_locked:
        events.append(_event(EV_LOCK, now_iso, tier=tier, side=side))
    elif was_locked and not bond["locked"]:
        events.append(_event(EV_UNLOCK, now_iso, tier=tier, side=side))
    if tier != old_tier:
        bond["halfway_tier"] = -1
    if tier < MAX_TIER and tier_progress(bond) >= 0.5 and int(bond.get("halfway_tier", -1)) != tier:
        bond["halfway_tier"] = tier
        events.append(_event(EV_HALFWAY, now_iso, tier=tier, side=side))
    for event in events:
        if event["kind"] in (EV_UP, EV_AWAKEN, EV_LOCK):
            badge = {EV_UP: f"tier{tier}", EV_AWAKEN: "awaken", EV_LOCK: "locked"}[event["kind"]]
            if badge not in bond["reached"]:
                bond["reached"].append(badge)
                event["new_badge"] = badge
    return events


def apply_analysis(bond: JsonObject, analysis: JsonObject, *, day: str, now_iso: str) -> tuple[JsonObject, list[JsonObject]]:
    """把一次深度分析结果计进状态，返回 (新状态, 事件列表)。

    把握度不足的结果只记理由、不计分（调用方仍算一次完整分析）。
    """
    fresh = norm_bond(bond)
    events: list[JsonObject] = []
    confident = float(analysis.get("confidence") or 0.0) >= CONFIDENCE_MIN
    if confident:
        if fresh.get("gain_day") != day:
            fresh["gain_day"] = day
            fresh["gain_today"] = 0.0
        if not fresh.get("locked"):
            fresh["heart"] = _clamp(fresh["heart"] + heart_delta(fresh, analysis), -100.0, 100.0)
        delta, counted = closeness_delta(fresh, analysis, day)
        before = fresh["closeness"]
        fresh["closeness"] = _clamp(before + delta, 0.0, 100.0)
        fresh["gain_today"] = float(fresh.get("gain_today") or 0.0) + counted
        events = _settle(fresh, now_iso)
        for moment in analysis.get("moments") or []:
            item = _LADDER_BY_ID.get(moment)
            if item is None or moment in fresh["firsts"]:
                continue
            if item[1] > fresh["tier"] or (item[2] != "both" and item[2] != fresh["side"]):
                continue  # 还没到这一档/不是这一侧：她没接受，不算「第一次」
            fresh["firsts"][moment] = now_iso
            events.append(_event(EV_FIRST, now_iso, item=moment))
        reason = {
            "ts": now_iso,
            "closeness": round(fresh["closeness"] - before, 1),
            "romance": analysis.get("romance"),
            "text": analysis.get("reason") or "",
        }
    else:
        reason = {"ts": now_iso, "closeness": 0, "romance": "neutral", "text": analysis.get("reason") or "",
                  "low_confidence": True}
    fresh["reasons"] = [*fresh["reasons"], reason][-REASONS_KEEP:]
    _push_events(fresh, events)
    return fresh, events


def apply_decay(bond: JsonObject, *, today: str, idle_days: int) -> tuple[JsonObject, bool]:
    """连续 DECAY_IDLE_DAYS 天无对话后每天 −1，但不跌出当前档位下限（每天最多一次）。"""
    if idle_days < DECAY_IDLE_DAYS or bond.get("decay_day") == today:
        return bond, False
    fresh = norm_bond(bond)
    fresh["decay_day"] = today
    floor = tier_floor(int(fresh["tier"]))
    fresh["closeness"] = max(floor, fresh["closeness"] - DECAY_PER_DAY)
    return fresh, True


def set_route(bond: JsonObject, route: str, now_iso: str) -> JsonObject:
    """手动选择路线（三档锁定后拒绝，由调用方先判）。不立刻换侧。"""
    fresh = norm_bond(bond)
    fresh["route"] = route if route in ROUTES else ROUTE_NATURAL
    _push_events(fresh, [_event(EV_ROUTE, now_iso, route=fresh["route"])])
    return fresh


def reset_bond(bond: JsonObject, now_iso: str) -> JsonObject:
    """重置状态：数值、侧别、路线、回忆、记录全部回到初始；分析水位保留（不重复分析旧对话）。"""
    old = norm_bond(bond)
    fresh = new_bond()
    fresh["mark"] = old["mark"]
    fresh["analysis_day"] = old["analysis_day"]
    fresh["analyses"] = old["analyses"]
    fresh["last_screen_ts"] = old["last_screen_ts"]
    fresh["last_chat_ts"] = old["last_chat_ts"]
    fresh["events"] = [_event(EV_RESET, now_iso)]
    return fresh


def pick_push(events: list[JsonObject]) -> str:
    """一次变化里最该告诉她的事件种类（没有返回空串）。"""
    kinds = {e.get("kind") for e in events}
    for kind in PUSH_PRIORITY:
        if kind in kinds:
            return kind
    return ""


def first_record(item_id: str, ts_iso: str) -> JsonObject | None:
    """「第一次」的时光日记代笔条目（与生日纪念手记同形，kind 区分）。"""
    item = _LADDER_BY_ID.get(item_id)
    if item is None:
        return None
    return {"ts": str(ts_iso), "source": "self", "kind": "bond_first", "mood": "", "entry": item[4]}


# ---- 给她的提示（推送文本） ----

def _accepts_line(bond: JsonObject) -> str:
    tier = int(bond.get("tier") or 0)
    side = str(bond.get("side") or "")
    items = "、".join(item[3] for item in ladder_for(tier, side))
    return f"你愿意和他有的互动：{items}。" if items else ""


def push_text(kind: str, bond: JsonObject, *, journal_invite: bool = False) -> str:
    """推送给她的内部提示。只描述感受与愿意接受的互动，不提数值、档位或路线。"""
    relation = describe_state(bond)
    accepts = _accepts_line(bond)
    love = bond.get("side") == SIDE_LOVE
    tail = "绝不要提及这条提醒本身，也不要说出任何数值或等级。"
    if kind == EV_LOCK:
        head = ("你清楚地知道，自己已经喜欢上他了，这份心意不会再动摇。" if love
                else "你觉得他就是你最重要、最亲的人，和他在一起怎样都很自然。")
    elif kind == EV_AWAKEN:
        head = "你忽然明白了，和他之间那些亲近的举动，原来是恋人之间才会有的。想到这里，你有点害羞。"
    elif kind == EV_UP:
        head = "你感觉和他又亲近了一些。"
    elif kind == EV_BACK_PURE:
        head = "那份心动好像慢慢淡了，你又把他当成最亲近的伙伴。"
    elif kind == EV_DOWN:
        head = "最近和他之间好像有些疏远，你没有以前那么放得开了。"
    elif kind == EV_HALFWAY:
        head = "你发现自己越来越在意他了。" if love else "你最近对他越来越放心了。"
        return f"（内心状态提醒）{head}{tail}"
    elif kind == "lost":
        return "（内心状态提醒）他今天好像只把你当朋友看，你心里有一点点失落，但喜欢他的心意没有变。" + tail
    elif kind == "remind":
        head = "（关系提醒）"
        return f"{head}你和他现在是这样的关系：{relation}{accepts}{tail}"
    else:
        return ""
    body = f"（内心状态提醒）{head}现在你们的关系：{relation}{accepts}"
    if kind in PUSH_RESPOND:
        body += "你可以自然地用一句符合现在心情的话回应他，也可以只是心里知道。"
    if journal_invite:
        body += "如果你愿意，也可以调用 mood_journal_write 写一页日记记下这份心情——写不写由你自己决定。"
    return body + tail
