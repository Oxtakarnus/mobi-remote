"""공물 개수 이중 확인과 '퀘스트 안 뜸' 진단 (2026-12-24)."""
import unittest
from types import SimpleNamespace
from unittest import mock

from mabi.exceptions import CannotProceed
from mabi.tasks import tribute

C = {"cost": 2}


def bot(cli=2, hud=2, quests=(), main=True):
    st = mock.Mock()
    st.available.return_value = True
    st.currency_entry.return_value = None if cli is None else {"DisplayName": "마족 공물", "Amount": cli}
    st.query.return_value = [{"QuestTitle": t} for t in quests]
    b = mock.Mock()
    b.state = st
    b.counters = {"cli_names": {"tribute": "마족 공물"}, "tribute": [0, 0, 1, 1]}
    b.digits.read_stable.return_value = hud
    b.at_main.return_value = main
    b.snapshot.return_value = SimpleNamespace(name="shot.png")
    return b


class ReadCount(unittest.TestCase):
    def test_smaller_wins(self):
        r = tribute.read_count(bot(cli=2, hud=1))
        self.assertEqual((r["cli"], r["hud"], r["count"]), (2, 1, 1))

    def test_hud_only_on_main(self):
        b = bot(cli=3, hud=1, main=False)
        self.assertEqual(tribute.read_count(b)["count"], 3)
        b.digits.read_stable.assert_not_called()

    def test_one_side(self):
        self.assertEqual(tribute.read_count(bot(cli=None, hud=2))["count"], 2)
        self.assertIsNone(tribute.read_count(bot(cli=None, hud=None))["count"])


class NoQuest(unittest.TestCase):
    def test_short_is_not_failure(self):
        msg = tribute.no_quest(bot(cli=1, hud=1), C, {"cli": 2, "hud": None, "count": 2}, 900)
        self.assertIn("진행 없음", msg)
        self.assertIn("처음엔 2개", msg)

    def test_reason_kept(self):
        with mock.patch.object(tribute, "open_tab"), self.assertRaises(CannotProceed) as e:
            tribute.no_quest(bot(quests=("다른 퀘스트",)), C, {"cli": 2, "hud": 2, "count": 2}, 900)
        s = str(e.exception)
        self.assertIn("CLI 2 · 화면 2", s)
        self.assertIn("다른 퀘스트", s)
        self.assertIn("shot.png", s)

    def test_shot_failure_still_reports(self):
        with mock.patch.object(tribute, "open_tab", side_effect=RuntimeError("x")), self.assertRaises(CannotProceed):
            tribute.no_quest(bot(), C, {"cli": 2, "hud": 2, "count": 2}, 900)


if __name__ == "__main__":
    unittest.main()
