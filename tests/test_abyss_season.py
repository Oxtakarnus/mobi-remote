"""어비스 시즌 번호·새 시즌 먼저·난이도 내려 맞추기·주말 저장값 바로잡기 (2026-12-21)."""
import datetime as dt
import unittest
from unittest import mock

from mabi import gamedata as gd
from mabi.tasks import entry, weekend

KST = dt.timezone(dt.timedelta(hours=9))
NOW = dt.datetime(2026, 12, 21, 12, 0, tzinfo=KST)


class SeasonTest(unittest.TestCase):
    def test_numbers(self):
        self.assertEqual(gd.abyss_season("해저에 버려진 신전"), 3)
        self.assertEqual(gd.abyss_season("허상의 정박지"), 2)
        self.assertEqual(gd.abyss_season("가라앉은 유적"), 0)
        self.assertEqual(gd.abyss_season("없는 던전"), 0)
        self.assertEqual(gd.abyss_label("환영의 닻"), "시즌3 · 환영의 닻")

    def test_new_season_first(self):
        names = list(gd.abysses(NOW))
        seasons = [gd.abyss_season(n) for n in names]
        self.assertEqual(seasons, sorted(seasons, reverse=True))
        self.assertEqual(names[:3], ["해저에 버려진 신전", "환영의 닻", "진홍의 요람"])


class LevelRankTest(unittest.TestCase):
    def test_order(self):
        names = ["솔로", "입문", "일반", "어려움", "매우 어려움", "매우 어려움2", "지옥1", "지옥10"]
        ranks = [gd.level_rank(x) for x in names]
        self.assertEqual(ranks, sorted(ranks))
        self.assertEqual(gd.level_rank("매우어려움"), gd.level_rank("매우 어려움"))
        self.assertIsNone(gd.level_rank("최고"))

    def test_widen(self):
        # 아직 안 연 새 시즌도 매우 어려움2 까지 고를 수 있다 (들어갈 때 낮춘다)
        by = gd.widen({"새": ["입문", "어려움"], "옛": ["입문", "매우 어려움2", "매우 어려움"]})
        self.assertEqual(by["새"], ["입문", "어려움", "매우 어려움", "매우 어려움2"])
        self.assertEqual(by["새"], by["옛"])


def run_pick(want, seen):
    bot = mock.MagicMock()
    with mock.patch.object(entry, "find_texts", return_value=[(t, 100, 100 + i) for i, t in enumerate(seen)]), \
            mock.patch.object(entry.gd, "region", return_value=(0, 0, 10, 10)), \
            mock.patch.object(entry.ui_text, "click") as click:
        got = entry.pick_level(bot, want, "abyss_difficulty", "abyss")
    return got, click


class PickLevelTest(unittest.TestCase):
    def test_present(self):
        got, click = run_pick("어려움", ["입문", "어려움", "매우 어려움"])
        self.assertEqual(got, "어려움")
        self.assertEqual(click.call_args.args[1], "어려움")

    def test_steps_down_to_highest_lower(self):
        got, click = run_pick("매우 어려움2", ["입문", "어려움"])
        self.assertEqual(got, "어려움")  # '매우 어려움' 글자 안의 '어려움' 에 속지 않는다
        self.assertEqual(click.call_args.args[1], "어려움")

    def test_nothing_lower_keeps_want(self):
        got, click = run_pick("입문", ["어려움", "매우 어려움"])
        self.assertEqual(got, "입문")
        self.assertEqual(click.call_args.args[1], "입문")


class WeekendTest(unittest.TestCase):
    def cfg(self, raid_name, dungeon):
        return {"raid": {"raid": "", "difficulty": "어려움"}, "abyss": {"dungeon": "", "difficulty": "어려움"},
                "weekend": {"raid": {"raid": raid_name, "difficulty": "매우 어려움", "mode": "party"},
                            "abyss": {"dungeon": dungeon, "difficulty": "매우 어려움2", "mode": "party"}}}

    def test_gone_raid_replaced(self):
        with mock.patch.object(weekend.raid, "raids", return_value={"크라테야": ["입문", "어려움"]}):
            self.assertEqual(weekend.picked(self.cfg("화이트 서큐버스", "모든 어비스"), "raid")["raid"], "크라테야")
            self.assertEqual(weekend.picked(self.cfg("크라테야", "모든 어비스"), "raid")["raid"], "크라테야")

    def test_all_abyss_kept_and_union(self):
        self.assertEqual(weekend.picked(self.cfg("x", "모든 어비스"), "abyss")["dungeon"], "모든 어비스")
        with mock.patch.object(weekend.gd, "abysses", return_value={"새": ["입문", "어려움"], "옛": ["입문", "매우 어려움2"]}), \
                mock.patch.object(weekend.raid, "raids", return_value={}):
            c = weekend.choices({"weekend": {"raid": {}, "abyss": {}}})
        self.assertEqual(c["abyss"]["party"]["모든 어비스"], ["입문", "어려움", "매우 어려움2"])


if __name__ == "__main__":
    unittest.main()
