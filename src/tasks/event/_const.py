import hashlib
import re

from src import event_calendar

_EVENT_ICON = "event_icon"
_MENU_BAND_BOXES = (
    "box_event_menu_band",
    "box_event_menu_band_small",
)

_MAX_CARDS = 10
_SCROLL_SWIPE_DURATION = 2
_SCROLL_AFTER_SLEEP = 1.8
_SCROLL_TOP_MAX_SWIPES = 8
_SCROLL_UNCHANGED_RATIO = 0.02
_SWIPE_START_RATIO = 0.8
_SWIPE_END_RATIO = 0.55
_STAGE_SWIPE_START_RATIO = 2 / 3
_STAGE_SCAN_MAX_SCROLLS = 6

_STORY_MODES = ("NORMAL", "HARD")
_STAGE_LIST_BOX = "box_event_stage_list"  # event_stage.list_strip 仅使用标注的横向范围，列表高度随活动变化。
_STAGE_MODE_BOX = "box_event_stage_mode"

_STORY_BATTLE_TIMEOUT = 240
_STORY_MAX_BATTLES = 20
_STORY_FIELD_CHANGED_FEATURE = "event_story_field_changed"
_STORY_FIELD_CHANGED_WAIT = 5
_STORY_MAX_PUSH_ROUNDS = 10
_STORY_DIALOG_WAIT = 8
_STORY_SKIP_MAX = 3
_STAGE_ENTER_TIMEOUT = 8
_STAGE_DETAIL_BATTLE_BOX = "box_stage_detail_battle"
_BATTLE_AFTER_SLEEP = 5
_STORY_POLL_INTERVAL = 0.3

_SWEEP_STAGES = ("1-11", "1-09", "1-07")
_SWEEP_STAGE_DEFAULT = _SWEEP_STAGES[0]
_SWEEP_BATTLE_TIMEOUT = 30
_SWEEP_QUICK_BOX = "box_stage_detail_quick_battle"
_SWEEP_PAGE_FEATURE = "custom_quick_battle_page"
_SWEEP_MAX_FEATURE = "custom_quick_battle_max"
_SWEEP_START_BOX = "box_custom_quick_battle_start"
_SWEEP_CLOSE_FEATURE = "stage_detail_close"

_CHALLENGE_LIST_BOX = "box_event_challenge_stage_list"
_CHALLENGE_STAGE_FEATURE = "event_challenge_stage"
_CHALLENGE_CLICK_X_OFFSET = (0.06, 0.12)
_CHALLENGE_CLICK_ATTEMPTS = 2
_CHALLENGE_PAGE_SETTLE = 2

_SD_ARRIVE_TIMEOUT = 12

_CLAIM_ALL_TEXT = re.compile("全部领取", re.IGNORECASE)
_CLAIM_ALL_SCAN_BOX = (1 / 3, 0.6, 2 / 3, 1.0)
_CLAIM_ALL_PAD = (0.2, 0.36)

_MISSION_SUBTITLE_BOX = "box_event_mission_subtitle"
_MISSION_SUBTITLE_TEXT = re.compile("CHALLENGE", re.IGNORECASE)
_MISSION_ICON_BOX = "box_event_mission_icon"
_MISSION_TABS = (
    ("daily", "event_mission_daily", re.compile("每日任务")),
    ("challenge", "event_mission_challenge", re.compile("成就")),
)
_MISSION_DAILY_SUBTITLE_BOX = "box_event_daily_subtitle"
_MISSION_READY_TIMEOUT = 10
_MISSION_TAB_SWITCH_TIMEOUT = 5
_MISSION_CLAIM_MAX_CLICKS = 5
_MISSION_CLAIM_SETTLE_TIMEOUT = 5
_MISSION_CLAIM_SETTLE = 1.5

_ROMAN_NUMERALS = {0x2160 + index: "I" * (index + 1) for index in range(12)}


def normalize_roman_numerals(text):
    if not isinstance(text, str):
        return text
    return "".join(_ROMAN_NUMERALS.get(ord(char), char) for char in text)


_STORY_MENU_PATTERNS = (
    re.compile(r"STORY\s*II", re.IGNORECASE),
    re.compile(r"STORY\s*I(?!I)", re.IGNORECASE),
)
_STORY_SUB_PATTERN = re.compile(r"加成", re.IGNORECASE)

_ENTRY_LOCK_BRIGHT_V = 200
_ENTRY_LOCK_BRIGHT_RATIO = 0.02

_MENU_PROBE_ENTRIES = ("挑战", "任务", "商店")

_ENTRIES = {
    "签到": [re.compile(r"签到印章", re.IGNORECASE)],
    "剧情": [*_STORY_MENU_PATTERNS, _STORY_SUB_PATTERN],
    "挑战": [re.compile(r"挑战", re.IGNORECASE)],
    "任务": [re.compile(r"任务", re.IGNORECASE)],
    "商店": [re.compile(r"商店", re.IGNORECASE)],
    "小游戏": [re.compile(r"小游戏", re.IGNORECASE)],
}

_ENTRY_EXTRA_BOXES = {
    "任务": ("box_event_menu_mission",),
}

_SUBFLOW_ORDER = ("签到", "剧情", "挑战", "小游戏", "商店", "任务")
_SUBFLOW_METHODS = {
    "签到": "_do_checkin",
    "剧情": "_do_story",
    "挑战": "_do_challenge",
    "任务": "_do_mission",
    "商店": "_do_shop",
    "小游戏": "_do_minigame",
}

_SKIPPED_ENTRIES = ()

_ENTRY_CLICK_Y_OFFSET = {
    "加成": 0.08,
}

_ENTRY_EXTRA_CLICK_Y_OFFSET = {
    "任务": 0.033,
}

MINIGAMES = {
    "COINRUSHSHOWDOWN": "_flow_minigame",
}

_MINIGAME_MAIN_SCREEN = "event_minigame_main"
_MINIGAME_SELECT_SCREEN = "event_minigame_select"
_MINIGAME_PLAY_SCREEN = "event_minigame_play"
_MINIGAME_RESULT_SCREEN = "event_minigame_result"
_MINIGAME_PAUSE_DIALOG_SCREEN = "event_minigame_pause_dialog"
_MINIGAME_MISSION_POPUP_SCREEN = "event_minigame_mission_popup"
_MINIGAME_START_ENTRY = "box_event_minigame_enter"
_MINIGAME_SELECT_START = "event_minigame_start"
_MINIGAME_SCORE_BOX = "box_event_minigame_score"
_MINIGAME_PAUSE_BOX = "event_minigame_pause"
_MINIGAME_QUICK_FINISH_BOX = "box_event_minigame_quick_finish"
_MINIGAME_RESULT_BACK_BOX = "box_event_minigame_result_back"
_MINIGAME_MISSION_ENTRY = "event_minigame_mission"
_MINIGAME_MISSION_CLAIM_BOX = "box_event_minigame_mission_claim"
_MINIGAME_MISSION_CLOSE = "event_minigame_mission_close"
_MINIGAME_EXIT_CONFIRM = "event_minigame_exit_confirm"
_MINIGAME_SCORE_PATTERN = re.compile(r"\d[\d,]*")
_MINIGAME_TAP_POINT = (0.5, 0.5)
_MINIGAME_TAP_INTERVAL = 0.5
_MINIGAME_SCORE_INTERVAL = 2.5
_MINIGAME_TARGET_SCORE = 4000
_MINIGAME_PLAY_TIMEOUT = 600
_MINIGAME_ENTER_TIMEOUT = 30
_MINIGAME_START_TIMEOUT = 20
_MINIGAME_DIALOG_TIMEOUT = 8
_MINIGAME_RESULT_TIMEOUT = 20
_MINIGAME_CLAIM_MAX_CLICKS = 3
_MINIGAME_BACK_ATTEMPTS = 2
_MINIGAME_CLAIM_SETTLE = 1
_MINIGAME_EXIT_TIMEOUT = 20

_EVENT_KEY_PREFIX = "event_"
_EVENT_KEY_MAX = 48
_EVENT_FLOW_PERIOD = "day"
_PER_EVENT_FLOWS = {
    "签到": "checkin",
    "商店": "shop",
}
_LEGACY_DONE_KEY = "event"
_BIG_EVENT_TYPE = "FieldHubEvent"

_IDENTITY_SAFE_PATTERN = re.compile(r"[^0-9A-Za-z_]+")


def event_identity(key):
    raw = event_calendar.strip_banner_prefix(key)
    safe = _IDENTITY_SAFE_PATTERN.sub("_", raw).strip("_")[:_EVENT_KEY_MAX]
    if safe:
        return safe
    return hashlib.md5(str(key).encode()).hexdigest()[:8]


def event_done_key(identity, flow=None):
    """完成键会写入任务配置，变更格式须兼容 DoneStateMixin 的历史记录。"""
    if not identity:
        raise ValueError("event identity is required")
    base = f"{_EVENT_KEY_PREFIX}{identity}"
    return base if not flow else f"{base}_{flow}"
