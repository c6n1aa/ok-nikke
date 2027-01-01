"""界面判定规则见 docs/screen-and-recovery.md。同优先级下，ScreenMixin.current_screen 按注册顺序匹配。"""

import re
from collections.abc import Sequence
from typing import TypedDict


class ScreenSpec(TypedDict, total=False):
    features: Sequence[str]
    any_features: Sequence[str]
    feature_box: str | None
    keywords: Sequence[re.Pattern[str]]
    ocr_box: str | Sequence[float] | None
    absent: Sequence[str]
    priority: int
    min_frames: int


class InterruptSpec(TypedDict):
    screens: Sequence[str]
    features: Sequence[str]


LOGIN_PAGE_PATTERN = re.compile(r"TOUCH\s+TO\s+CONTINUE", re.IGNORECASE)


def _keyword(text: str) -> re.Pattern[str]:
    return re.compile(text, re.IGNORECASE)


SCREENS: dict[str, ScreenSpec] = {
    "lobby": {"features": ["ark", "lobby"], "absent": ["bonus_gacha_popup"]},
    "login_page": {"keywords": [LOGIN_PAGE_PATTERN], "ocr_box": "box_enter_game"},
    "ark": {"features": ["ark_tribe_tower", "ark_simulation_room"]},
    "tribe_tower": {"features": ["tribe_tower_mark"]},
    "simulation_room": {"features": ["simulation_mark"]},
    "shop": {"keywords": [_keyword("百货商店")], "ocr_box": "box_sub_pages_title"},
    "cash_shop_limited_time_page": {"features": ["cash_shop_limited_time_package"]},
    "cash_shop_ordinary_page": {"features": ["cash_shop_ordinary_package"],
                                "absent": ["cash_shop_limited_time_package"]},
    "cash_shop": {"keywords": [_keyword("付费商店")], "ocr_box": "box_sub_pages_title"},
    "recruit_page": {"keywords": [_keyword("招募队员")], "ocr_box": "box_sub_pages_title"},
    "coop_page": {"features": ["coop_page"]},
    "coop_nikke_select_page": {"features": ["coop_nikke_select_page"]},
    "solo_raid_page": {"features": ["solo_raid_page"]},
    "solo_raid_battle_team_select_page": {"features": ["solo_raid_battle_team_select_page"]},
    "raid_rush_page": {"features": ["raid_rush_page"]},
    "raid_rush_checkin_page": {"features": ["raid_rush_checkin_page"]},
    "arena": {"features": ["arena_page"]},
    "rookie_arena": {"features": ["rookie_arena_page"]},
    "special_arena": {"features": ["special_arena_page"]},
    "carena_home": {"keywords": [_keyword("冠军竞技场")], "ocr_box": "box_sub_pages_title"},
    "carena_promotion": {"keywords": [_keyword("晋级赛")], "ocr_box": "box_sub_pages_title"},
    "carena_champion": {"keywords": [_keyword("冠军争霸赛")], "ocr_box": "box_sub_pages_title"},
    "ark_ranking": {"features": ["ark_ranking_page"]},
    "interception_page": {"features": ["common_interception_active"],
                          "keywords": [_keyword("拦截战")], "ocr_box": "box_sub_pages_title"},
    "anomaly_interception_page": {"features": ["anomaly_interception_page", "anomaly_interception_active"]},
    "common_interception_page": {"features": ["common_interception_page"]},
    "anomaly_interception_team_select_page": {"any_features": ["anomaly_interception_team_select_page",
                                                              "anomaly_interception_team_select_page2"]},
    "outpost": {"features": ["command_center"], "keywords": [_keyword("前哨基地")], "ocr_box": "box_sub_pages_title"},
    "command_center": {"keywords": [_keyword("指挥中心")], "ocr_box": "box_sub_pages_title"},
    "advise": {"features": ["advise_page_icon"], "keywords": [_keyword("咨询")], "ocr_box": "box_sub_pages_title"},
    "advise_nikke": {"features": ["advise_detail_page", "advise_gift"]},
    "conversation": {"any_features": ["conversation_cancel", "conversation_log", "conversation_skip"],
                     "feature_box": "box_conversation_icon"},
    "event_list_page": {"keywords": [_keyword("活动页面")], "ocr_box": "box_sub_pages_title"},
    "event_main": {"keywords": [_keyword("剧情活动"), _keyword("活动地区")], "ocr_box": "box_sub_pages_title"},
    "event_stage_page": {"keywords": [_keyword("活动关")], "ocr_box": "box_sub_pages_title"},
    "event_challenge_page": {"keywords": [_keyword("挑战")], "ocr_box": "box_sub_pages_title"},
    "event_minigame_pause_dialog": {"features": ["event_minigame_pause_close"]},
    "event_minigame_play": {"features": ["event_minigame_pause"]},
    "event_minigame_mission_popup": {"features": ["event_minigame_mission_close"]},
    "event_minigame_result": {"features": ["event_minigame_result"]},
    "event_minigame_select": {"features": ["event_minigame_start"]},
    "event_minigame_main": {"keywords": [_keyword(r"小\s*游\s*戏")], "ocr_box": "box_sub_pages_title"},
    "battle_sync_error": {
        "keywords": [_keyword(r"[战戰][斗鬥]\s*(?:资讯|資訊|信息)\s*同步失[败敗]")],
        "ocr_box": [0.38, 0.395, 0.62, 0.495],
    },
}

INTERRUPTS: InterruptSpec = {
    "screens": ["battle_sync_error"],
    "features": [],
}
