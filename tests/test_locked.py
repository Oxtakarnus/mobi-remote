"""미해금 난이도·구역은 실패가 아니라 패스 (2026-12-18 시즌3 패치: 매우 어려움·글란)."""
import tomllib
import unittest
from pathlib import Path
from unittest import mock

from mabi import ocr
from mabi.exceptions import CannotProceed, Locked
from mabi.tasks import dungeon, silver

from tests.test_silver_rerun import ROUND_CFG, make_bot

ROOT = Path(__file__).resolve().parent.parent


def texts(*items):
    """find_texts 흉내: (글자, x, y)."""
    return list(items)


class PickDifficultyTest(unittest.TestCase):
    def setUp(self):
        self.bot = mock.MagicMock()

    def test_exact_match_only(self):
        # '어려움' 을 고를 때 '매우 어려움' 칸을 누르면 안 된다
        row = texts(("일반", 100, 200), ("매우 어려움", 330, 200), ("어려움", 220, 200))
        with mock.patch.object(ocr, "find_texts", return_value=row):
            dungeon.pick_difficulty(self.bot, "어려움")
        self.bot.click.assert_called_once_with((220, 200))

    def test_spaces_ignored(self):
        with mock.patch.object(ocr, "find_texts", return_value=texts(("매우어려움", 330, 200))):
            dungeon.pick_difficulty(self.bot, "매우 어려움")
        self.bot.click.assert_called_once_with((330, 200))

    def test_missing_button_is_locked(self):
        # 서리 계곡은 어려움까지 — 매우 어려움 버튼이 없다
        with mock.patch.object(ocr, "find_texts", return_value=texts(("일반", 100, 200), ("어려움", 220, 200))):
            with self.assertRaises(Locked):
                dungeon.pick_difficulty(self.bot, "매우 어려움")
        self.bot.click.assert_not_called()

    def test_unknown_difficulty_is_error(self):
        with self.assertRaises(CannotProceed) as cm:
            dungeon.pick_difficulty(self.bot, "지옥")
        self.assertNotIsInstance(cm.exception, Locked)


class EntryLockTest(unittest.TestCase):
    def check(self, by_region):
        from mabi import gamedata as gd
        regions = {tuple(gd.region(k)): v for k, v in by_region.items()}
        with mock.patch.object(ocr, "find_texts", side_effect=lambda f, r: regions.get(tuple(r), [])):
            return dungeon.entry_lock(mock.MagicMock())

    def test_dungeon_balloon_two_lines(self):
        got = self.check({"entry_locked": texts(("입장할 수 있습니다.", 1200, 940),
                                                ("매우 어려움 1층 2구역을 클리어해야", 1200, 910))})
        self.assertEqual(got, "매우 어려움 1층 2구역을 클리어해야 입장할 수 있습니다.")

    def test_field_no_mission(self):
        got = self.check({"field_no_mission": texts(("지금은 진행할 수 있는 임무가 없습니다.", 300, 520))})
        self.assertIn("임무가 없습니다", got)

    def test_open(self):
        self.assertIsNone(self.check({"entry_locked": texts(("입장하기", 1300, 950))}))


class SelectZoneTest(unittest.TestCase):
    def test_zone_not_shown_is_locked(self):
        bot = mock.MagicMock()
        bot.find.return_value = None  # 안 깬 보스 구역은 '1-3' 글자 없이 해골만
        with self.assertRaises(Locked):
            dungeon.select_zone(bot, "", 1, 3)


class SilverPassTest(unittest.TestCase):
    def test_locked_is_pass_not_failure(self):
        bot = make_bot(coins=73)
        bot.verified = False
        field = mock.Mock(side_effect=Locked("지금은 진행할 수 있는 임무가 없습니다."))
        dung = mock.Mock(side_effect=Locked("일반 2층 3구역을 클리어해야 입장할 수 있습니다."))
        bot.read_counter.side_effect = [73, 73]
        with mock.patch.object(silver, "field_once", field), mock.patch.object(silver, "dungeon_once", dung):
            note = silver.run(bot, ROUND_CFG)  # 실패로 끝나지 않는다
        self.assertIn("사냥터 패스(미해금)", note)
        self.assertIn("던전 패스(미해금)", note)
        self.assertIs(bot.verified, True)       # 남은 은동전으로 '아직 남음' 이 되지 않게
        self.assertEqual((field.call_count, dung.call_count), (1, 1))  # 한 번 더 돌지 않는다

    def test_locked_with_blocked_still_fails(self):
        # 다른 종류가 진짜로 막혔으면 (장소를 못 찾음) 그건 여전히 실패
        bot = make_bot(coins=73)
        bot.verified = False
        field = mock.Mock(side_effect=Locked("임무 없음"))
        dung = mock.Mock(side_effect=CannotProceed("지역 맵에서 '피오드 던전' 을 고르지 못함"))
        with mock.patch.object(silver, "field_once", field), mock.patch.object(silver, "dungeon_once", dung):
            with self.assertRaises(CannotProceed):
                silver.run(bot, ROUND_CFG)


class GlanPlacesTest(unittest.TestCase):
    def test_glan_places(self):
        cfg = tomllib.loads((ROOT / "config.default.toml").read_text(encoding="utf-8"))
        towns = cfg["map"]["towns"]
        self.assertIn("글란", towns)
        for name, index in (("서리 계곡", 1), ("거인의 무덤", 2)):
            p = cfg["places"][name]
            self.assertEqual((p["town"], p["index"]), ("글란", index))
            self.assertTrue((ROOT / "templates" / f"{p['label']}.png").exists(), p["label"])


if __name__ == "__main__":
    unittest.main()
