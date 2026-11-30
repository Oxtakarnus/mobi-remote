"""일일 미션 '선물 받기' — 목록을 조금씩 내려가며 못 받은 선물이 없어질 때까지 받는다 (mabi.tasks.daily_mission)."""
import logging
import tomllib
import unittest
from pathlib import Path
from types import SimpleNamespace

import numpy as np

from mabi.tasks import daily_mission

CFG = tomllib.loads((Path(__file__).resolve().parent.parent / "config.default.toml").read_text(encoding="utf-8"))


class FakePackets:
    ok = True

    def __init__(self):
        self.seq = 0
        self.got = []

    def mark(self):
        return self.seq

    def wait(self, keys, timeout, after=None, check=None):
        return self.got[-1] if self.got and self.got[-1].seq > after else None


class FakeBot:
    """미션 11개가 두 칸씩 6줄. 화면에는 3줄이 보이고 휠 3칸에 한 줄씩 내려간다."""

    def __init__(self, gifts):
        self.gifts = set(gifts)  # 선물을 못 받은 미션 번호 (0~10)
        self.top = 0
        self.hidden = False  # 지금 창에서 버튼이 안 잡힘 (연금술에서 ESC 로 돌아온 창 — 2026-10-25)
        self.opened = 0
        self.packets = FakePackets()
        self.log = logging.getLogger("test")
        self.state = SimpleNamespace(query=lambda name: [
            {"Title": str(i), "IsCompleted": True, "IsRewardReceived": i not in self.gifts} for i in range(11)])

    def scroll(self, x, y, notches):
        self.top = 0 if notches > 0 else min(self.top + 1, 3)

    def sleep(self, a, b=None):
        pass

    def frame(self):
        return np.full((1080, 1920, 3), self.top * 40, dtype=np.uint8)

    def exists(self, name):
        return True

    def to_main(self):
        self.opened += 1

    def key(self, k):
        pass

    def wait(self, name, timeout=None):
        self.hidden = False  # 창을 새로 열면 받을 카드가 보인다

    def snapshot(self, name):
        return SimpleNamespace(name=name)

    def find_all(self, name):
        if self.hidden:
            return []
        rows = range(self.top, self.top + 3)
        return [SimpleNamespace(i=i) for i in sorted(self.gifts) if i // 2 in rows]

    def click(self, b):
        self.gifts.discard(b.i)
        self.packets.seq += 1
        self.packets.got.append(SimpleNamespace(seq=self.packets.seq, key="dm.reward_ok"))


class GiftTest(unittest.TestCase):
    def tearDown(self):
        daily_mission._locked.clear()  # 못 받는 멤버십 미션은 그날 계정 몫으로 남는다 — 시험끼리 섞이지 않게

    def test_middle_rows_are_not_skipped(self):
        bot = FakeBot([1, 2, 5, 6, 7, 9, 10])
        self.assertEqual(daily_mission.claim_gifts(bot, CFG["daily_mission"]), 7)
        self.assertFalse(bot.gifts)

    def test_reopens_window_when_buttons_not_found(self):
        bot = FakeBot([0, 1])
        bot.hidden = True
        self.assertEqual(daily_mission.claim_gifts(bot, CFG["daily_mission"]), 2)
        self.assertEqual(bot.opened, 1)

    def test_membership_only_gifts_are_skipped_after_one_pass(self):
        """멤버십이 아닌 계정: 멤버십 전용 미션은 다 해도 '선물 받기' 버튼이 없다 → 한 번 훑고 그날은 건너뜀."""
        bot = FakeBot([3, 9, 10])
        bot.character = {"slot": 7}
        locked = {9, 10}
        shown = bot.find_all
        bot.find_all = lambda name: [b for b in shown(name) if b.i not in locked]
        c = {**CFG["daily_mission"], "membership": ["9", "10"]}
        self.assertEqual(daily_mission.claim_gifts(bot, c), 1)
        self.assertEqual(bot.opened, 0)  # 다시 열어 훑지 않음
        self.assertEqual(daily_mission.locked(bot), {"9", "10"})
        self.assertEqual(daily_mission.claimable(bot), [])
        other = FakeBot([9, 10])  # 같은 날 다른 캐릭터 — 멤버십은 계정 몫이라 훑지 않는다
        other.character = {"slot": 8}
        other.find_all = lambda name: self.fail("목록을 훑음")
        self.assertEqual(daily_mission.claim_gifts(other, c), 0)

    def test_membership_titles_from_sheet(self):
        """멤버십 전용 제목은 게임 시트가 먼저, 못 읽으면 설정의 손 목록."""
        from unittest import mock
        with mock.patch.object(daily_mission.sheetfacts, "get", return_value=["가", "나"]):
            self.assertEqual(daily_mission.members_only({"membership": ["다"]}), {"가", "나"})
        with mock.patch.object(daily_mission.sheetfacts, "get", return_value=None):
            self.assertEqual(daily_mission.members_only({"membership": ["다"]}), {"다"})

    def test_nothing_to_claim_never_clicks(self):
        bot = FakeBot([])
        self.assertEqual(daily_mission.claim_gifts(bot, CFG["daily_mission"]), 0)


if __name__ == "__main__":
    unittest.main()
