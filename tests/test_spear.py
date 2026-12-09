"""흩어진 물길 투창병 속성 패턴 — 패킷 상태(spear.SpearState)와 이동 키 고르기."""
import math
import re
import tempfile
import time
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

from mabi.packet_monitor import PacketMonitor
from mabi.spear import (FANG_KIND, RIFT_PASS, RIFTS, SHAMAN_ATTR, SPEAR_ATTR, SPEAR_MARK, TARGET_MARK, WAVE_KIND,
                        exits, wave_line)
from mabi.tasks.spear import SpearDodge
from mabi.tictactoe import FORECAST, choose

ME, OTHER, SPEAR = 100, 200, 300
LAYOUT = {"독": (-10, 142), "번개": (-10, 151), "얼음": (-10, 160), "불": (10, 142), "어둠": (10, 151), "빛": (10, 160)}
SH = {n: 1000 + i for i, n in enumerate(LAYOUT)}
BUFF = {v: k for k, v in SHAMAN_ATTR.items()}
SPEAR_BUFF = {v: k for k, v in SPEAR_ATTR.items()}


class SpearStateTest(unittest.TestCase):
    def setUp(self):
        self.m = PacketMonitor(None)
        self.m.status = "running"
        self.m.state.me = ME
        self.enter("흩어진 물길 (어비스 시즌2 3구역 매우 어려움2 솔로)")

    def enter(self, name, kind="InstanceAbyssDungeon"):
        self.m.apply("channel.entering", {"channel": 1, "channel_type": kind, "channel_name": name})

    def feed(self, key, **v):
        self.m._spear(key, v)

    def summon(self):
        for n, (x, y) in LAYOUT.items():
            self.feed("spear.monster", actor=SH[n], x=float(x), y=float(y))
        self.feed("spear.monster", actor=SPEAR, x=0.0, y=0.0)  # 투창병은 이 칸이 위치가 아니다
        self.feed("spear.buff", actor=SPEAR, buff=SPEAR_MARK, caster=SPEAR)
        for n in LAYOUT:
            self.feed("spear.buff", actor=SH[n], buff=BUFF[n], caster=SH[n])

    def throw(self, attr=None, target=ME):
        if attr:
            self.feed("spear.buff", actor=SPEAR, buff=SPEAR_BUFF[attr], caster=SPEAR)
        self.feed("spear.buff", actor=target, buff=TARGET_MARK, caster=SPEAR)

    def test_only_in_scattered_waterway(self):
        self.assertTrue(self.m.spear.active)
        self.enter("다른 어비스")
        self.assertFalse(self.m.spear.active)
        self.enter("흩어진 물길", kind="Field")  # 같은 이름이라도 어비스 맵이 아니면
        self.assertFalse(self.m.spear.active)

    def test_target_me_goes_to_same_attr_shaman(self):
        self.summon()
        self.throw("불")
        st = self.m.spear
        self.assertTrue(st.due())
        job = st.take()
        self.assertEqual((job["attr"], job["x"], job["y"]), ("불", 10, 142))
        self.assertFalse(st.due())  # 한 번 맡으면 끝

    def test_other_character_target_ignored(self):
        """함께하기 — 다른 캐릭터에 걸리면 움직이지 않는다."""
        self.summon()
        self.throw("독", target=OTHER)
        self.assertFalse(self.m.spear.due())

    def test_repeat_same_attr_until_broken(self):
        """못 깨면 속성 버프 없이 대상 표시만 다시 온다 → 남은 속성으로."""
        self.summon()
        self.throw("어둠")
        self.m.spear.take()
        self.throw()
        self.assertEqual(self.m.spear.take()["attr"], "어둠")
        t = time.monotonic() - 1
        self.feed("spear.break", actor=SH["어둠"])
        self.assertTrue(self.m.spear.broken_since(SH["어둠"], t))
        self.assertIsNone(self.m.spear.pending)

    def test_unknown_layout_does_not_move(self):
        self.throw("빛")  # 소환을 못 봄 (판 도중에 켬)
        self.assertTrue(self.m.spear.due())
        self.assertIsNone(self.m.spear.take())

    def test_finished_when_shamans_die(self):
        """투창병이 쓰러지면 주술사도 모두 쓰러진다 → 이 맵의 패턴 끝 (사용자: 주술사가 죽었다 == 투창병이 죽었다)."""
        self.summon()
        for n in LAYOUT:
            self.assertFalse(self.m.spear.finished)
            self.m.apply("actor.dead", {"actor": SH[n], "dead": True})
        self.assertTrue(self.m.spear.finished)
        self.throw("불")
        self.assertFalse(self.m.spear.due())

    def test_party_satiety_keeps_me(self):
        """함께하기 — 다른 캐릭터 포만감 패킷이 내 번호를 덮어써 내게 걸린 대상 표시를 놓쳤다 (11-03 16:05)."""
        self.summon()
        self.m.apply("char.satiety", {"actor": OTHER, "satiety": 80})
        self.assertEqual(self.m.state.me, ME)
        self.throw("어둠")
        self.assertTrue(self.m.spear.due())

    def test_new_map_resets(self):
        self.summon()
        self.enter("흩어진 물길 (어비스 시즌2 3구역 매우 어려움2 솔로)")
        self.assertEqual(self.m.spear.attr, {})

    def test_positions_and_spear_home(self):
        self.summon()
        self.feed("spear.move_update", actor=ME, x=1.5, y=160.0)
        self.assertEqual(self.m.spear.where(ME, 1.0), (1.5, 160.0))
        self.assertEqual(self.m.spear.spear_home(), (0.0, 163.0))  # 투창병 자리를 못 봤으면 제자리
        self.feed("spear.move_update", actor=SPEAR, x=3.1, y=0.0)  # 위치가 아닌 값 — 믿지 않는다
        self.assertEqual(self.m.spear.spear_home(), (0.0, 163.0))


class TicTacToeTest(unittest.TestCase):
    """보스 틱택토 — 11-03 abyss_runs/boss2 순서 재생과 고르기 (사용자: 첫 X 상하좌우 → 귀퉁이 · 반대 귀퉁이 · 가운데)."""
    BOSS, C = 900, 400

    def setUp(self):
        SpearStateTest.setUp(self)

    enter, feed = SpearStateTest.enter, SpearStateTest.feed

    def walk(self, actor, x, y):
        self.feed("spear.path", actor=actor, points=2, x=x, y=y)

    def turn(self, drawer, x_at):
        self.walk(self.BOSS, *x_at)  # 보스가 칸 가운데로 걸어가 X
        self.feed("spear.timeline", actor=drawer, name=FORECAST)

    def draw(self, drawer, x, y):
        self.m.spear.ttt.turn_at -= 5  # 차례 시작 뒤 몇 초 지나 보스가 담당 자리로 출발
        self.walk(self.BOSS, x, y)

    def test_boss2_replay(self):
        ttt = self.m.spear.ttt
        self.walk(ME, -3.4, 363.3)  # 플레이어 경로 이동은 칸 가운데가 아니라 X 로 안 본다
        self.turn(ME, (0.0, 375.5))
        self.assertTrue(ttt.due())
        job = ttt.take()
        self.assertIn(job["cell"], [(0, 0), (2, 0)])  # X 가 아래 가운데 → 먼 쪽(위) 귀퉁이
        self.draw(ME, -9.6, 375.4)  # 실제로는 사람이 아래 왼쪽에 둠
        self.turn(ME, (9.0, 366.5))
        self.assertEqual(ttt.take()["cell"], (2, 0))  # 반대 귀퉁이 → 가운데가 남아 반드시 이김
        self.draw(ME, 9.4, 358.0)
        self.turn(self.C, (-9.0, 357.5))
        self.assertFalse(ttt.due())  # 다른 캐릭터가 담당
        self.draw(self.C, 0.3, 366.5)
        self.assertTrue(ttt.done)
        self.assertEqual(ttt.text(), "X.O/.OX/OX.")

    def test_tie_goes_to_nearest(self):
        """점수가 같은 칸이면 내 자리에서 가까운 칸 (사용자 11-04)."""
        from mabi.tictactoe import choose
        b = {(1, 2): "X"}  # 아래 가운데 X → 위 두 귀퉁이가 같은 점수
        self.assertEqual(choose(b, (8.0, 360.0)), (2, 0))
        self.assertEqual(choose(b, (-8.0, 360.0)), (0, 0))
        self.assertEqual(choose({(0, 0): "O", (2, 2): "O"}, (9.0, 357.5)), (1, 1))  # 이기는 칸은 거리와 상관없이
        # 위 가운데 X 에 내가 그 옆 → 열린 줄이 하나 적어도 가까운 X 옆 귀퉁이 (11-04 15:44 은 반대편으로 뛰었다)
        self.assertEqual(choose({(1, 0): "X"}, (5.0, 358.0)), (2, 0))
        self.assertEqual(choose({(1, 0): "X"}, (-5.0, 358.0)), (0, 0))
        # 다음 수에 반드시 이기는 칸이 둘이면 가까운 쪽 (사용자 11-04 질문)
        b = {(0, 0): "X", (1, 0): "X", (0, 1): "O", (0, 2): "O", (1, 2): "X"}
        self.assertEqual(choose(b, (9.0, 357.5)), (2, 0))
        self.assertEqual(choose(b, (9.0, 375.5)), (2, 1))
        # O 둘(10점)이 걸리면 멀어도 그 칸
        self.assertEqual(choose({(1, 0): "X", (0, 0): "O"}, (9.0, 357.5)), (2, 2))

    def test_boss3_replay(self):
        """11-03 01:32 — 차례 간격 5~6초, 첫 X 왼쪽 가운데."""
        ttt = self.m.spear.ttt
        self.turn(self.C, (-9.0, 366.5))
        self.assertEqual(ttt.board, {(0, 1): "X"})
        self.draw(self.C, -9.5, 375.1)
        self.turn(ME, (9.0, 366.5))
        self.assertEqual(ttt.take()["cell"], (2, 0))
        self.draw(ME, 8.3, 357.5)
        self.turn(ME, (9.0, 375.5))
        self.assertEqual(ttt.take()["cell"], (1, 1))
        self.draw(ME, 0.0, 366.8)
        self.assertTrue(ttt.done)

    def test_o_only_in_window(self):
        """O 는 차례 시작 3.5~8초 사이의 보스 경로만 (11-03 party2: 늘 4.9~5.1초). 2초 때 움직임을 O 로 읽어 판이 틀어졌다."""
        ttt = self.m.spear.ttt
        self.turn(self.C, (0.0, 375.5))
        ttt.turn_at -= 2
        self.walk(self.BOSS, 9.0, 357.5)  # 너무 이르다
        self.assertNotIn((2, 0), ttt.board)
        self.draw(self.C, -9.2, 357.8)
        self.assertEqual(ttt.board.get((0, 0)), "O")

    def test_signals_after_done_ignored(self):
        """한 줄을 만든 뒤에도 보스가 같은 연출·대상 표시를 한 번 더 쓴다 — 차례·투창으로 보지 않는다 (11-03 17:19:38)."""
        ttt = self.m.spear.ttt
        ttt.done = True
        self.feed("spear.timeline", actor=ME, name=FORECAST)
        self.assertFalse(ttt.due())
        SpearStateTest.summon(self)
        for n in SH:
            self.m.apply("actor.dead", {"actor": SH[n], "dead": True})
        self.feed("spear.buff", actor=ME, buff=TARGET_MARK, caster=SPEAR)
        self.assertEqual(self.m.spear.target_at, 0.0)

    def test_choose_plan(self):
        for x1 in [(1, 0), (0, 1), (2, 1), (1, 2)]:  # 첫 X 상하좌우 어디든
            b = {x1: "X"}
            o1 = choose(b)
            self.assertIn(o1, [(0, 0), (2, 0), (0, 2), (2, 2)])  # X 옆 귀퉁이여도 (가까운 쪽, 사용자 11-04)
            b[o1] = "O"
            b[(1, 0) if (1, 0) not in b else (1, 2)] = "X"
            o2 = choose(b)
            self.assertEqual(o2, (2 - o1[0], 2 - o1[1]))
            b[o2] = "O"
            self.assertEqual(choose(b), (1, 1))


    def test_choose_messy_party(self):
        """함께하기 — 다른 사람이 가운데·상하좌우에 먼저 둬도 그 판에서 가장 나은 칸 (사용자 11-03)."""
        def pick(t):
            return choose({(c, r): ch for r, row in enumerate(t.split("/")) for c, ch in enumerate(row) if ch != "."})
        self.assertIn(pick(".X./.O./..."), [(0, 2), (2, 2)])  # 가운데 O 를 낀 대각선
        self.assertEqual(pick(".X./O../..."), (2, 1))          # 가운데만 남는 가로줄 → 다음에 반드시
        self.assertEqual(pick(".X./.O./X.O"), (0, 0))          # 바로 이김
        self.assertEqual(pick("X.O/.X./O.."), (2, 2))          # 두 줄 동시


class KeysTest(unittest.TestCase):
    def test_keys_toward(self):
        """11-02 실측 보정 (W = +Y, D = +X)."""
        sd = SpearDodge(None)
        sd.calib = ((0.0, 1.0), (1.0, 0.0))
        self.assertEqual(sd.keys_toward(0, -5), ["s"])
        self.assertEqual(sorted(sd.keys_toward(7, -10)), ["d", "s"])
        self.assertEqual(sd.keys_toward(-3, 0.2), ["a"])

    def test_default_calib_is_map_direction(self):
        """W·D 방향은 맵이 정해 업데이트로 함께 간다 — 예전에 PC 마다 재 둔 값(state/spear_calib.json)은 안 읽는다
        (11-24 테스터 제보: 잘못 잰 값이 업데이트 뒤에도 남아 투창·격류에서 엉뚱한 쪽으로)."""
        with tempfile.TemporaryDirectory() as d:
            (Path(d) / "spear_calib.json").write_text('{"w": [0, -1], "d": [-1, 0]}', encoding="utf-8")
            sd = SpearDodge(SimpleNamespace(paths=SimpleNamespace(state=Path(d))))
            self.assertEqual(sd.calib, ((0.0, 1.0), (1.0, 0.0)))
            self.assertEqual(sd.keys_toward(0, 5), ["w"])
            self.assertEqual(sd.keys_toward(5, 0), ["d"])

    def spear_run(self, job, ok=True):
        from unittest import mock
        bot = mock.MagicMock()
        sd = SpearDodge(bot)
        sd.calib = ((0.0, 1.0), (1.0, 0.0))
        sd.go = sd.hold = mock.MagicMock()
        sd._with_focus = lambda fn: fn()
        st = mock.MagicMock()
        st.broken_since.return_value = True
        st.wave_due.return_value = st.ttt.due.return_value = False
        st.take.return_value = job
        with (mock.patch.object(SpearDodge, "st", st), mock.patch.object(SpearDodge, "ok", return_value=ok),
              mock.patch.object(SpearDodge, "scene_due", return_value=False),
              mock.patch.object(SpearDodge, "aim_due", return_value=False),
              mock.patch("mabi.tasks.spear.time.sleep")):
            sd.run()
        self.assertEqual(bot.key.call_count, 0)
        return bot.click_xy.call_count

    def test_quest_after_return(self):
        """투창병 쪽으로 돌아온 뒤 퀘스트 추적 칸을 한 번 눌러 목표 진행으로 (사용자 11-19 — Space 는 아무 일도 안 했다)."""
        self.assertEqual(self.spear_run({"x": 10, "y": 142, "at": time.monotonic(), "shaman": 1, "attr": "불"}), 1)

    def test_quest_even_when_not_moved(self):
        """투창 대상인데 주술사를 몰라 그만둬도 마지막엔 추적 칸 (사용자 11-19). 쓰러졌거나 맵을 떠났으면 안 누른다."""
        self.assertEqual(self.spear_run(None), 1)
        self.assertEqual(self.spear_run(None, ok=False), 0)

    def test_quest_when_spear_ends_or_fang_dies(self):
        """투창 패턴이 끝나거나(주술사 모두 쓰러짐) 송곳니가 쓰러지면 추적 칸을 한 번씩 (사용자 11-19). 카메라 맞춤보다 먼저."""
        from unittest import mock
        m = PacketMonitor(None)
        m.state.me = ME
        m.apply("channel.entering", {"channel": 1, "channel_type": "InstanceAbyssDungeon",
                                     "channel_name": "흩어진 물길 (어비스 시즌2 3구역 매우 어려움2 솔로)"})
        bot = mock.MagicMock(packets=m)
        sd = SpearDodge(bot)
        m._spear("spear.monster", {"actor": 77, "x": 0.0, "y": 0.0, "kind": FANG_KIND})
        m.spear.shaman = {5: (10.0, 142.0)}
        self.assertFalse(sd.quest_due())
        m.apply("actor.dead", {"actor": 5, "dead": True})
        self.assertTrue(m.spear.finished)
        self.assertTrue(sd.quest_due() and sd.wanted())
        sd.run()
        self.assertEqual(bot.click_xy.call_count, 1)
        self.assertFalse(sd.quest_due())
        m.apply("actor.dead", {"actor": 77, "dead": True})
        self.assertTrue(sd.quest_due())
        with mock.patch("mabi.tasks.spear.time.sleep"):
            sd.run()
        self.assertEqual((bot.click_xy.call_count, bot.key.call_count), (2, 0))  # 카메라는 돌리지 않는다
        self.assertFalse(sd.quest_due())

    def aim_bot(self, name="흩어진 물길 (어비스 시즌2 3구역 매우 어려움2)", w=(1.0, 0.0), mode="manual"):
        """방향 재기 시험 판 — W 를 누르면 맵 방향 w 로 2.7칸 가는 가짜 캐릭터. 돌려줌: (m, bot, sd, pos)."""
        from unittest import mock
        from mabi.tasks import spear as sp
        m = PacketMonitor(None)
        m.state.me = ME
        m.apply("channel.entering", {"channel": 1, "channel_type": "InstanceAbyssDungeon", "channel_name": name})
        bot = mock.MagicMock(packets=m)
        bot.cfg = {"game": {"camera_key": "end"}}
        sd = SpearDodge(bot)
        sd._with_focus = lambda fn: fn()
        pos = [(0.0, 100.0)]
        step = {"w": w}
        held = [()]
        bot.input.hold.side_effect = lambda ks: held.__setitem__(0, tuple(ks))
        sd.my_pos = lambda fresh=False: (0.0, 100.0)  # CLI 자리는 늦게 바뀐다 — 12-09 21:10 이것만 봐서 세 번 다 못 쟀다

        def sleep(sec):
            """W 를 누르고 있으면 5.5칸/초로 가고, 그때마다 패킷 내 자리가 온다."""
            if "w" in held[0] and step["w"]:
                pos[0] = (pos[0][0] + step["w"][0] * 5.5 * sec, pos[0][1] + step["w"][1] * 5.5 * sec)
                m._spear("spear.move_update", {"actor": ME, "x": pos[0][0], "y": pos[0][1]})
        self.sleep = sleep
        self.mode = mock.patch.object(sp, "camera_mode", return_value=mode)
        return m, bot, sd, step

    def run_aim(self, sd):
        from unittest import mock
        with self.mode, mock.patch("mabi.tasks.spear.time.sleep", self.sleep):
            sd.run()

    def test_aim_sets_keys_from_w(self):
        """카메라를 돌려 맞추지 않고 W 를 잠깐 눌러 실제 간 쪽을 W, 그 오른쪽 90° 를 D 로 (사용자 12-09 — 보스방 맞춤이
        캐릭터가 보던 쪽으로 굳어 틱택토 이동이 135~171° 틀어졌다). 재고 나면 추적 칸을 눌러 목표 진행으로."""
        from mabi.tasks import spear as sp
        m, bot, sd, step = self.aim_bot(w=(1.0, 0.0))  # W 가 +X 로 감 (기본값보다 -90°)
        m.state.entered_at -= sp.CAMERA_LATE + 1
        self.assertTrue(sd.aim_due() and sd.wanted())
        self.run_aim(sd)
        self.assertEqual(bot.key.call_count, 0)        # 이미 수동 — 카메라 키 안 누름
        self.assertEqual(bot.click_xy.call_count, 1)   # 나침반 자동 이동이 끊겼으니 추적 칸
        self.assertFalse(sd.aim_due())                 # 한 맵에 한 번
        self.assertEqual(sd.keys_toward(5, 0), ["w"])
        self.assertEqual(sd.keys_toward(0, -5), ["d"])  # D = W 에서 시계 방향 90°
        self.assertEqual(sd.keys_toward(0, 5), ["a"])
        self.assertEqual(SpearDodge(bot).keys_toward(5, 0), ["w"])  # 판 진행을 다시 불러도 이 맵에서 잰 값

    def test_aim_auto_camera_to_manual_only(self):
        """자동 카메라면 카메라 키를 한 번 눌러 수동으로만 (사용자 12-09) — 혼자하기·함께하기 똑같이."""
        from mabi.tasks import spear as sp
        for name in ("흩어진 물길 (어비스 시즌2 3구역 매우 어려움2)", "흩어진 물길 (어비스 시즌2 3구역 매우 어려움2 솔로)"):
            m, bot, sd, _ = self.aim_bot(name=name, mode="auto")
            m.state.entered_at -= sp.CAMERA_LATE + 1
            self.run_aim(sd)
            self.assertEqual([c.args for c in bot.key.call_args_list], [("end",)], name)
            self.assertFalse(sd.aim_due(), name)

    def test_aim_after_moving_or_late(self):
        """들어와 내 캐릭터가 움직이기 시작한 뒤 잰다 — 맵 진입 패킷은 로딩 화면이 걷히기 전에 온다 (11-19).
        움직임을 못 봐도 CAMERA_LATE 뒤엔 잰다. 새 맵이면 다시."""
        from mabi.tasks import spear as sp
        m, bot, sd, _ = self.aim_bot()
        m.state.entered_at -= 3
        self.assertFalse(sd.aim_due())
        m._spear("spear.move_location", {"actor": ME, "x": 0.0, "y": 100.0})
        self.assertFalse(sd.aim_due())
        m._spear("spear.move_update", {"actor": ME, "x": 0.5, "y": 100.2})   # 제자리 흔들림
        self.assertFalse(sd.aim_due())
        m._spear("spear.move_update", {"actor": ME, "x": 0.0, "y": 103.0})   # 걷기 시작
        self.assertTrue(sd.aim_due())
        self.run_aim(sd)
        self.assertFalse(sd.aim_due())
        m.apply("channel.leaving", {})
        m.apply("channel.entering", {"channel": 1, "channel_type": "InstanceAbyssDungeon",
                                     "channel_name": "흩어진 물길 (어비스 시즌2 3구역 매우 어려움2)"})
        m.state.entered_at -= 3
        self.assertFalse(sd.aim_due())      # 새 맵 — 움직임을 다시 본다
        self.assertIsNone(m.spear.calib)    # 잰 값도 맵마다 새로
        m.state.entered_at -= sp.CAMERA_LATE
        self.assertTrue(sd.aim_due())

    def test_aim_again_after_revive_and_boss_scene(self):
        """쓰러졌다 일어나면 (시점이 뒤틀릴 수 있다 — 사용자) AIM_REVIVE 뒤 다시, 보스 등장 연출이 끝나면 한 번 더."""
        from mabi.tasks import spear as sp
        m, bot, sd, step = self.aim_bot(w=(0.0, 1.0))
        m.state.entered_at -= sp.CAMERA_LATE + 1
        self.run_aim(sd)
        self.assertFalse(sd.aim_due())
        m.spear.aim_at -= 60                    # 재고 한참 싸우다
        m.state.dead = True
        self.assertFalse(sd.aim_due())          # 쓰러져 있는 동안은 안 잰다
        m.state.dead = False
        m.spear.aim_dead -= sp.AIM_REVIVE + 1   # 일어나고 조금 뒤
        self.assertTrue(sd.aim_due())
        step["w"] = (-1.0, 0.0)                 # 일어나 보니 시점이 돌아 있음
        self.run_aim(sd)
        self.assertEqual(sd.keys_toward(-5, 0), ["w"])
        self.assertFalse(sd.aim_due())
        m.apply("abyss.campfire", {})
        m.apply("cutscene.play", {})
        self.assertFalse(sd.aim_due())          # 연출 중엔 안 잰다
        m.apply("cutscene.end", {})
        self.assertTrue(sd.aim_due())           # 보스 등장 연출 뒤 한 번
        self.run_aim(sd)
        self.assertFalse(sd.aim_due())
        self.assertEqual(bot.key.call_count, 0)

    def test_aim_boss_retry_when_blocked(self):
        """보스방에서 재다 막혔으면 (이미 맵 진입 때 잰 값이 있어도) 다시 잰다."""
        from mabi.tasks import spear as sp
        m, bot, sd, step = self.aim_bot(w=(0.0, 1.0))
        m.state.entered_at -= sp.CAMERA_LATE + 1
        self.run_aim(sd)
        m.apply("abyss.campfire", {})
        m.apply("cutscene.play", {})
        m.apply("cutscene.end", {})
        step["w"] = None                         # 보스방에서 막힘
        self.run_aim(sd)
        self.assertFalse(sd.aim_due())           # 바로는 아니고
        m.spear.aim_fail_at -= sp.AIM_RETRY + 1
        self.assertTrue(sd.aim_due())            # 조금 뒤 다시
        step["w"] = (1.0, 0.0)
        self.run_aim(sd)
        self.assertFalse(sd.aim_due())
        self.assertEqual(sd.keys_toward(5, 0), ["w"])

    def test_aim_retry_when_blocked(self):
        """W 로 거의 못 갔으면 (막힘·밀림) 그 값은 버리고 AIM_RETRY 뒤 다시, AIM_TRIES 번 연달아 못 재면 그만 (앞 값 그대로).
        못 재도 추적 칸은 누른다 (W 를 눌렀으니 나침반이 끊겼다)."""
        from mabi.tasks import spear as sp
        m, bot, sd, step = self.aim_bot(w=None)
        m.state.entered_at -= sp.CAMERA_LATE + 1
        for i in range(sp.AIM_TRIES):
            self.assertTrue(sd.aim_due(), i)
            self.run_aim(sd)
            if i < sp.AIM_TRIES - 1:
                self.assertFalse(sd.aim_due())   # 바로는 안 다시
                m.spear.aim_fail_at -= sp.AIM_RETRY + 1
        self.assertFalse(sd.aim_due())           # 그만둠
        self.assertIsNone(m.spear.calib)
        self.assertEqual(sd.calib, sp.CALIB)     # 기본값으로 움직인다
        self.assertEqual(bot.click_xy.call_count, sp.AIM_TRIES)

    def test_camera_mode_icon(self):
        """오른쪽 위 카메라 아이콘 — 손가락 얹은 카메라는 수동, 카메라만은 자동, 없으면 모름 (사용자 11-19)."""
        from pathlib import Path
        from unittest import mock
        import cv2
        import numpy as np
        from mabi.tasks.spear import camera_mode
        from mabi.vision import Vision
        root = Path(__file__).resolve().parent.parent / "templates"
        bot = mock.MagicMock(ui={})
        bot.vision = Vision(root)
        for mode in ("manual", "auto"):
            frame = np.full((1080, 1920, 3), 40, np.uint8)
            frame[28:58, 1578:1622] = cv2.imread(str(root / f"camera_{mode}.png"))
            self.assertEqual(camera_mode(bot, frame), mode)
        self.assertIsNone(camera_mode(bot, np.full((1080, 1920, 3), 40, np.uint8)))

    def scene_bot(self):
        from unittest import mock
        m = PacketMonitor(None)
        m.state.me = ME
        m.apply("channel.entering", {"channel": 1, "channel_type": "InstanceAbyssDungeon",
                                     "channel_name": "흩어진 물길 (어비스 시즌2 3구역 매우 어려움2)"})
        m.apply("abyss.campfire", {})
        m.apply("cutscene.play", {})
        bot = mock.MagicMock(packets=m)
        return m, bot

    def test_scene_clicked_again_when_it_goes_on(self):
        """눌러도 연출이 이어지고 버튼이 남아 있으면 다시 누른다 (사용자 11-19 — 넘어갈 때도 있고 아닐 때도)."""
        from unittest import mock
        m, bot = self.scene_bot()
        bot.skip_button.return_value = ("scene", "hit")
        bot.wait_packet.side_effect = [False, True]  # 첫 번째는 안 먹음
        sd = SpearDodge(bot)
        with mock.patch("mabi.tasks.spear.time.sleep"):
            sd.skip_scene()
        self.assertEqual(bot.click.call_count, 2)
        self.assertIn("2번 누름", bot.log.info.call_args.args[0])
        self.assertIn(" → ", bot.log.info.call_args.args[0])  # 누른 것마다 어떻게·몇 초

    def test_scene_spot_when_hud_gone(self):
        """버튼 그림이 안 맞아도 HUD 가 사라진 지 SCENE_SPOT_AFTER 초가 지났으면 버튼 자리를 누른다.
        HUD 가 보이는 동안(미니맵)이나 막 사라진 때(연출이 어둡게 시작해 버튼이 아직 없음 — 11-19 15:23)는 안 누른다."""
        from unittest import mock
        from mabi.tasks import spear
        m, bot = self.scene_bot()
        bot.skip_button.return_value = None
        bot.wait_packet.return_value = True
        t = [0.0]
        hud = iter([True, True] + [False] * 40)
        seen = {}

        def clock():
            t[0] += 0.25
            return t[0]

        def at_main(frame):
            v = next(hud)
            if not v:
                seen.setdefault("gone", t[0])
            return v

        bot.at_main.side_effect = at_main
        bot.click.side_effect = lambda xy: seen.setdefault("click", t[0])
        with mock.patch("mabi.tasks.spear.time.sleep"), mock.patch("mabi.tasks.spear.time.monotonic", side_effect=clock):
            SpearDodge(bot).skip_scene()
        bot.click.assert_called_once_with(spear.SCENE_SKIP_XY)
        self.assertGreaterEqual(seen["click"] - seen["gone"], spear.SCENE_SPOT_AFTER)

    def test_scene_without_button_tries_next_scene(self):
        """넘기기 버튼이 없는 연출이 먼저 오면 그 연출만 넘어가고 다음 연출에서 또 찾는다."""
        from unittest import mock
        m, bot = self.scene_bot()
        bot.skip_button.return_value = None
        sd = SpearDodge(bot)
        clock = iter(range(0, 1000, 3))
        with mock.patch("mabi.tasks.spear.time.sleep"), \
                mock.patch("mabi.tasks.spear.time.monotonic", side_effect=lambda: next(clock)):
            sd.skip_scene()
        bot.click.assert_not_called()
        self.assertFalse(sd.scene_due())  # 같은 연출은 다시 안 본다
        m.apply("cutscene.end", {})
        m.apply("cutscene.play", {})
        m.state.changed_at["cutscene"] += 1  # 다음 연출 (시계가 거칠어 같은 값이 나올 수 있다)
        self.assertTrue(sd.scene_due())   # 다음 연출은 본다

    def test_scene_after_campfire_once(self):
        """보스 등장 연출은 모닥불만으로는 안 넘긴다 (아직 싸우는 중). 연출이 오면 넘기고, 넘긴 뒤 다음 연출은 그대로 둔다."""
        m = PacketMonitor(None)
        m.state.me = ME
        m.apply("channel.entering", {"channel": 1, "channel_type": "InstanceAbyssDungeon",
                                     "channel_name": "흩어진 물길 (어비스 시즌2 3구역 매우 어려움2 솔로)"})
        bot = mock.MagicMock(packets=m)
        bot.skip_button.return_value = ("scene", "hit")
        sd = SpearDodge(bot)
        m.apply("abyss.campfire", {})
        self.assertFalse(sd.scene_due())
        m.apply("cutscene.play", {})
        self.assertTrue(sd.scene_due())
        sd.skip_scene()
        bot.click.assert_called_once_with("hit")
        self.assertFalse(sd.scene_due())   # 한 맵에 한 번
        m.apply("cutscene.end", {})
        m.apply("cutscene.play", {})
        self.assertFalse(sd.scene_due())   # 넘긴 뒤 다음 연출은 그대로 둔다

    def test_wanted_only_when_active(self):
        m = PacketMonitor(None)
        sd = SpearDodge(SimpleNamespace(packets=m))
        sd.calib = ((0, 1), (1, 0))
        self.assertFalse(sd.wanted())  # 다른 맵
        m.state.me = ME
        m.apply("channel.entering", {"channel": 1, "channel_type": "InstanceAbyssDungeon", "channel_name": "흩어진 물길"})
        m._spear("spear.buff", {"actor": ME, "buff": TARGET_MARK, "caster": SPEAR})
        self.assertTrue(sd.wanted())



class GoTrailTest(unittest.TestCase):
    """이동이 시간 안에 못 가면 간 길과 가까워진 만큼을 남긴다 (11-24 테스터 제보 '뺑뺑이')."""

    def go(self, turn, secs=3.0, blocked=False):
        """turn: 실제 키 방향이 맵 기본값에서 돈 각도(도). 5.5칸/초로 움직이는 가짜 캐릭터 — (0, -6) 에서 (0, 0) 으로."""
        clock, pos, held = [100.0], [(0.0, -6.0)], [()]
        bot = mock.MagicMock()
        bot.input.hold.side_effect = lambda ks: held.__setitem__(0, tuple(ks))
        cs, sn = math.cos(math.radians(turn)), math.sin(math.radians(turn))
        base = {"w": (0.0, 1.0), "s": (0.0, -1.0), "d": (1.0, 0.0), "a": (-1.0, 0.0)}

        def sleep(sec):
            clock[0] += sec
            vx, vy = sum(base[k][0] for k in held[0]), sum(base[k][1] for k in held[0])
            n = math.hypot(vx, vy)
            if n and not blocked:
                vx, vy = (vx * cs - vy * sn) / n, (vx * sn + vy * cs) / n
                pos[0] = (pos[0][0] + vx * 5.5 * sec, pos[0][1] + vy * 5.5 * sec)

        sd = SpearDodge(bot)
        sd.my_pos = lambda fresh=False: pos[0]
        with (mock.patch.object(SpearDodge, "ok", return_value=True),
              mock.patch.object(time, "sleep", sleep), mock.patch.object(time, "monotonic", lambda: clock[0])):
            ok = sd.go((0.0, 0.0), 1.0, clock[0] + secs, lambda: False)
        self.warned = [str(c.args[0]) for c in bot.log.warning.call_args_list if "어긋남" in str(c.args[0])]
        return ok, [str(c.args[0]) for c in bot.log.info.call_args_list if "못 감" in str(c.args[0])]

    def test_arrives_without_log(self):
        self.assertEqual(self.go(0), (True, []))

    def test_turned_keys_circle_and_log(self):
        ok, lines = self.go(90)
        self.assertFalse(ok)
        self.assertEqual(len(lines), 1)
        m = re.search(r"간 길 ([\d.]+)칸 · 가까워진 (-?[\d.]+)칸", lines[0])
        path, gain = float(m.group(1)), float(m.group(2))
        self.assertGreater(path, 10)     # 3초 동안 계속 움직였는데
        self.assertLess(gain, path / 3)  # 거의 안 가까워짐 — 목표 둘레를 돎

    def test_blocked_logs_short_path(self):
        ok, lines = self.go(0, blocked=True)
        self.assertFalse(ok)
        self.assertIn("간 길 0.0칸", lines[0])

    def test_camera_turn_measured(self):
        # 카메라가 틀어지면 키 방향과 간 방향이 같은 각도로 어긋난다 — 그 각도를 남긴다 (2026-11-26 물결)
        self.go(0)
        self.assertEqual(self.warned, [])
        self.go(90)
        self.assertEqual(len(self.warned), 1)
        m = re.search(r"약 ([+-]\d+)°", self.warned[0])
        self.assertAlmostEqual(int(m.group(1)), 90, delta=10)
        self.go(-60)
        self.assertAlmostEqual(int(re.search(r"약 ([+-]\d+)°", self.warned[0]).group(1)), -60, delta=10)
        self.go(0, blocked=True)   # 막혀 서 있으면 재지 않는다
        self.assertEqual(self.warned, [])


class RiftTest(unittest.TestCase):
    """비틀린 송곳니 격류 → 격류가 가는 쪽 면의 균열로 (2026-11-19 caps/fang1119 · 사용자 설명).
    북 (0, 237.5) 방향 π 에서 나온 격류는 남쪽으로 40칸을 20초에 — 남쪽 균열 (±10, 200) 을 밟아 북쪽으로 넘어간다."""
    NORTH = {"x": 0.0, "y": 237.5, "dir": math.pi}

    def setUp(self):
        self.t = [1000.0]
        p = mock.patch.object(time, "monotonic", lambda: self.t[0])
        p.start()
        self.addCleanup(p.stop)
        self.m = PacketMonitor(None)
        self.m.status = "running"
        self.m.state.me = ME
        self.m.apply("channel.entering", {"channel": 1, "channel_type": "InstanceAbyssDungeon",
                                          "channel_name": "흩어진 물길 (어비스 시즌2 3구역 매우 어려움2 솔로)"})
        self.m._spear("spear.monster", {"actor": 77, "x": 0.0, "y": 0.0, "kind": FANG_KIND})
        for i, (x, y) in enumerate(RIFTS):
            self.m._spear("spear.move_ensure", {"actor": 900 + i, "x": x, "y": y})

    @property
    def st(self):
        return self.m.spear

    def wave(self, w=None):
        self.m._spear("spear.object", {"actor": 555, "kind": WAVE_KIND, **(w or self.NORTH)})

    def test_state(self):
        self.m._spear("spear.object", {"actor": 554, "kind": 1234, **self.NORTH})  # 다른 기술 물체
        self.assertFalse(self.st.wave_due())
        self.assertEqual(self.st.feed("spear.object", {"actor": 555, "kind": WAVE_KIND, **self.NORTH}, ME),
                         "격류 나옴 (0, 238)")
        self.assertTrue(self.st.wave_due())
        self.assertEqual(len(self.st.rifts()), 8)
        self.st.take_wave()
        self.assertFalse(self.st.wave_due())  # 한 번만 맡는다
        self.t[0] += 1
        self.wave()
        self.assertTrue(self.st.wave_due())
        self.m.apply("actor.dead", {"actor": 77, "dead": True})
        self.assertFalse(self.st.wave_due())  # 송곳니가 쓰러지면 안 맡는다

    def test_warp_signals(self):
        """균열을 지나면 재사용 대기 버프와 자리 튐이 둘 다 온다 — 한 번만 알린다."""
        self.wave()
        self.m._spear("spear.move_update", {"actor": ME, "x": -10.0, "y": 200.5})
        self.t[0] += 0.3
        self.assertEqual(self.st.feed("spear.buff", {"actor": ME, "buff": RIFT_PASS, "caster": 904}, ME),
                         "균열로 넘어감 (버프)")
        self.assertIsNone(self.st.feed("spear.move_update", {"actor": ME, "x": -10.0, "y": 235.0}, ME))
        self.assertIsNone(self.st.feed("spear.buff", {"actor": OTHER, "buff": RIFT_PASS, "caster": 904}, ME))
        self.t[0] += 5
        self.assertEqual(self.st.feed("spear.move_warp", {"actor": ME, "x": -10.0, "y": 201.0}, ME),
                         "균열로 넘어감 ((-10, 235) → (-10, 201))")  # 버프를 못 받아도 순간이동으로
        self.t[0] += 5
        self.st.feed("spear.move_update", {"actor": ME, "x": 0.0, "y": 326.0}, ME)
        self.assertIsNone(self.st.feed("spear.move_update", {"actor": ME, "x": -1.0, "y": 356.0}, ME))  # 보스방으로 옮겨짐

    def test_exit_edge(self):
        """격류가 가는 쪽 면의 균열만 — 경로 패킷이 없으면 나온 자리·방향으로 어림한다."""
        cases = [(self.NORTH, {(-10.0, 200.0), (10.0, 200.0)}),
                 ({"x": -19.9, "y": 217.5, "dir": math.pi / 2}, {(18.0, 208.0), (18.0, 228.0)}),
                 ({"x": 0.0, "y": 197.5, "dir": 0.0}, {(-10.0, 235.0), (10.0, 235.0)}),
                 ({"x": 19.9, "y": 217.5, "dir": 3 * math.pi / 2}, {(-18.0, 208.0), (-18.0, 228.0)})]
        for w, want in cases:
            start, u, length, front = wave_line({**w, "at": 0.0, "path": None}, 12.0)
            self.assertEqual(set(exits(start, u, length)), want)
            self.assertAlmostEqual(front, 20.0)  # 2초 뒤 출발 · 10초에 반
        path = {**self.NORTH, "at": 0.0, "path": (0.0, 237.5, 0.0, 197.5, 20.0, 3.0)}
        self.assertAlmostEqual(wave_line(path, 13.0)[3], 20.0)  # 경로를 받은 때부터

    def dodge(self, me, on_sleep=None, stuck=False):
        """격류가 나온 때 run 을 부른다. 2초 뒤 경로 패킷. 가짜 이동: 5.5칸/초로 가고, 균열 1칸 안에 서면 넘어간다.
        stuck: 균열 말고는 못 움직임 (밀리거나 묶임). 돌려줌: ([(목표, 출발 초)], 넘어간 초 또는 None, bot).
        넘어가면 맞은편 균열 자리로 (동↔서 Y, 남↔북 X 그대로)."""
        pos, moves = [me], []
        bot = mock.MagicMock(packets=self.m)
        sd = SpearDodge(bot)
        sd.calib = ((0.0, 1.0), (1.0, 0.0))
        sd.my_pos = sd.pos_loose = lambda *a, **k: pos[0]
        sd._with_focus = lambda fn: fn()
        start = self.t[0]

        def sleep(sec):
            self.t[0] += sec
            w = self.st.wave
            if w and w["path"] is None and self.t[0] - start >= 2.0:
                self.m._spear("spear.object_path", {"actor": 555, "x1": 0.0, "y1": 237.5, "x2": 0.0, "y2": 197.5,
                                                    "secs": 20.0})
            if on_sleep:
                on_sleep(self.t[0] - start)

        def go(target, tol, until, done, pattern=True):
            moves.append((target, round(self.t[0] - start, 1)))
            rift = any(math.dist(target, r) < 1.0 for r in RIFTS)
            if stuck and not rift:
                return False
            sleep(math.dist(pos[0], target) / 5.5)
            pos[0] = target
            if rift:
                x, y = next(r for r in RIFTS if math.dist(target, r) < 1.0)
                pos[0] = (-x, y) if abs(x) == 18.0 else (x, 435.0 - y)
                self.m._spear("spear.buff", {"actor": ME, "buff": RIFT_PASS, "caster": 904})
            return True

        def hold(target, until, done, pattern=True):
            while not done() and self.t[0] < until:
                sleep(0.1)

        sd.go, sd.hold = go, hold
        with (mock.patch.object(SpearDodge, "ok", return_value=True), mock.patch.object(time, "sleep", sleep),
              mock.patch.object(SpearDodge, "aim_due", return_value=False),
              mock.patch.object(SpearDodge, "scene_due", return_value=False)):
            self.wave()
            self.assertTrue(sd.wanted())
            sd.run()
        warped = round(self.st.warped_at - start, 1) if self.st.warped_at else None
        return moves, warped, bot

    def logged(self, bot, text):
        return any(text in str(c.args[0]) for c in bot.log.info.call_args_list + bot.log.warning.call_args_list)

    def test_center_waits_for_half(self):
        """가운데에 있으면 격류가 6칸 안으로 올 때 출발해 남쪽 균열 앞에서 기다렸다가 가운데를 넘은 뒤 밟는다."""
        moves, warped, bot = self.dodge((0.0, 217.5))
        self.assertEqual(moves[0][0], (-10.0, 205.0))       # 균열 5칸 앞
        self.assertAlmostEqual(moves[0][1], 9.0, delta=0.2)  # 앞머리 14칸 = 나와 6칸
        self.assertEqual(moves[1][0], (-10.0, 200.0))
        self.assertGreaterEqual(moves[1][1], 12.0)           # 경로 받고 10초 = 가운데
        self.assertLess(warped, 14.0)
        self.assertTrue(self.logged(bot, "격류: 균열로 넘어감"))
        self.assertEqual(moves[2][0], (-10.0, 230.0))  # 넘어온 북쪽 균열 (-10, 235) 에서 안쪽으로 5칸 (송곳니 자리 모름) (11-19 16:14:05)
        self.assertEqual(len(moves), 3)
        self.assertEqual((bot.click_xy.call_count, bot.key.call_count), (1, 0))  # 비켜 선 뒤 추적 칸으로 바로 전투로 (사용자 11-19)

    def test_step_off_toward_fang(self):
        """넘어오면 송곳니 쪽으로 5칸 비켜 선다 (사용자 11-19) — 송곳니가 가장자리 쪽이면 안쪽으로."""
        self.m._spear("spear.move_update", {"actor": 77, "x": 5.0, "y": 225.0})
        moves, _, _ = self.dodge((0.0, 217.5))
        x, y = moves[-1][0]
        n = math.dist((5.0, 225.0), (-10.0, 235.0))
        self.assertAlmostEqual(x, -10.0 + 15.0 / n * 5, places=3)
        self.assertAlmostEqual(y, 235.0 - 10.0 / n * 5, places=3)

    def test_step_off_inward_when_fang_at_edge(self):
        self.m._spear("spear.move_update", {"actor": 77, "x": -16.0, "y": 236.0})  # 넘어온 균열 옆 가장자리
        moves, _, _ = self.dodge((0.0, 217.5))
        self.assertEqual(moves[-1][0], (-10.0, 230.0))

    def test_near_start_edge_leaves_early(self):
        """격류가 나온 면 가까이 있으면 바로 출발하지만, 밟는 건 가운데를 넘은 뒤 (일찍 타면 건너편이 아직 격류)."""
        moves, warped, _ = self.dodge((8.0, 233.0))
        self.assertEqual(moves[0], ((10.0, 205.0), 0.0))
        self.assertGreaterEqual(moves[1][1], 12.0)
        self.assertIsNotNone(warped)

    def test_inside_wave_still_waits(self):
        """격류에 붙어 있어도 가운데 전이면 바로 타지 않고 앞질러 균열 앞에서 기다린다."""
        moves, warped, _ = self.dodge((0.0, 236.5))
        self.assertEqual(moves[0], ((-10.0, 205.0), 0.0))
        self.assertGreaterEqual(moves[1][1], 12.0)

    def test_caught_steps_early(self):
        """균열 앞까지 못 가고 격류가 2.5칸 안으로 붙으면 가운데 전이라도 밟는다 (밀리며 맞느니)."""
        moves, warped, _ = self.dodge((-10.0, 216.0), stuck=True)
        self.assertEqual([m[0] for m in moves], [(-10.0, 205.0), (-10.0, 200.0), (-10.0, 230.0)])
        self.assertLess(moves[1][1], 12.0)
        self.assertIsNotNone(warped)

    def test_quest_when_stopped(self):
        """균열로 못 넘어가고 그만둬도 (송곳니가 먼저 쓰러짐) 마지막엔 추적 칸 (사용자 11-19)."""
        def kill(dt):
            if dt >= 5:
                self.m.apply("actor.dead", {"actor": 77, "dead": True})
        _, _, bot = self.dodge((0.0, 217.5), kill)
        self.assertEqual((bot.click_xy.call_count, bot.key.call_count), (1, 0))
        self.assertFalse(SpearDodge(bot).quest_due())  # 송곳니가 쓰러져 누른 것으로 친다 — 또 누르지 않는다

    def test_fang_down_stops(self):
        """기다리는 동안 송곳니가 쓰러지면 그만둔다 (사용자 11-19)."""
        def kill(dt):
            if dt >= 5:
                self.m.apply("actor.dead", {"actor": 77, "dead": True})
        moves, warped, bot = self.dodge((0.0, 217.5), kill)
        self.assertEqual(moves, [])
        self.assertIsNone(warped)
        self.assertTrue(self.logged(bot, "송곳니가 쓰러짐"))

    def test_no_rifts_seen(self):
        self.t[0] += 10  # 균열 자리가 오래돼 안 보임
        moves, _, bot = self.dodge((0.0, 217.5))
        self.assertEqual(moves, [])
        self.assertTrue(self.logged(bot, "균열이 안 보임"))


if __name__ == "__main__":
    unittest.main()
