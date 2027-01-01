import re
import unittest
from unittest.mock import Mock, call, patch

from ok.feature.Box import Box
from ok.task.exceptions import TaskDisabledException, WaitFailedException
from ok.test.TaskTestCase import TaskTestCase

from src.screens import LOGIN_PAGE_PATTERN, SCREENS, _keyword
from src.tasks.HarvestTask import HarvestTask
from tests.support.asserts import assert_called_once_semantic
from tests.support.offline import config


class TestScreenRecovery(TaskTestCase):
    task_class = HarvestTask
    task: HarvestTask

    config = config

    def setUp(self):
        self.set_image('tests/images/main.png')
        self.task.screens = {}
        self.task.register_screen("lobby", features=["ark"])

    def test_global_screens_registry_matches_migrated_specs(self):
        expected = {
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
        self.assertEqual(list(expected), list(SCREENS))
        self.assertEqual(expected, SCREENS)

    def test_register_screen_overrides_existing_entry(self):
        self.task.register_screen("lobby", features=["custom"])
        self.assertEqual(["custom"], self.task.screens["lobby"]["features"])

    def test_is_screen_lobby_when_ark_present(self):
        self.assertTrue(self.task.is_screen("lobby"))

    def test_current_screen_returns_lobby(self):
        self.assertEqual("lobby", self.task.current_screen())

    def test_current_screen_none_when_no_screen_matches(self):
        self.task.screens = {}
        self.task.register_screen("好友页", features=["simulation_mark"])
        self.assertIsNone(self.task.current_screen())

    def test_register_screen_features_negative(self):
        self.task.register_screen("好友页", features=["simulation_mark"])
        self.assertFalse(self.task.is_screen("好友页"))

    def test_unregistered_screen_warns_and_returns_false(self):
        with patch.object(self.task, "log_warning") as warn_mock:
            self.assertFalse(self.task.is_screen("不存在"))
        warn_mock.assert_called_once()

    def test_wait_screen_raises_for_unregistered(self):
        with self.assertRaises(ValueError):
            self.task.wait_screen("未注册", time_out=1)

    def test_event_stage_page_keyword_tolerates_low_resolution_misreads(self):
        keywords = SCREENS["event_stage_page"].get("keywords", ())
        for text in ("活动关卡", "活动关十", "活动关"):
            self.assertTrue(any(pattern.search(text) for pattern in keywords), text)
        self.assertFalse(any(pattern.search("挑战关卡") for pattern in keywords))

    def test_screen_ocr_keywords_with_region(self):
        self.task.register_screen("大厅ocr", keywords=["方舟"], ocr_box=[0.5, 0.5, 1, 1])
        self.assertTrue(self.task.is_screen("大厅ocr"))

    def test_screen_ocr_keywords_with_named_box(self):
        fake_box = Box(100, 100, 50, 50, confidence=1, name="cash_shop_title")
        with patch.object(self.task, "get_box_by_name", return_value=fake_box), \
                patch.object(self.task, "ocr", return_value=[Box(100, 100, 50, 50, confidence=1, name="付费商店")]) as ocr_mock:
            self.task.register_screen("cash_shop", keywords=["付费商店"], ocr_box="cash_shop_title")
            self.assertTrue(self.task.is_screen("cash_shop"))
        self.assertEqual((100, 100, 3), ocr_mock.call_args.kwargs["frame"].shape)

    def test_screen_ocr_keywords_with_missing_named_box_falls_back_fullscreen(self):
        with patch.object(self.task, "get_box_by_name", side_effect=ValueError("missing")), \
                patch.object(self.task, "ocr", return_value=[Box(1, 1, 5, 5, name="付费商店")]) as ocr_mock:
            self.task.register_screen("cash_shop", keywords=["付费商店"], ocr_box="cash_shop_title")
            self.assertTrue(self.task.is_screen("cash_shop"))
        ocr_mock.assert_called_once_with()

    def test_screen_match_features_and_keywords_and(self):
        fake_box = Box(100, 100, 50, 50, confidence=1, name="box_sub_pages_title")
        with patch.object(self.task, "find_one", return_value=Box(1, 1, 5, 5, name="ark_ranking")), \
                patch.object(self.task, "get_box_by_name", return_value=fake_box), \
                patch.object(self.task, "ocr", return_value=[Box(100, 100, 50, 50, confidence=1, name="方舟")]) as ocr_mock:
            self.task.register_screen("方舟", features=["ark_ranking"], keywords=["方舟"], ocr_box="box_sub_pages_title")
            self.assertTrue(self.task.is_screen("方舟"))
        self.assertEqual((100, 100, 3), ocr_mock.call_args.kwargs["frame"].shape)

    def test_screen_match_features_and_keywords_fails_when_keyword_missing(self):
        fake_box = Box(100, 100, 50, 50, confidence=1, name="box_sub_pages_title")
        with patch.object(self.task, "find_one", return_value=Box(1, 1, 5, 5, name="ark_ranking")), \
                patch.object(self.task, "get_box_by_name", return_value=fake_box), \
                patch.object(self.task, "ocr", return_value=[]):
            self.task.register_screen("方舟", features=["ark_ranking"], keywords=["方舟"], ocr_box="box_sub_pages_title")
            self.assertFalse(self.task.is_screen("方舟"))

    def _hit(self, name):
        return Box(1, 1, 5, 5, confidence=1, name=name)

    def test_absent_feature_blocks_match(self):
        self.task.register_screen("子集页", features=["simulation_mark"], absent=["ark"])
        with patch.object(self.task, "find_one", side_effect=lambda name: self._hit(name)):
            self.assertFalse(self.task.is_screen("子集页"))
        self.set_image('tests/images/main.png')
        with patch.object(self.task, "find_one",
                          side_effect=lambda name: self._hit(name) if name == "simulation_mark" else None):
            self.assertTrue(self.task.is_screen("子集页"))

    def test_any_features_any_hit_matches(self):
        fake_box = Box(100, 100, 50, 50, confidence=1, name="box_conversation_icon")
        with patch.object(self.task, "get_box_by_name", return_value=fake_box), \
                patch.object(self.task, "find_one",
                             side_effect=lambda name, **kw: self._hit(name) if name == "conversation_log" else None):
            self.task.register_screen(
                "谈话", any_features=["conversation_cancel", "conversation_log", "conversation_skip"],
                feature_box="box_conversation_icon")
            self.assertTrue(self.task.is_screen("谈话"))
        with patch.object(self.task, "get_box_by_name", return_value=fake_box), \
                patch.object(self.task, "find_one", return_value=None):
            self.assertFalse(self.task.is_screen("谈话"))

    def test_any_features_with_missing_feature_box_falls_back_fullscreen(self):
        with patch.object(self.task, "get_box_by_name", side_effect=ValueError("missing")), \
                patch.object(self.task, "find_one", side_effect=lambda name, **kw: self._hit(name)) as find_mock:
            self.task.register_screen("谈话", any_features=["conversation_cancel"], feature_box="box_conversation_icon")
            self.assertTrue(self.task.is_screen("谈话"))
        find_mock.assert_called_once_with("conversation_cancel")

    def test_any_features_with_keywords_and(self):
        fake_box = Box(100, 100, 50, 50, confidence=1, name="box_icon")
        with patch.object(self.task, "get_box_by_name", return_value=fake_box), \
                patch.object(self.task, "find_one",
                             side_effect=lambda name, **kw: self._hit(name) if name == "a_icon" else None), \
                patch.object(self.task, "ocr", return_value=[Box(0, 0, 5, 5, confidence=1, name="聊天")]):
            self.task.register_screen("联判", any_features=["a_icon", "b_icon"], keywords=["聊天"],
                                      ocr_box="box_icon", feature_box="box_icon")
            self.assertTrue(self.task.is_screen("联判"))
        with patch.object(self.task, "get_box_by_name", return_value=fake_box), \
                patch.object(self.task, "find_one", return_value=None), \
                patch.object(self.task, "ocr", return_value=[Box(0, 0, 5, 5, confidence=1, name="聊天")]):
            self.assertFalse(self.task.is_screen("联判"))

    def test_current_screen_respects_priority(self):
        self.task.screens = {}
        self.task.register_screen("甲", features=["不存在A"])
        self.task.register_screen("乙", features=["不存在B"], priority=5)
        with patch.object(self.task, "find_one", return_value=Box(1, 1, 5, 5, confidence=1, name="hit")):
            self.assertEqual("乙", self.task.current_screen())
            self.assertEqual(5, self.task.screens["乙"]["priority"])

    def test_current_screen_same_priority_keeps_registration_order(self):
        self.task.screens = {}
        self.task.register_screen("先注册", features=["特征X"])
        self.task.register_screen("后注册", features=["特征Y"])
        with patch.object(self.task, "find_one", return_value=Box(1, 1, 5, 5, confidence=1, name="hit")):
            self.assertEqual("先注册", self.task.current_screen())

    def test_wait_screen_min_frames_requires_consecutive_hits(self):
        self.task.register_screen("抖动页", features=["特征Z"], min_frames=2)
        def poll(condition, **kwargs):
            return any(condition() for _ in range(4))

        with patch.object(self.task, "_screen_match", side_effect=[True, False, True, True]) as match, \
                patch.object(self.task, "wait_until", side_effect=poll):
            self.assertTrue(self.task.wait_screen("抖动页", time_out=30))
        self.assertEqual(4, match.call_count)

    def test_transition_reclicks_when_swallowed(self):
        attempts = {"n": 0}

        def fake_wait_screen(name, time_out=10, **kw):
            attempts["n"] += 1
            return attempts["n"] >= 2

        with patch.object(self.task, "wait_click_feature") as click_mock, \
                patch.object(self.task, "wait_screen", side_effect=fake_wait_screen):
            self.assertTrue(self.task.transition("目标页", click_feature="入口特征", retry_click=2))
        self.assertEqual(2, click_mock.call_count)

    def _transition_clock(self):
        clock = self.enterContext(patch("src.tasks.base._navigation.time"))
        clock.time.side_effect = AssertionError("转换预算应使用单调时钟")
        clock.monotonic.return_value = 0.0
        return clock.monotonic

    def test_transition_long_load_keeps_configured_confirmation_window(self):
        now = self._transition_clock()

        def enter():
            now.return_value = 3.5

        with patch.object(self.task, "wait_screen", return_value=True) as wait:
            self.assertTrue(self.task.transition("模拟室", click=enter, time_out=30, wait_confirm=10))
        wait.assert_called_once_with("模拟室", time_out=10)

    def test_transition_reclick_and_confirm_share_fractional_budget(self):
        now = self._transition_clock()
        click_finished = iter((1.0, 9.875))

        def click(*args, **kwargs):
            now.return_value = next(click_finished)

        def confirm(*args, **kwargs):
            if now.return_value == 1.0:
                now.return_value = 9.75
                return False
            return True

        with patch.object(self.task, "wait_click_feature", side_effect=click) as enter, \
                patch.object(self.task, "wait_screen", side_effect=confirm) as wait:
            self.assertTrue(self.task.transition("目标页", click_feature="入口", time_out=10,
                                                 wait_confirm=10, after_sleep=0))
        self.assertEqual([10, 0.25], [c.kwargs["time_out"] for c in enter.call_args_list])
        self.assertEqual([9, 0.125], [c.kwargs["time_out"] for c in wait.call_args_list])

    def test_transition_skips_reclick_without_time_for_fixed_delay(self):
        now = self._transition_clock()
        for elapsed in (9.0, 9.8, 10.0, 10.1):
            with self.subTest(elapsed=elapsed), \
                    patch.object(self.task, "wait_click_feature") as enter, \
                    patch.object(self.task, "wait_screen") as wait, \
                    patch.object(self.task, "current_screen", return_value="过场"), \
                    patch.object(self.task, "save_failure_screenshot") as shot:
                now.return_value = 0.0

                def confirm(*args, at=elapsed, **kwargs):
                    now.return_value = at
                    return False

                wait.side_effect = confirm
                with self.assertRaises(WaitFailedException):
                    self.task.transition("目标页", click_feature="入口", time_out=10, wait_confirm=10, after_sleep=1)
                enter.assert_called_once_with("入口", time_out=9, raise_if_not_found=True, after_sleep=1)
                wait.assert_called_once()
                shot.assert_called_once_with("目标页")

    def test_transition_slow_callback_does_not_start_late_confirmation(self):
        now = self._transition_clock()

        def slow_click():
            now.return_value = 10.2

        click = Mock(side_effect=slow_click)
        with patch.object(self.task, "wait_screen") as wait, \
                patch.object(self.task, "current_screen", return_value=None), \
                patch.object(self.task, "save_failure_screenshot") as shot:
            with self.assertRaises(WaitFailedException):
                self.task.transition("目标页", click=click, time_out=10)
        click.assert_called_once_with()
        wait.assert_not_called()
        shot.assert_called_once_with("目标页")

    def test_transition_stopped_during_confirmation_never_reclicks(self):
        self._transition_clock()
        stopped = TaskDisabledException()
        with patch.object(self.task, "click_box") as click, \
                patch.object(self.task, "wait_screen", side_effect=stopped), \
                patch.object(self.task, "save_failure_screenshot") as shot:
            with self.assertRaises(TaskDisabledException) as ctx:
                self.task.transition("目标页", box="入口")
        self.assertIs(ctx.exception, stopped)
        click.assert_called_once_with("入口", after_sleep=1)
        shot.assert_not_called()

    def test_transition_raises_with_context_after_exhausted(self):
        with patch.object(self.task, "wait_click_feature"), \
                patch.object(self.task, "wait_screen", return_value=False), \
                patch.object(self.task, "current_screen", return_value="别的界面") as cur_mock, \
                patch.object(self.task, "save_failure_screenshot") as shot_mock:
            with self.assertRaises(WaitFailedException) as ctx:
                self.task.transition("目标页", click_feature="入口特征", retry_click=2)
        self.assertIn("transition to 目标页 failed", str(ctx.exception))
        self.assertIn("current: 别的界面", str(ctx.exception))
        cur_mock.assert_called_once()
        shot_mock.assert_called_once_with("目标页")

    def test_screen_match_features_and_keywords_fails_when_feature_missing(self):
        with patch.object(self.task, "find_one", return_value=None), \
                patch.object(self.task, "ocr", side_effect=AssertionError("特征未命中不应 OCR")):
            self.task.register_screen("方舟", features=["ark_ranking"], keywords=["方舟"], ocr_box="box_sub_pages_title")
            self.assertFalse(self.task.is_screen("方舟"))

    def test_assert_screen_success(self):
        with patch.object(self.task, "wait_until", side_effect=lambda condition, **kw: condition()):
            self.task.assert_screen("lobby", time_out=5)

    def test_assert_screen_raises_when_not_present(self):
        with patch.object(self.task, "wait_screen", return_value=None):
            with self.assertRaises(WaitFailedException):
                self.task.assert_screen("lobby", time_out=1)

    def test_try_step_success(self):
        calls = []

        def step():
            calls.append(1)

        with patch.object(self.task, "save_failure_screenshot") as shot_mock, \
                patch.object(self.task, "_recover_to_lobby") as recover:
            result = self.task.try_step(step, name="成功步骤")
        self.assertTrue(result)
        self.assertEqual(1, len(calls))
        shot_mock.assert_not_called()
        recover.assert_not_called()

    def test_try_step_retries_then_raises(self):
        calls = []

        def step():
            calls.append(1)
            raise WaitFailedException("找不到特征")

        with patch.object(self.task, "_recover_to_lobby", return_value=True) as recover_mock, \
                patch.object(self.task, "save_failure_screenshot") as shot_mock, \
                patch.object(self.task, "sleep") as sleep:
            with self.assertRaises(WaitFailedException):
                self.task.try_step(step, name="失败步骤", retries=2)
        self.assertEqual(3, len(calls))
        self.assertEqual(3, recover_mock.call_count)
        self.assertEqual(3, shot_mock.call_count)
        self.assertEqual([call(1), call(1)], sleep.call_args_list)

    def test_try_step_retries_then_success(self):
        calls = []

        def step():
            calls.append(1)
            if len(calls) < 3:
                raise WaitFailedException("暂时失败")

        with patch.object(self.task, "_recover_to_lobby", return_value=True) as recover_mock, \
                patch.object(self.task, "save_failure_screenshot"), \
                patch.object(self.task, "sleep"):
            result = self.task.try_step(step, name="恢复成功", retries=2)
        self.assertTrue(result)
        self.assertEqual(3, len(calls))
        self.assertEqual(2, recover_mock.call_count)

    def test_try_step_skip_on_fail(self):
        actions = Mock()
        actions.step.side_effect = WaitFailedException("失败")
        actions.recover.return_value = True
        with patch.object(self.task, "_recover_to_lobby", actions.recover), \
                patch.object(self.task, "save_failure_screenshot", actions.shot), \
                patch.object(self.task, "sleep", actions.sleep), \
                patch.object(self.task, "_report_result", actions.report):
            result = self.task.try_step(actions.step, name="跳过步骤", retries=1, raise_on_fail=False)
        self.assertFalse(result)
        self.assertEqual(actions.mock_calls, [
            call.step(), call.shot("跳过步骤"), call.recover(), call.sleep(1),
            call.step(), call.shot("跳过步骤"), call.recover(), call.report("跳过步骤", "执行失败"),
        ])

    def test_try_step_without_retries_recovers_even_if_lobby_is_unreachable(self):
        step = Mock(side_effect=WaitFailedException("失败"))
        with patch.object(self.task, "_recover_to_lobby", return_value=False) as recover, \
                patch.object(self.task, "save_failure_screenshot") as shot, \
                patch.object(self.task, "sleep") as sleep, \
                patch.object(self.task, "_report_result") as report:
            self.assertFalse(self.task.try_step(step, name="入口", retries=0, raise_on_fail=False))
        step.assert_called_once_with()
        shot.assert_called_once_with("入口")
        recover.assert_called_once_with()
        sleep.assert_not_called()
        report.assert_called_once_with("入口", "执行失败")

    def test_try_step_in_place_never_recovers(self):
        step = Mock(side_effect=WaitFailedException("失败"))
        with patch.object(self.task, "_recover_to_lobby") as recover, \
                patch.object(self.task, "save_failure_screenshot"), \
                patch.object(self.task, "sleep") as sleep:
            self.assertFalse(self.task.try_step(step, name="原地重试", retries=1, recover=False, raise_on_fail=False))
        self.assertEqual(2, step.call_count)
        recover.assert_not_called()
        sleep.assert_called_once_with(1)

    def test_try_step_stops_when_recovery_fails(self):
        calls = []

        def step():
            calls.append(1)
            raise WaitFailedException("失败")

        with patch.object(self.task, "_recover_to_lobby", return_value=False) as recover_mock, \
                patch.object(self.task, "save_failure_screenshot"), \
                patch.object(self.task, "sleep"):
            with self.assertRaises(WaitFailedException):
                self.task.try_step(step, name="恢复失败步骤", retries=2)
        self.assertEqual(1, len(calls))
        self.assertEqual(1, recover_mock.call_count)

    def test_try_step_logs_current_screen_when_message_empty(self):
        def step():
            raise WaitFailedException()

        with patch.object(self.task, "_recover_to_lobby", return_value=True), \
                patch.object(self.task, "save_failure_screenshot"), \
                patch.object(self.task, "current_screen", return_value="别的界面") as cur_mock, \
                patch.object(self.task, "sleep"), \
                patch.object(self.task, "log_warning") as warn_mock:
            with self.assertRaises(WaitFailedException):
                self.task.try_step(step, name="空消息步骤", retries=1)
        self.assertIn("当前界面: 别的界面", warn_mock.call_args_list[0].args[0])
        self.assertEqual(2, cur_mock.call_count)

    def test_try_step_keeps_exception_message_when_present(self):
        def step():
            raise WaitFailedException("找不到特征")

        with patch.object(self.task, "_recover_to_lobby", return_value=True), \
                patch.object(self.task, "save_failure_screenshot"), \
                patch.object(self.task, "current_screen") as cur_mock, \
                patch.object(self.task, "sleep"), \
                patch.object(self.task, "log_warning") as warn_mock:
            with self.assertRaises(WaitFailedException):
                self.task.try_step(step, name="有消息步骤", retries=1)
        self.assertIn("找不到特征", warn_mock.call_args_list[0].args[0])
        cur_mock.assert_not_called()

    def test_stop_during_failure_capture_or_recovery_aborts_retry(self):
        for source, retries in [("screenshot", 2), ("next_frame", 2), ("next_frame", 0)]:
            stopped = TaskDisabledException()
            step = Mock(side_effect=WaitFailedException("入口缺失"))
            with self.subTest(source=source, retries=retries), \
                    patch.object(self.task, "screenshot") as screenshot, \
                    patch.object(self.task, "next_frame") as refresh, \
                    patch.object(self.task, "dismiss_all_popups") as dismiss, \
                    patch.object(self.task, "is_screen", return_value=True) as screen, \
                    patch.object(self.task, "click_box") as click, \
                    patch.object(self.task, "wait_for_lobby") as lobby, \
                    patch.object(self.task, "sleep") as sleep, \
                    patch.object(self.task, "_report_result") as report:
                getattr(self.task, source).side_effect = stopped
                with self.assertRaises(TaskDisabledException) as ctx:
                    self.task.try_step(step, name="入口", retries=retries, raise_on_fail=False)
                self.assertIs(ctx.exception, stopped)
                step.assert_called_once_with()
                screenshot.assert_called_once_with(name="failure/入口")
                self.assertEqual(refresh.call_count, int(source == "next_frame"))
                for action in (dismiss, screen, click, lobby, sleep, report):
                    action.assert_not_called()

    def test_capture_and_refresh_errors_still_allow_recovery(self):
        step = Mock(side_effect=[WaitFailedException("入口缺失"), None])
        with patch.object(self.task, "screenshot", side_effect=OSError("无法保存")), \
                patch.object(self.task, "next_frame", side_effect=ValueError("无帧")), \
                patch.object(self.task, "dismiss_all_popups") as dismiss, \
                patch.object(self.task, "is_screen", return_value=True), \
                patch.object(self.task, "wait_for_lobby") as lobby, \
                patch.object(self.task, "sleep"):
            self.assertTrue(self.task.try_step(step, name="入口"))
        self.assertEqual(step.call_count, 2)
        dismiss.assert_called_once_with(wait_for_popup=False, time_out=10)
        lobby.assert_not_called()

    def test_recover_to_lobby_clicks_home_feature(self):
        fake_home = Box(100, 100, 50, 50, confidence=1, name="common_home")
        with patch.object(self.task, "next_frame"), \
                patch.object(self.task, "dismiss_all_popups", return_value=False), \
                patch.object(self.task, "is_screen", return_value=False), \
                patch.object(self.task, "feature_exists", return_value=True), \
                patch.object(self.task, "find_one", return_value=fake_home) as find_mock, \
                patch.object(self.task, "click_box") as click_mock, \
                patch.object(self.task, "wait_for_lobby", return_value=True) as lobby_mock:
            result = self.task._recover_to_lobby()
        self.assertTrue(result)
        find_mock.assert_called_once_with("common_home")
        click_mock.assert_called_once()
        assert_called_once_semantic(lobby_mock, raise_if_not_found=False)

    def test_recover_to_lobby_skips_when_already_lobby(self):
        with patch.object(self.task, "next_frame"), \
                patch.object(self.task, "dismiss_all_popups", return_value=False), \
                patch.object(self.task, "is_screen", return_value=True), \
                patch.object(self.task, "feature_exists") as fe_mock, \
                patch.object(self.task, "wait_for_lobby") as lobby_mock:
            result = self.task._recover_to_lobby()
        self.assertTrue(result)
        fe_mock.assert_not_called()
        lobby_mock.assert_not_called()

    def test_close_overlay_require_click_raises_when_no_overlay(self):
        with patch.object(self.task, "ocr", return_value=[]), \
                patch.object(self.task, "sleep"):
            with self.assertRaises(WaitFailedException):
                self.task.close_overlay(time_out=0)

    def test_close_overlay_require_click_false_returns_false_when_no_overlay(self):
        with patch.object(self.task, "ocr", return_value=[]), \
                patch.object(self.task, "sleep"):
            result = self.task.close_overlay(time_out=0, require_click=False)
        self.assertFalse(result)

    def test_close_overlay_clicks_and_returns_true(self):
        refresh = self.enterContext(patch.object(self.task, "next_frame"))
        fake_box = Box(500, 700, 100, 40, confidence=1, name="overlay")
        with patch.object(self.task, "ocr", side_effect=[[fake_box], []]) as ocr_mock, \
                patch.object(self.task, "click_box") as click_mock:
            result = self.task.close_overlay(time_out=5)
        refresh.assert_called_once_with()
        self.assertTrue(result)
        self.assertEqual(2, ocr_mock.call_count)
        self.assertEqual(1, click_mock.call_count)

    def test_dismiss_all_popups_no_popup_returns_true(self):
        now = [0.0]

        def fake_sleep(_seconds=0):
            now[0] += 1

        with patch.object(self.task, "_try_close_one_popup", return_value=False) as close_mock, \
                patch.object(self.task, "sleep", side_effect=fake_sleep), \
                patch.object(self.task, "next_frame"), \
                patch("src.tasks.base._popups.time.time", side_effect=lambda: now[0]):
            result = self.task.dismiss_all_popups(time_out=2)
        self.assertTrue(result)
        self.assertEqual(2, close_mock.call_count)

    def test_dismiss_all_popups_fast_mode_returns_immediately(self):
        with patch.object(self.task, "_try_close_one_popup", return_value=False) as close_mock, \
                patch.object(self.task, "sleep") as sleep_mock:
            result = self.task.dismiss_all_popups(wait_for_popup=False, time_out=5)
        self.assertTrue(result)
        close_mock.assert_called_once()
        sleep_mock.assert_not_called()

    def test_dismiss_all_popups_closes_until_clean(self):
        with patch.object(self.task, "_try_close_one_popup", side_effect=[True, True, False]) as close_mock, \
                patch.object(self.task, "next_frame"):
            result = self.task.dismiss_all_popups(time_out=5)
        self.assertTrue(result)
        self.assertEqual(3, close_mock.call_count)

    def test_dismiss_all_popups_max_passes(self):
        with patch.object(self.task, "_try_close_one_popup", return_value=True), \
                patch.object(self.task, "next_frame"), \
                patch.object(self.task, "log_warning") as warn_mock:
            result = self.task.dismiss_all_popups(time_out=5, max_passes=3)
        self.assertFalse(result)
        warn_mock.assert_called_once()

    def test_dismiss_all_popups_clear_condition_stops_early(self):
        with patch.object(self.task, "_try_close_one_popup", return_value=False), \
                patch.object(self.task, "sleep"):
            result = self.task.dismiss_all_popups(
                clear_condition=lambda: self.task.is_screen("lobby"), time_out=5)
        self.assertTrue(result)

    def test_dismiss_all_popups_closes_popup_before_honoring_clear_condition(self):
        with patch.object(self.task, "_try_close_one_popup", side_effect=[True, False]) as close_mock, \
                patch.object(self.task, "next_frame"), \
                patch.object(self.task, "is_screen", return_value=True), \
                patch.object(self.task, "sleep"):
            result = self.task.dismiss_all_popups(
                clear_condition=lambda: self.task.is_screen("lobby"), time_out=5)
        self.assertTrue(result)
        self.assertEqual(2, close_mock.call_count)

    def test_try_close_one_popup_matches_split_proceed_text(self):
        proceed = Box(900, 880, 120, 30, confidence=1, name="点击进行下一")
        with patch.object(self.task, "_close_rupee_flash_sale_popup", return_value=False), \
                patch.object(self.task, "_close_notice_popup", return_value=False), \
                patch.object(self.task, "ocr", return_value=[proceed]) as ocr_mock, \
                patch.object(self.task, "click_box") as click_mock:
            result = self.task._try_close_one_popup()
        self.assertTrue(result)
        assert_called_once_semantic(click_mock, proceed)
        patterns = ocr_mock.call_args.kwargs["match"]
        self.assertTrue(all(isinstance(p, re.Pattern) for p in patterns))
        self.assertTrue(any(p.search("点击进行下一") for p in patterns))
        self.assertTrue(any(p.search("点击领取奖励！") for p in patterns))
        self.assertTrue(any(p.search("点击任意处继续") for p in patterns))

    def test_close_overlay_default_keyword_is_pattern(self):
        with patch.object(self.task, "ocr", return_value=[]) as ocr_mock, \
                patch.object(self.task, "sleep"), \
                patch("src.tasks.base._popups.time") as clock:
            clock.time.side_effect = [0, 0, 1]
            self.task.close_overlay(time_out=1, require_click=False)
        ocr_mock.assert_called_once()
        keywords = ocr_mock.call_args.kwargs["match"]
        self.assertTrue(all(isinstance(p, re.Pattern) for p in keywords))
        self.assertTrue(any(p.search("点击领取奖励！") for p in keywords))

    def test_recover_to_lobby_home_region_fallback(self):
        fake_home = Box(100, 100, 50, 50, confidence=1, name="common_home")
        with patch.object(self.task, "next_frame"), \
                patch.object(self.task, "dismiss_all_popups", return_value=False), \
                patch.object(self.task, "is_screen", return_value=False), \
                patch.object(self.task, "feature_exists", return_value=True), \
                patch.object(self.task, "find_one", side_effect=[None, fake_home]) as find_mock, \
                patch.object(self.task, "click_box") as click_mock, \
                patch.object(self.task, "wait_for_lobby", return_value=True):
            result = self.task._recover_to_lobby()
        self.assertTrue(result)
        self.assertEqual(2, find_mock.call_count)
        self.assertEqual("common_home", find_mock.call_args_list[0].args[0])
        self.assertIn("box", find_mock.call_args_list[1].kwargs)
        click_mock.assert_called_once()

    def test_find_back_button_region_fallback(self):
        fake_back = Box(100, 100, 50, 50, confidence=1, name="common_back")
        with patch.object(self.task, "find_one", side_effect=[None, fake_back]) as find_mock:
            result = self.task._find_back_button()
        self.assertIs(fake_back, result)
        self.assertEqual(2, find_mock.call_count)
        self.assertEqual("common_back", find_mock.call_args_list[0].args[0])
        self.assertIn("box", find_mock.call_args_list[1].kwargs)

    def test_find_back_button_exact_match(self):
        fake_back = Box(100, 100, 50, 50, confidence=1, name="common_back")
        with patch.object(self.task, "find_one", return_value=fake_back) as find_mock:
            result = self.task._find_back_button()
        self.assertIs(fake_back, result)
        find_mock.assert_called_once_with("common_back")

    def _ensure_screen_on_lobby(self, **kwargs):
        self.task.register_screen("子页", features=["simulation_mark"])
        with patch.object(self.task, "wait_screen", return_value=False) as wait_mock, \
                patch.object(self.task, "is_screen", side_effect=lambda n: n == "lobby"), \
                patch.object(self.task, "dismiss_all_popups") as dismiss_mock, \
                patch.object(self.task, "_recover_to_lobby", return_value=True), \
                patch.object(self.task, "wait_until_lobby_after_start") as cold_mock, \
                patch.object(self.task, "transition") as transition_mock:
            result = self.task.ensure_screen("子页", click_feature="入口特征", **kwargs)
        return result, wait_mock, dismiss_mock, cold_mock, transition_mock

    def test_ensure_screen_lobby_short_circuits_target_poll(self):
        result, wait_mock, dismiss_mock, cold_mock, transition_mock = self._ensure_screen_on_lobby()
        self.assertTrue(result)
        wait_mock.assert_not_called()
        self.assertGreaterEqual(dismiss_mock.call_count, 1)
        cold_mock.assert_not_called()
        transition_mock.assert_called_once_with("子页", click_feature="入口特征")

    def test_ensure_screen_not_on_lobby_polls_then_transitions(self):
        with patch.object(self.task, "wait_screen", return_value=False) as wait_mock, \
                patch.object(self.task, "is_screen", return_value=False), \
                patch.object(self.task, "find_one", return_value=Box(0, 0, 5, 5, confidence=1)), \
                patch.object(self.task, "dismiss_all_popups"), \
                patch.object(self.task, "_recover_to_lobby", return_value=True) as recover_mock, \
                patch.object(self.task, "wait_until_lobby_after_start"), \
                patch.object(self.task, "transition"):
            result = self.task.ensure_screen("子页", click_feature="入口特征")
        self.assertTrue(result)
        self.assertEqual(2, wait_mock.call_count)
        recover_mock.assert_called_once()

    def test_ensure_screen_target_visible_does_not_short_circuit(self):
        with patch.object(self.task, "wait_screen", return_value=True) as wait_mock, \
                patch.object(self.task, "is_screen", return_value=True), \
                patch.object(self.task, "dismiss_all_popups") as dismiss_mock:
            self.assertTrue(self.task.ensure_screen("子页", click_feature="入口特征"))
        assert_called_once_semantic(wait_mock, "子页")
        dismiss_mock.assert_not_called()

    def test_ensure_screen_lobby_target_is_never_short_circuited(self):
        with patch.object(self.task, "wait_screen", return_value=False) as wait_mock, \
                patch.object(self.task, "is_screen", side_effect=lambda n: n == "lobby") as screen_mock, \
                patch.object(self.task, "dismiss_all_popups"), \
                patch.object(self.task, "_recover_to_lobby", return_value=True), \
                patch.object(self.task, "wait_until_lobby_after_start", return_value=False), \
                patch.object(self.task, "save_failure_screenshot"):
            self.assertFalse(self.task.ensure_screen("lobby", raise_on_fail=False))
        self.assertNotIn(call("lobby"), screen_mock.call_args_list)
        self.assertEqual(3, wait_mock.call_count)


if __name__ == '__main__':
    unittest.main()
