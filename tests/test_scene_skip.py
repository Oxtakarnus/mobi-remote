"""어비스·레이드 '연출은 항상 스킵' (사용자 11-30) — 연출 넘기기(scenes.SceneSkip)·판 뼈대(Fight)·반복(Repeat)·카드."""
import threading
import unittest
from unittest import mock

from mabi.packet_monitor import PacketMonitor
from mabi.place import ABYSS


def scene_bot(boss=False):
    m = PacketMonitor(None)
    m.apply("channel.entering", {"channel": 1, "channel_type": ABYSS, "channel_name": "어비스"})
    if boss:
        m.apply("abyss.campfire", {})
    m.apply("cutscene.play", {})
    bot = mock.MagicMock(packets=m)
    bot.cfg = {"timing": {"scene_press": 2.5}}
    return m, bot


def clocked(fn):
    t = [0.0]

    def clock():
        t[0] += 0.25
        return t[0]
    with mock.patch("mabi.tasks.scenes.time.sleep"), mock.patch("mabi.tasks.scenes.time.monotonic", side_effect=clock):
        return fn()


class SceneSkipTest(unittest.TestCase):
    def test_button(self):
        from mabi.tasks.scenes import SceneSkip
        m, bot = scene_bot()
        bot.skip_button.return_value = ("scene", "hit")
        bot.wait_packet.return_value = True
        self.assertTrue(clocked(SceneSkip(bot).run))
        bot.click.assert_called_once_with("hit")
        bot.long_press.assert_not_called()

    def test_long_press_when_no_button(self):
        """버튼이 끝내 안 보이는 연출(그 주 첫 입장 — 드릴처럼 길게 눌러야 함)은 버튼 자리를 한 번 눌러 보고 길게 누른다."""
        from mabi.tasks import scenes
        m, bot = scene_bot()
        bot.skip_button.return_value = None
        bot.at_main.return_value = False
        bot.wait_packet.side_effect = [False, True]
        self.assertTrue(clocked(scenes.SceneSkip(bot, press=True).run))
        bot.click.assert_called_once_with(scenes.SKIP_XY)
        bot.long_press.assert_called_once()
        self.assertEqual(bot.long_press.call_args.args[2], 2.5)
        self.assertIn("길게 누름", bot.log.info.call_args.args[0])

    def test_no_long_press_without_press(self):
        from mabi.tasks.scenes import SceneSkip
        m, bot = scene_bot()
        bot.skip_button.return_value = None
        bot.at_main.return_value = False
        bot.wait_packet.return_value = False
        self.assertFalse(clocked(SceneSkip(bot).run))
        bot.long_press.assert_not_called()

    def test_due_once_per_scene(self):
        from mabi.tasks.scenes import SceneSkip
        m, bot = scene_bot()
        bot.skip_button.return_value = None
        sk = SceneSkip(bot)
        self.assertTrue(sk.due())
        clock = iter(range(0, 1000, 3))
        with mock.patch("mabi.tasks.scenes.time.sleep"), \
                mock.patch("mabi.tasks.scenes.time.monotonic", side_effect=lambda: next(clock)):
            sk.run()
        self.assertFalse(sk.due())  # 같은 연출은 다시 안 본다
        m.apply("cutscene.end", {})
        self.assertFalse(sk.due())
        m.apply("cutscene.play", {})
        m.state.changed_at["cutscene"] += 1
        self.assertTrue(sk.due())   # 다음 연출 (보스 등장 등)

    def test_boss_only(self):
        from mabi.tasks.scenes import SceneSkip
        _, bot = scene_bot()
        self.assertFalse(SceneSkip(bot, boss_only=True).due())
        _, bot = scene_bot(boss=True)
        self.assertTrue(SceneSkip(bot, boss_only=True).due())


class FightTest(unittest.TestCase):
    def test_scene_first(self):
        """연출이 오면 바퀴 맨 앞에서 넘기고, 다음 바퀴부터 하던 대로."""
        from mabi.tasks.fight import Fight

        class F(Fight):
            n = 0

            def packet_end(self):
                self.n += 1
                return "clear"
        bot = mock.MagicMock()
        scenes = mock.MagicMock()
        scenes.due.side_effect = [True, False]
        with mock.patch("mabi.monitor.Ctx"):
            f = F(bot, 600, scenes=scenes)
        self.assertEqual(f.run(), "clear")
        scenes.run.assert_called_once()
        self.assertEqual(f.n, 1)

    def test_wake_on_scene(self):
        from mabi.tasks.fight import Fight
        scenes = mock.MagicMock()
        scenes.due.return_value = True
        with mock.patch("mabi.monitor.Ctx"):
            self.assertTrue(Fight(mock.MagicMock(), 600, scenes=scenes)._wake(object()))
            self.assertFalse(Fight(mock.MagicMock(), 600)._wake(object()))

    def test_abyss_spear_hands_over(self):
        """연출을 모두 넘기면 물결 보스 연출도 그쪽이 맡는다 (두 번 누르지 않게)."""
        from mabi.tasks import abyss
        bot = mock.MagicMock()
        with mock.patch.object(abyss, "SpearDodge") as sd, mock.patch("mabi.monitor.Ctx"):
            sd.return_value.scene_off = False
            p = abyss.AbyssPlay(bot, 600, True, None, None, scenes=mock.MagicMock())
        self.assertTrue(p.spear.scene_off)


class RepeatTest(unittest.TestCase):
    def rep(self, **a):
        from mabi.tasks.raid import RaidRepeat
        cfg = {"raid": {"raid": "카브락", "run_timeout": 600, "background": True, **a}}
        return RaidRepeat(mock.MagicMock(), cfg)

    def test_front_when_on(self):
        r = self.rep(skip_scenes=True)
        self.assertFalse(r.behind)
        self.assertTrue(r.scenes.press)

    def test_off_keeps_background(self):
        r = self.rep()
        self.assertTrue(r.behind)
        self.assertIsNone(r.scenes)

    def test_round_passes_scenes(self):
        r = self.rep(skip_scenes=True)
        play = mock.Mock(return_value="clear")
        r.play_round(play, "raid_play")
        self.assertIs(play.call_args.kwargs["scenes"], r.scenes)


class CardTest(unittest.TestCase):
    X = {"id": 1, "runs": 1, "slot": 2, "dungeon": "흩어진 물길", "difficulty": "매우 어려움2", "mode": "party"}

    def test_detail(self):
        from gui_app.queue_api import AbyssKind
        self.assertIn("연출 스킵", AbyssKind.detail({**self.X, "skipScenes": True}))
        self.assertNotIn("연출 스킵", AbyssKind.detail(self.X))

    def test_run_passes_option(self):
        from gui_app.queue_api import AbyssKind
        got = []
        for card in ({**self.X, "skipScenes": True}, self.X):
            api = mock.MagicMock()
            api._q_fit.return_value = False
            api._busy_reason.return_value = None
            api._rep.return_value.result = {"type": "done"}

            def launch(kind, v, on_event):
                got.append(v["skip_scenes"])
                t = threading.Thread(target=lambda: None)
                t.start()
                return t
            api._repeat_launch.side_effect = launch
            AbyssKind(api).run(mock.MagicMock(session={}), card)
        self.assertEqual(got, [True, False])

    def test_card_keeps_field(self):
        from mabi.craft import queue
        self.assertIn("skipScenes", queue.FIELDS)  # 빠지면 다시 켰을 때 연출을 기다린다


if __name__ == "__main__":
    unittest.main()
