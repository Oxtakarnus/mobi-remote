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


class SceneReflexTest(unittest.TestCase):
    def setUp(self):
        self.now = 100.0
        p = mock.patch.object(reflex.time, "monotonic", lambda: self.now)
        p.start()
        self.addCleanup(p.stop)

    def bot(self, kind="Field", cutscene=True, may=True, button=True):
        state = SimpleNamespace(cutscene=cutscene, channel_type=kind, changed_at={"cutscene": 99.0})
        b = mock.Mock()
        b.packets = SimpleNamespace(ok=True, state=state)
        b.may_skip_scene.return_value = may
        b.skip_button.return_value = ("scene", (1805, 44)) if button else None
        return b

    def test_clicks_button_only(self):
        b, r = self.bot(button=False), reflex.Scene()
        self.assertTrue(r.due(b))
        r.run(b)
        b.click.assert_not_called()      # 버튼이 아직 없음 — 자리를 짐작해 누르지 않는다
        self.assertFalse(r.due(b))       # 바로 다시 보지 않는다
        self.now += reflex.SCENE_LOOK
        b.skip_button.return_value = ("scene", (1805, 44))
        self.assertTrue(r.due(b))
        r.run(b)
        b.click.assert_called_once_with((1805, 44))

    def test_limits(self):
        b, r = self.bot(), reflex.Scene()
        for _ in range(reflex.SCENE_CLICKS):
            self.now += reflex.SCENE_LOOK
            self.assertTrue(r.due(b))
            r.run(b)
        self.now += reflex.SCENE_LOOK
        self.assertFalse(r.due(b))       # 이 연출엔 그만
        b.packets.state.changed_at["cutscene"] = self.now  # 새 연출
        self.assertTrue(r.due(b))
        self.now += reflex.SCENE_FIND + 1
        self.assertFalse(r.due(b))       # 너무 오래된 연출

    def test_keeps_content_and_policy(self):
        for kind in ("InstanceDungeon", "InstanceAbyssDungeon", "InstanceRaidLobby", "BattleField", "FieldBoss"):
            self.assertFalse(reflex.Scene().due(self.bot(kind=kind)), kind)  # 판 안 연출은 그 작업 규칙대로
        self.assertTrue(reflex.Scene().due(self.bot(kind=None)))  # 맵 모름 — 밖으로 본다
        self.assertFalse(reflex.Scene().due(self.bot(cutscene=False)))
        self.assertFalse(reflex.Scene().due(self.bot(may=False)))  # scene_skip 꺼짐·reflex_off("scene")·뒤에서 돎


class ClearTouchTest(unittest.TestCase):
    def setUp(self):
        self.now = 100.0
        p = mock.patch.object(reflex.time, "monotonic", lambda: self.now)
        p.start()
        self.addCleanup(p.stop)

    def bot(self, dungeon="Cleared", cutscene=False):
        state = SimpleNamespace(dungeon_state=dungeon, field_state=None, cutscene=cutscene, in_dialogue=False,
                                channel_type="InstanceDungeon")
        b = mock.Mock()
        b.packets = SimpleNamespace(ok=True, state=state)
        return b

    def run_with(self, b, r, touch=False, ocr=False, reward=False):
        with mock.patch("mabi.monitor.detect.reward_button", return_value=reward),                 mock.patch("mabi.tasks.clear.touch_prompt", return_value=touch),                 mock.patch("mabi.tasks.clear.touch_prompt_visible", return_value=ocr),                 mock.patch("mabi.tasks.clear.tap_blank") as blank:
            r.run(b)
        return blank

    def test_touch_then_hands_off_at_reward(self):
        b, r = self.bot(), reflex.ClearTouch()
        self.assertTrue(r.due(b))
        self.run_with(b, r, touch=True)
        b.key.assert_called_once_with("space")   # 글자를 봤으면 Space
        self.assertFalse(r.due(b))               # 1초 안엔 다시 안 본다
        self.now += reflex.TOUCH_LOOK
        self.assertTrue(r.due(b))
        self.run_with(b, r, reward=True)
        self.now += reflex.TOUCH_LOOK
        self.assertFalse(r.due(b))               # 보상 화면 — 작업 몫
        b.packets.state.dungeon_state = "NotInDungeon"
        self.assertFalse(r.due(b))
        b.packets.state.dungeon_state = "Cleared"  # 다음 판 클리어
        self.assertTrue(r.due(b))

    def test_blind_taps_and_scene(self):
        b, r = self.bot(), reflex.ClearTouch()
        r.due(b)
        self.assertTrue(self.run_with(b, r).called)          # 못 봤으면 빈 곳 (Space 아님)
        b.key.assert_not_called()
        b.packets.state.cutscene = True
        self.now += reflex.TOUCH_LOOK
        self.assertFalse(r.due(b))                           # 연출 중엔 안 누른다
        b.packets.state.cutscene = False
        self.now += reflex.BLIND_LATER
        self.assertTrue(r.due(b))
        self.assertFalse(self.run_with(b, r).called)         # 던전은 연출 뒤엔 글자가 보일 때만

    def test_not_due(self):
        r = reflex.ClearTouch()
        self.assertFalse(r.due(self.bot(dungeon="InProgress")))
        b = self.bot()
        b.packets.ok = False
        self.assertFalse(r.due(b))                           # 패킷이 없으면 작업이 직접
        b = self.bot()
        b.packets.state.channel_type = "InstanceAbyssDungeon"
        self.assertFalse(reflex.ClearTouch().due(b))         # 어비스는 따로 (abyss.to_reward)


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

    def test_scene_off_section(self):
        b = SimpleNamespace(scene_skip=True, _reflex_off={}, behind=lambda: False)
        may = lambda: Bot.may_skip_scene(b)
        b.reflex_is_off = lambda n: Bot.reflex_is_off(b, n)
        self.assertTrue(may())
        with Bot.reflex_off(b, "scene"):
            self.assertFalse(may())  # 던전 등을 도는 구간
        self.assertTrue(may())
        b.scene_skip = False  # 어비스 반복
        self.assertFalse(may())


if __name__ == "__main__":
    unittest.main()
