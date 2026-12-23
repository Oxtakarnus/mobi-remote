"""날개 매크로 — 소탕 끄기·자동 재도전 스위치·입장 흐름 (2026-12-20)."""
import unittest
from unittest import mock

import numpy as np

from mabi import ocr
from mabi.exceptions import CannotProceed, Locked, NotSeen
from mabi.tasks import dungeon, wing

OFF, ON = (90, 86, 82), (100, 129, 51)  # BGR — 2026-12-20 실측 (회색 꺼짐 · 초록 켜짐)


def frame_with_switch(color, x=986 - wing.SWITCH_DX, y=1010):
    f = np.zeros((1080, 1920, 3), np.uint8)
    f[y - 15:y + 15, x - 15:x + 15] = color
    return f


class RetrySwitchTest(unittest.TestCase):
    def read(self, color, texts=(("자동 재도전", 986, 1010),)):
        bot = mock.MagicMock()
        with mock.patch.object(ocr, "find_texts", return_value=list(texts)):
            return wing.retry_switch(bot, frame_with_switch(color))

    def test_on_off(self):
        self.assertEqual(self.read(ON), ((986 - wing.SWITCH_DX, 1010), True))
        self.assertEqual(self.read(OFF)[1], False)

    def test_absent_with_sweep_on(self):
        self.assertIsNone(self.read(ON, texts=(("10 입장하기", 1500, 1010),)))

    def test_retry_on_clicks_until_green(self):
        bot = mock.MagicMock()
        states = iter([((898, 1010), False), ((898, 1010), True)])
        with mock.patch.object(wing, "retry_switch", side_effect=lambda b: next(states)):
            wing.retry_on(bot)
        bot.click.assert_called_once_with((898, 1010))

    def test_retry_on_already_on(self):
        bot = mock.MagicMock()
        with mock.patch.object(wing, "retry_switch", return_value=((898, 1010), True)):
            wing.retry_on(bot)
        bot.click.assert_not_called()

    def test_retry_missing(self):
        bot = mock.MagicMock()
        with mock.patch.object(wing, "retry_switch", return_value=None), self.assertRaises(NotSeen):
            wing.retry_on(bot)


class SweepOffTest(unittest.TestCase):
    def test_clicks_selected(self):
        bot = mock.MagicMock()
        reads = iter([[("선택됨", 580, 360)], [("도전", 580, 360)]])
        with mock.patch.object(ocr, "find_texts", side_effect=lambda f, r: next(reads)):
            wing.sweep_off(bot)
        bot.click.assert_called_once_with((580, 360))

    def test_already_off(self):
        bot = mock.MagicMock()
        with mock.patch.object(ocr, "find_texts", return_value=[("도전", 580, 360)]):
            wing.sweep_off(bot)
        bot.click.assert_not_called()

    def test_unreadable(self):
        bot = mock.MagicMock()
        with mock.patch.object(ocr, "find_texts", return_value=[]), self.assertRaises(NotSeen):
            wing.sweep_off(bot)


class DeepZoneTest(unittest.TestCase):
    def test_deep_skips_difficulty(self):
        # 심층 탭에 난이도가 하나뿐 (매우 어려움 아님) — 버튼을 읽거나 누르지 않고 바로 구역
        bot = mock.MagicMock()
        bot.exists.return_value = False
        with mock.patch.object(dungeon, "difficulty_buttons") as db, mock.patch.object(dungeon, "_pick_zone") as pz:
            self.assertEqual(dungeon.select_zone(bot, "최고", 2, 3, deep=True), "")
        db.assert_not_called()
        self.assertIs(pz.call_args.args[-1], True)

    def test_deep_very_hard_to_plain(self):
        # 그 주 고난도 심층이 열린 던전은 창이 '매우 어려움' 으로 열린다 → '어려움' 을 눌러 일반 심층으로
        bot = mock.MagicMock()
        bot.exists.side_effect = [True, False]
        with mock.patch.object(dungeon, "difficulty_buttons", return_value=[("매우 어려움", (230, 198)), ("어려움", (88, 198))]),                 mock.patch.object(dungeon, "_pick_zone") as pz:
            self.assertEqual(dungeon.select_zone(bot, "최고", 2, 1, deep=True), "")
        bot.click.assert_called_once_with((88, 198))
        pz.assert_called_once()

    def test_deep_very_hard_stuck(self):
        for exists, buttons in (([True, True], [("어려움", (88, 198))]), ([True], [("매우 어려움", (230, 198))])):
            bot = mock.MagicMock()
            bot.exists.side_effect = exists
            with mock.patch.object(dungeon, "difficulty_buttons", return_value=buttons),                     mock.patch.object(dungeon, "_pick_zone") as pz, self.assertRaises(CannotProceed):
                dungeon.select_zone(bot, "최고", 2, 1, deep=True)
            pz.assert_not_called()


def make_start(difficulty="최고", floor=1, zone=3):
    bot = mock.MagicMock()
    cfg = {"wing": {"dungeon": "피오드 던전", "difficulty": difficulty, "floor": floor, "zone": zone, "slot": 0,
                    "runs": 0, "minutes": 0}, "silver": {"travel_timeout": 1}, "timing": {"loading": 1}}
    with mock.patch("mabi.tasks.repeat.Repeat.__init__", return_value=None):
        w = wing.WingStart(bot, cfg)
    w.bot, w.cfg, w.a, w.stat = bot, cfg, cfg["wing"], {}
    w.emit = mock.MagicMock()
    bot.cfg = cfg
    return w, bot


class LoopTest(unittest.TestCase):
    def go(self, w, chosen, locks, button=("3", "입장하기", "입장하기")):
        with mock.patch.object(dungeon, "open_window") as ow, \
                mock.patch.object(dungeon, "select_zone", side_effect=chosen) as sz, \
                mock.patch.object(dungeon, "open_mission"), \
                mock.patch.object(dungeon, "entry_lock", side_effect=locks), \
                mock.patch.object(wing, "sweep_off") as so, mock.patch.object(wing, "retry_on") as ro, \
                mock.patch.object(wing, "read_button", return_value=button), \
                mock.patch.object(wing, "wait_entered", return_value="InProgress"), \
                mock.patch.object(wing.exits, "leave_instance"):
            w.loop("")
        return ow, sz, so, ro

    def test_enters_with_wings(self):
        w, bot = make_start()
        ow, sz, so, ro = self.go(w, ["어려움"], [None])
        self.assertEqual(ow.call_args.args[1:], ("피오드 던전", False, 1))  # 던전 창 열기는 dungeon.select_unlocked
        so.assert_called_once()
        ro.assert_called_once()
        bot.step.assert_called_once()
        bot.key.assert_called_with("space")
        self.assertEqual(w.stat["clears"], 1)

    def test_deep_choice(self):
        w, _ = make_start(difficulty="심층", floor=2)
        ow, sz, _, _ = self.go(w, [""], [None])
        self.assertIs(ow.call_args.args[2], True)
        self.assertIs(sz.call_args.kwargs["deep"], True)

    def test_highest_steps_down(self):
        w, _ = make_start()
        _, sz, _, _ = self.go(w, ["매우 어려움", "어려움"], ["잠김", None])
        self.assertEqual(sz.call_args_list[1].kwargs["below"], "매우 어려움")

    def test_deep_lock_is_locked(self):
        w, _ = make_start(difficulty="심층")
        with self.assertRaises(Locked):
            self.go(w, [""], ["잠김"])

    def test_no_price_does_not_enter(self):
        w, bot = make_start()
        with self.assertRaises(NotSeen):
            self.go(w, ["어려움"], [None], button=("", "입장하기", "입장하기"))
        bot.step.assert_not_called()

    def test_unknown_difficulty(self):
        w, _ = make_start(difficulty="지옥")
        with self.assertRaises(CannotProceed):
            self.go(w, ["어려움"], [None])


class WingKindTest(unittest.TestCase):
    def test_card(self):
        from gui_app.queue_api import WingKind
        it = {"dungeon": "페론 고분", "difficulty": "심층", "floor": 2, "zone": 3}
        self.assertEqual(WingKind.detail(it), "페론 고분 심층 2-3")
        self.assertEqual(WingKind(mock.MagicMock()).extra(it), {"floor": 2, "zone": 3})
        self.assertEqual(WingKind.place(), "dungeon")

    def test_fields_saved(self):
        from mabi.craft.queue import FIELDS
        for k in ("floor", "zone", "dungeon", "difficulty", "slot"):
            self.assertIn(k, FIELDS)


if __name__ == "__main__":
    unittest.main()
