"""반사 (mabi/monitor/reflex.py) — 빠른 이동을 작업 대신 이동마다 한 번."""
import unittest
from types import SimpleNamespace
from unittest import mock

from mabi.bot import Bot
from mabi.monitor import reflex


def packet_bot(traveling=True, ok_fast=True, trip=100.0):
    state = SimpleNamespace(traveling=traveling, fast_travel_ok=ok_fast, changed_at={} if trip is None else {"travel": trip})
    b = mock.Mock()
    b.packets = SimpleNamespace(ok=True, state=state)
    b.fast_travel.return_value = True
    return b


class FastTravelReflexTest(unittest.TestCase):
    def setUp(self):
        self.now = 200.0
        p = mock.patch.object(reflex.time, "monotonic", lambda: self.now)
        p.start()
        self.addCleanup(p.stop)

    def test_once_per_trip(self):
        b, r = packet_bot(), reflex.FastTravel()
        self.assertTrue(r.due(b))
        r.run(b)
        b.fast_travel.assert_called_once()
        self.assertFalse(r.due(b))  # 같은 이동엔 다시 안 누른다 (먹지 않았어도 — Bot.fast_travel 이 이미 두 번 해 봄)
        b.packets.state.changed_at["travel"] = 190.0  # 새 이동
        self.assertTrue(r.due(b))

    def test_not_due(self):
        r = reflex.FastTravel()
        self.assertFalse(r.due(packet_bot(traveling=False)))
        self.assertFalse(r.due(packet_bot(ok_fast=False)))
        self.assertFalse(r.due(packet_bot(trip=self.now - 0.1)))  # 이동 시작 직후는 조금 둔다
        self.assertFalse(r.due(packet_bot(trip=None)))

    def test_cli_when_no_packets(self):
        b, r = mock.Mock(), reflex.FastTravel()
        b.packets = SimpleNamespace(ok=False, state=None)
        b.activity.return_value = {"x": 1}
        b.auto_traveling.return_value = True
        b.fast_travel_ok.return_value = True
        self.assertTrue(r.due(b))
        r.run(b)
        self.now += reflex.CLI_EVERY + 1
        self.assertFalse(r.due(b))  # 이번 이동엔 눌렀다
        b.auto_traveling.return_value = False
        self.now += reflex.CLI_EVERY + 1
        self.assertFalse(r.due(b))  # 이동이 끝남 → 다음 이동부터 다시
        b.auto_traveling.return_value = True
        self.now += reflex.CLI_EVERY + 1
        self.assertTrue(r.due(b))

    def test_cli_looks_seldom(self):
        b, r = mock.Mock(), reflex.FastTravel()
        b.packets = SimpleNamespace(ok=False, state=None)
        b.activity.return_value = None
        r.due(b)
        r.due(b)
        b.activity.assert_called_once()


class BotReflexTest(unittest.TestCase):
    def bot(self):
        r = mock.Mock(spec=reflex.Reflex)
        r.name = "fast_travel"
        r.due.return_value = True
        b = SimpleNamespace(reflexes=True, _reflexing=False, _interrupting=False, _reflex_list=[r], _reflex_off={},
                            input_mark=7)
        r.run.side_effect = lambda bot: setattr(bot, "input_mark", 99)  # 반사가 키를 누름 (Bot.key 가 표시를 옮긴다)
        return b, r

    def test_tick_runs(self):
        b, r = self.bot()
        Bot.check_reflex(b)
        r.run.assert_called_once_with(b)
        self.assertFalse(b._reflexing)
        self.assertEqual(b.input_mark, 7)  # 작업의 마지막 입력 표시는 그대로

    def test_off_and_guards(self):
        b, r = self.bot()
        with Bot.reflex_off(b, "fast_travel"):
            Bot.check_reflex(b)
        r.run.assert_not_called()
        Bot.check_reflex(b)  # 구간이 끝나면 다시
        r.run.assert_called_once()
        for k in ("_reflexing", "_interrupting"):  # 반사 안의 기다림 · 끼어들기를 넘기는 중
            b2, r2 = self.bot()
            setattr(b2, k, True)
            Bot.check_reflex(b2)
            r2.run.assert_not_called()
        b3, r3 = self.bot()
        b3.reflexes = False  # 시험 실행(dry run)
        Bot.check_reflex(b3)
        r3.run.assert_not_called()


if __name__ == "__main__":
    unittest.main()
