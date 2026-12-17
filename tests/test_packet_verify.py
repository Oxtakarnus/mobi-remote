"""숙제 완료 확인을 패킷으로 먼저 — 검은 구멍 깬 목록, 요일 던전 추천 항목, 지금 마을 (화면은 최후)."""
import logging
import unittest
from datetime import datetime
from types import SimpleNamespace
from unittest import mock

from mabi.packet_monitor import PacketState
from mabi.profile import game_day_start
from mabi.tasks import black_hole, weekday, worldmap

CFG = {"black_hole": {"achieved": "x"}, "weekday_dungeon": {"achieved": "y"}}


def bot_with(**state):
    st = PacketState(**state)
    # CLI 는 답하지 않는 것으로 — 패킷만으로 판단하는 길을 본다
    return SimpleNamespace(packets=SimpleNamespace(ok=True, state=st), state=SimpleNamespace(available=lambda: False),
                           log=logging.getLogger("test"))


class DayStartTest(unittest.TestCase):
    def test_before_six_is_yesterday(self):
        self.assertEqual(game_day_start(datetime(2026, 10, 25, 5, 59)), datetime(2026, 10, 24, 6, 0))
        self.assertEqual(game_day_start(datetime(2026, 10, 25, 13, 0)), datetime(2026, 10, 25, 6, 0))


class BlackHoleTest(unittest.TestCase):
    def ms(self, *a):
        return int(datetime(*a).timestamp() * 1000)

    def test_cleared_today_skips_screen(self):
        bot = bot_with(dimensions_cleared=[self.ms(2026, 10, 25, 13, 10)])
        with mock.patch.object(black_hole, "game_day_start", lambda: datetime(2026, 10, 25, 6)), \
                mock.patch.object(black_hole, "daily_achieved", side_effect=AssertionError("화면을 열면 안 됨")):
            self.assertTrue(black_hole.verify(bot, CFG))

    def test_yesterday_or_empty_falls_back_to_screen(self):
        for times in ([self.ms(2026, 10, 25, 5, 50)], [], None):
            bot = bot_with(dimensions_cleared=times)
            with mock.patch.object(black_hole, "game_day_start", lambda: datetime(2026, 10, 25, 6)), \
                    mock.patch.object(black_hole, "daily_achieved", return_value=False) as screen:
                self.assertFalse(black_hole.verify(bot, CFG))
                screen.assert_called_once()


    def run_bh(self, weekly, goes=False):
        """CLI 성장 가이드에 일일 줄이 없으면 (12-17 패치) 주간 횟수로 남았나를 알고, 남았으면 가이드에서 간다."""
        bot = bot_with(dimensions_cleared=[])
        bot.state = SimpleNamespace(available=lambda: True)
        bot.resumed_at = lambda *a: False
        bot.step = lambda *a, **k: None
        bot.snapshot = lambda *a: SimpleNamespace(name="shot.png")
        cfg = {"black_hole": {"space_keyword": "검은 구멍", "card": "c", "achieved": "guide_daily_blackhole"}}
        with (mock.patch.object(black_hole, "game_space", return_value="이멘 마하"),
              mock.patch.object(black_hole, "growth_done", side_effect=lambda b, t, day="Daily": None if day == "Daily" else weekly),
              mock.patch.object(black_hole, "go_from_guide", return_value=goes) as go):
            try:
                out = black_hole.run(bot, cfg)
            except black_hole.NotSeen as e:
                out = e
        return out, go

    def test_run_skips_when_weekly_spent(self):
        out, go = self.run_bh(True)
        self.assertEqual(out, "완료 (주간 횟수를 다 씀)")
        go.assert_not_called()

    def test_run_goes_by_top_panel_name(self):
        out, go = self.run_bh(None)
        self.assertTrue(str(out).startswith("검은 구멍 없음"))
        go.assert_called_once_with(mock.ANY, "검은 구멍", weekly=True, card="c")

    def test_left_but_not_seen_is_reported(self):
        out, go = self.run_bh(False)
        self.assertIsInstance(out, black_hole.NotSeen)


class WeekdayTest(unittest.TestCase):
    def test_recommend_weekday_means_not_done(self):
        with mock.patch.object(weekday, "daily_achieved", side_effect=AssertionError("화면을 열면 안 됨")):
            self.assertFalse(weekday.verify(bot_with(recommend=2), CFG))

    def test_other_recommend_uses_screen(self):
        # 5(가방 정리)가 2 를 가린 것일 수도 있다
        with mock.patch.object(weekday, "daily_achieved", return_value=True) as screen:
            self.assertTrue(weekday.verify(bot_with(recommend=5), CFG))
            screen.assert_called_once()


class TownTest(unittest.TestCase):
    def test_other_town(self):
        self.assertTrue(worldmap.other_town(bot_with(channel=1, channel_type="Field", channel_name="콜헨"), "이멘마하"))
        self.assertFalse(worldmap.other_town(bot_with(channel=1, channel_type="Field", channel_name="이멘 마하"), "이멘마하"))

    def test_unknown_or_not_town(self):
        self.assertFalse(worldmap.other_town(bot_with(channel=1, channel_type="BattleField", channel_name="창백한 산"), "이멘마하"))
        self.assertFalse(worldmap.other_town(bot_with(), "이멘마하"))
        self.assertFalse(worldmap.other_town(bot_with(channel=1, channel_type="Field", channel_name="콜헨", loading=True), "이멘마하"))


if __name__ == "__main__":
    unittest.main()
