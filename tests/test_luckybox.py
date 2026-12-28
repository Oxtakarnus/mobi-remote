"""럭키박스 10회 개봉 반복 (mabi.tasks.luckybox) — 화면 글자를 차례로 흉내 낸다."""
import unittest
from pathlib import Path
from unittest import mock

from mabi.exceptions import CannotProceed
from mabi.tasks import luckybox

RESULT = lambda n: [("Space", 960, 978), (f"{n + 10:,}/1", 750, 1010), ("1회 개봉", 850, 1010),  # noqa: E731
                    (f"{n:,}/10", 1050, 1010), ("10회 개봉", 1180, 1010)]
SKIP = [("장면 넘기기", 1803, 45)]


class FakeBot:
    """screens: 화면 한 장마다 (아래 버튼 글자, 오른쪽 위 글자). 화면은 프레임을 읽을 때마다 한 장씩 넘어가고 끝에서 멈춘다."""

    def __init__(self, screens):
        self.screens, self.i = screens, -1
        self.keys, self.clicks = [], []
        self.log = mock.Mock()
        self.snapshot = mock.Mock(return_value=Path("x.png"))

    def frame(self):
        self.i = min(self.i + 1, len(self.screens) - 1)
        return self.i

    def key(self, k):
        self.keys.append(k)

    def click(self, at):
        self.clicks.append(tuple(at))

    def sleep(self, *a):
        pass


def texts(bot):
    def find(frame, region):
        bottom, top = bot.screens[frame]
        return top if region[1] < 100 else bottom
    return find


class LuckyboxTest(unittest.TestCase):
    def run_bot(self, screens, fn):
        bot = FakeBot(screens)
        with mock.patch.object(luckybox, "find_texts", texts(bot)):
            return bot, fn(bot)

    def test_reads_tickets(self):
        _, n = self.run_bot([(RESULT(1290), [])], luckybox.tickets)
        self.assertEqual(n, 1290)

    def test_no_button(self):
        _, n = self.run_bot([([("구성품 보기", 0, 0)], [])], luckybox.tickets)
        self.assertIsNone(n)

    def test_round_skips_scene(self):
        bot, left = self.run_bot([([], []), ([], SKIP), (RESULT(1280), [])],
                                 lambda b: luckybox.open_round(b, 1290))
        self.assertEqual(left, 1280)
        self.assertEqual(bot.keys, ["space"])
        self.assertEqual(bot.clicks, [(1803, 45)])

    def test_early_count_is_not_done(self):
        """버튼 숫자가 연출보다 먼저 줄어도 연출을 지난 뒤에야 끝난 것."""
        bot, left = self.run_bot([(RESULT(1280), []), ([], SKIP), (RESULT(1280), [])],
                                 lambda b: luckybox.open_round(b, 1290))
        self.assertEqual(left, 1280)
        self.assertEqual(bot.clicks, [(1803, 45)])

    def test_blind_click_when_skip_unread(self):
        bot = FakeBot([([], [])] * 3 + [(RESULT(1280), [])])
        clock = iter(range(0, 1000, 3))
        with mock.patch.object(luckybox, "find_texts", texts(bot)), \
                mock.patch.object(luckybox.time, "monotonic", lambda: next(clock)):
            self.assertEqual(luckybox.open_round(bot, 1290), 1280)
        self.assertIn((1803, 45), bot.clicks)  # 글자 없이 그 자리를 누름

    def test_repeat_until_short(self):
        screens = [(RESULT(20), []), ([], SKIP), (RESULT(10), []), ([], SKIP), (RESULT(0), [])]
        bot, r = self.run_bot(screens, luckybox.repeat)
        self.assertEqual(r, {"rounds": 2, "left": 0})
        self.assertEqual(bot.keys, ["space", "space"])

    def test_not_open(self):
        with self.assertRaises(CannotProceed):
            self.run_bot([([], [])], luckybox.repeat)


if __name__ == "__main__":
    unittest.main()
