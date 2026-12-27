"""일요일 요일 던전 — 임무 게시판에서 던전 고르기 (mabi.tasks.weekday). 화면·CLI 는 가짜로 돌린다."""
import contextlib
import unittest
from unittest import mock

import numpy as np

from mabi.monitor import detect as d
from mabi.monitor.detect import Seen
from mabi.tasks import weekday
from mabi.bot import Marks
from mabi.exceptions import NotSeen
import tomllib
from pathlib import Path as _P
MONITOR = tomllib.loads((_P(__file__).resolve().parent.parent / "config.default.toml").read_text(encoding="utf-8"))["monitor"]

CHOICES = [("빛나는 동굴(골드)", 667, 996), ("눈부신 저택(보석)", 891, 997), ("찬란한 유적(연금술 재연소 촉매)", 1183, 996)]
C = {"board_timeout": 5}


TALK = {"IsDialoguePlaying": True}
SELECT = {"IsDialoguePlaying": True, "IsWaitingForSelection": True}


class SundayChoiceTest(unittest.TestCase):
    def test_slot_overrides_common(self):
        cfg = {"weekday_dungeon": {"sunday": "보석", "sunday_by_slot": {"3": "골드"}}}
        self.assertEqual(weekday.sunday_choice(cfg, 3), "골드")
        self.assertEqual(weekday.sunday_choice(cfg, 1), "보석")
        self.assertEqual(weekday.sunday_choice(cfg, None), "보석")

    def test_unknown_falls_back_to_catalyst(self):
        self.assertEqual(weekday.sunday_choice({"weekday_dungeon": {"sunday": "다이아"}}, 1), "촉매")
        self.assertEqual(weekday.sunday_choice({"weekday_dungeon": {}}, 1), "촉매")


def board_bot(acts):
    """acts: 점검자가 볼 때마다 차례로 쓰는 get_activity. 다 쓰면 대화가 끝난 메인 화면."""
    b = mock.Mock()
    b.cfg = {"arbeit": {"dialog_next_xy": [1800, 45]}, "monitor": MONITOR}
    b.shot_dir, b.packets.ok, b.character = None, False, None
    b.marks, b.no_interrupt = Marks(), contextlib.nullcontext
    b.behind.return_value = False
    seq, now = list(acts), {"act": {}}

    def look(bot, frame=None, skip=(), ocr=False):
        now["act"] = seq.pop(0) if seq else {}
        return Seen(d.DIALOG if now["act"] else d.MAIN, frame=np.zeros((10, 10, 3), np.uint8))

    b.activity.side_effect = lambda max_age=1.0: now["act"]
    b.dialogue_playing.side_effect = lambda a=None: bool(now["act"])
    # 누른 차례대로: 클릭 자리, 넘기기 ESC 는 "esc" (넘기기 버튼이 보이면 ESC — dialogue.tap)
    b.clicks = lambda: [c.args[0] for c in b.mock_calls if c[0] in ("click", "key") and (c[0] == "click" or c.args[0] == "esc")]
    b.skip_button.return_value = ("dialog", (1800, 45))  # 대화 창이 떠 있음 (dialogue.View.ready)
    return b, look


NEXT = "esc"  # 넘기기 버튼이 떠 있음 → ESC


# 대화가 끝났는지는 점검자의 메인 화면 + 대화 아님. 패킷이 없어 메뉴는 CLI 선택 대기로 본다 (tasks.dialogue.View)
@mock.patch("mabi.tasks.dialogue.View.open", new=property(lambda self: False))
@mock.patch("mabi.ocr.find_texts", lambda frame, region: CHOICES)
@mock.patch("mabi.situation.clear_attendance", lambda bot, frame=None: None)
class BoardTest(unittest.TestCase):
    """게시판 고르기는 점검자(Ctx.choose)가 한다 — 대사는 넘기고, 원하는 선택지만 누른다."""

    def board(self, acts, want):
        b, look = board_bot(acts)
        with mock.patch.object(d, "look", side_effect=look):
            weekday.choose_on_board(b, C, want)
        return b.clicks()

    def test_talk_select_then_close(self):
        # 대사 → (선택 대기) → 촉매 고름 → 마지막 대사 → 대화 끝
        self.assertEqual(self.board([TALK, SELECT, TALK], "촉매"), [NEXT, (1183, 996), NEXT])

    def test_picks_gold(self):
        self.assertEqual(self.board([SELECT], "골드"), [(667, 996)])

    def test_closed_before_pick_fails(self):
        with self.assertRaises(NotSeen):
            self.board([TALK], "보석")

    def test_never_clicks_other_choice(self):
        # 원하는 낱말이 선택지에 없으면 아무것도 누르지 않고 시간이 다 되면 멈춘다
        b, look = board_bot([SELECT] * 1000)
        clock = iter(range(0, 10000))
        with (mock.patch.object(d, "look", side_effect=look),
              mock.patch.object(weekday.time, "monotonic", side_effect=lambda: next(clock))):
            with self.assertRaises(NotSeen):
                weekday.choose_on_board(b, C, "다이아")
        self.assertEqual(b.clicks(), [])


if __name__ == "__main__":
    unittest.main()


class _TravelBot:
    """travel 이 부르는 것만 — 도착 화면은 끝내 안 뜬다."""
    input_mark = 0

    def __init__(self):
        self.log = mock.Mock()

    def wait_packet(self, pred, timeout, since=None):
        return True

    def sleep(self, *a):
        pass

    def wait_any(self, names, timeout, interval):
        from mabi.exceptions import StepTimeout
        raise StepTimeout("안 보임")

    def auto_traveling(self):
        return False

    def map_loading(self):
        return False


class EnteredWithoutWindowTest(unittest.TestCase):
    """빠른 이동 직후 게임이 던전 창 없이 바로 던전에 넣은 경우 (2026-12-28)."""

    def test_travel_returns_entered(self):
        from mabi.tasks import arrival
        with mock.patch.object(arrival, "dungeon_state", lambda bot: "InProgress"):
            self.assertEqual(arrival.travel(_TravelBot(), ["tab"], 60, dungeon=True), arrival.ENTERED)

    def test_travel_without_flag_ignores_dungeon(self):
        from mabi.tasks import arrival
        from mabi.exceptions import StepTimeout
        with mock.patch.object(arrival, "dungeon_state", lambda bot: "InProgress"), \
                mock.patch.object(arrival, "ARRIVE_GRACE", -1):
            with self.assertRaises(StepTimeout):
                arrival.travel(_TravelBot(), ["tab"], 60)

    def test_weekday_plays_dungeon(self):
        bot = mock.Mock()
        bot.packets.ok = False
        cfg = {"weekday_dungeon": {"achieved": "x", "dungeon_tab": "tab", "travel_timeout": 60,
                                   "clear_timeout": 300, "extra_loot": 3}}
        bot.cfg = {"arbeit": {"dialog_log": "log"}}
        bot.ui = {"dialog_skip": "skip"}
        with mock.patch.object(weekday, "growth_done", lambda *a: False), \
                mock.patch.object(weekday, "click_card", lambda *a: None), \
                mock.patch.object(weekday, "travel", lambda *a, **k: weekday.ENTERED), \
                mock.patch.object(weekday, "play_dungeon", return_value="clear") as play:
            self.assertEqual(weekday._task(bot, cfg), "요일 던전 clear")
        play.assert_called_once_with(bot, 300, 3)
        self.assertTrue(bot.verified)
