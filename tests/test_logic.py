"""게임 없이 돌리는 판정 로직 테스트.  .venv\\Scripts\\python.exe -m unittest discover tests"""
import contextlib
import itertools
import unittest
from pathlib import Path
from unittest import mock

from mabi import progress
from mabi.bot import Bot, Marks
from mabi.session import GameSession
from mabi.monitor import handlers
from mabi.profile import game_date
from mabi.tasks import abyss, arbeit, clear, questwin
from mabi.vision import Match
import tomllib
from pathlib import Path as _P
MONITOR = tomllib.loads((_P(__file__).resolve().parent.parent / "config.default.toml").read_text(encoding="utf-8"))["monitor"]


class Clock:
    def __init__(self):
        self.t = 1000.0

    def __call__(self):
        return self.t


class ProgressTest(unittest.TestCase):
    def setUp(self):
        self.clock = Clock()
        p = mock.patch.object(progress.time, "monotonic", self.clock)
        p.start()
        self.addCleanup(p.stop)

    def test_stalls_without_change(self):
        p = progress.Progress(stall=180)
        p.update(["은 광석 보유 10/100"])
        self.clock.t += 181
        self.assertTrue(p.stalled)

    def test_change_rewinds_clock(self):
        # 100개짜리 채집: 5분이 넘어도 개수가 늘고 있으면 끝나지 않는다 (2026-10-24 82/100 에서 끊긴 일)
        p = progress.Progress(stall=180)
        for n in range(10, 100, 10):
            self.assertTrue(p.update([f"은 광석 보유 {n}/100"]))
            self.clock.t += 120
            self.assertFalse(p.expired)

    def test_cap(self):
        p = progress.Progress(stall=180, cap=600)
        for n in range(20):
            p.update(n)
            self.clock.t += 60
        self.assertTrue(p.expired)
        self.assertFalse(p.stalled)


class QuestWindowTest(unittest.TestCase):
    def test_buttons_on_tab_bar_are_skipped(self):
        # 탭 줄(950)에 걸친 버튼은 누르면 '이벤트' 탭이 눌린다 → 빼고, 위에서부터 정렬
        bot = mock.Mock()
        bot.find_all.return_value = [Match("go", 1700, 900, 150, 60, 0.9),   # 걸침 (아래 끝 960)
                                     Match("go", 1700, 640, 150, 60, 0.9),
                                     Match("go", 1700, 300, 150, 60, 0.9)]
        self.assertEqual([b.y for b in questwin.questwin_buttons(bot, "go")], [300, 640])

    def test_text_ok(self):
        self.assertTrue(questwin.questwin_text_ok(671))
        self.assertFalse(questwin.questwin_text_ok(975))


class SceneSkipTest(unittest.TestCase):
    """뒤에서 도는 동안 '장면 넘기기'·'대화 넘기기' 는 누르지 않는다 (클릭하면 게임이 앞으로 나온다).
    대화는 30초 넘게 그대로면 그때 누른다. 앞에서는 바로 누른다. 어비스·던전 중(scene_skip 꺼짐)엔 연출을 안 누른다."""

    def bot(self, background, foreground=False, shown=None):
        shown = {"scene_skip": 0.9} if shown is None else shown
        b = mock.Mock()
        b.ui = {"scene_skip": "scene_skip", "dialog_skip": "dialog_skip"}
        b.background = background
        b.scene_skip = True
        b.marks, b.no_interrupt = Marks(), contextlib.nullcontext
        b.packets.ok = False
        b.state.available.return_value = False
        b.activity.return_value = None
        b.input.dry_run = False
        b.cfg = {"monitor": MONITOR, "login": {"attendance_skip": "attendance_skip", "first_dialog_xy": [960, 540]},
                 "arbeit": {k: k for k in ("howto_title", "item_missing", "deliver_title", "report", "accept", "alter_button",
                                           "craft_transfer", "craft_go", "craft_make", "craft_list", "dialog_log")},
                 "dungeon": {"touch_xy": [960, 900]}}
        b.ui["confirm_green"] = "confirm_green"
        b.attendance_date = game_date()
        # 점검자(mabi.monitor)가 보는 나머지: 게임 안·로딩 아님·메인 화면 아님
        b.cli.run_limited = False
        b.map_loading.return_value = None
        b.packets.at_charselect.return_value = False
        b.at_main.return_value = False
        for name in ("skip_button", "may_skip_scene", "behind"):  # 판단은 진짜 Bot 의 것
            setattr(b, name, getattr(Bot, name).__get__(b))
        for name in ("cutscene_playing", "dialogue_playing", "_act_state"):  # 패킷·CLI 읽기는 게임 연결 쪽
            setattr(b, name, getattr(GameSession, name).__get__(b))
        b.window.is_foreground.return_value = foreground
        b.vision.has.return_value = True
        b.vision.find.side_effect = lambda f, n: Match(n, 0, 0, 10, 10, shown[n]) if n in shown else None
        return b

    def test_front_clicks_right_away(self):
        b = self.bot(background=False)
        self.assertEqual(clear.clear_blockers(b), "장면 넘기기")
        b.click.assert_called_once()

    def test_behind_never_grabs(self):
        b = self.bot(background=True)
        with mock.patch.object(handlers.time, "monotonic", side_effect=(100.0 * i for i in itertools.count(1))):
            for _ in range(5):
                self.assertIsNone(clear.clear_blockers(b))
        b.click.assert_not_called()

    def test_background_task_but_game_in_front_clicks(self):
        b = self.bot(background=True, foreground=True)  # 사람이 게임을 앞에 두고 보고 있으면 눌러도 된다
        self.assertEqual(clear.clear_blockers(b), "장면 넘기기")

    def test_scene_skip_off_never_clicks_scene(self):
        b = self.bot(background=False)  # 어비스·던전 중 — 앞에 있어도 연출은 기다린다
        b.scene_skip = False
        self.assertIsNone(clear.clear_blockers(b))
        b.click.assert_not_called()

    def test_scene_looking_like_dialog(self):
        # 밝은 보스 출현 연출: '장면 넘기기' 가 '대화 넘기기' 기준도 넘음 → 점수 높은 쪽(장면)으로 본다 (2026-10-25)
        b = self.bot(background=False, shown={"dialog_skip": 0.72, "scene_skip": 0.86})
        b.scene_skip = False
        self.assertIsNone(clear.clear_blockers(b))
        b.click.assert_not_called()

    def test_packet_cutscene_is_not_dialog(self):
        b = self.bot(background=False, shown={"dialog_skip": 0.9})
        b.scene_skip = False
        b.packets.ok, b.packets.state.cutscene, b.packets.state.fresh = True, True, True
        b.packets.state.in_dialogue = False  # 연출 중 — 대화 패킷은 없다
        b.packets.state.attending.return_value = False
        self.assertIsNone(clear.clear_blockers(b))
        b.click.assert_not_called()

    def packet_bot(self, in_dialogue, cutscene=False):
        b = self.bot(background=False, shown={"dialog_skip": 0.9})
        b.packets.ok = True
        b.packets.state.fresh, b.packets.state.cutscene = True, cutscene
        b.packets.state.in_dialogue = in_dialogue
        return b

    def test_packet_decides_kind(self):
        # 그림은 '대화 넘기기' 지만 패킷이 대화도 컷신도 아니라고 하면 연출로 본다 — 대화로 누를 일이 없다
        self.assertEqual(self.packet_bot(in_dialogue=False).skip_button(None)[0], "scene")
        self.assertEqual(self.packet_bot(in_dialogue=True).skip_button(None)[0], "dialog")
        self.assertEqual(self.packet_bot(in_dialogue=True, cutscene=True).skip_button(None)[0], "scene")

    def test_cli_decides_kind_without_packet(self):
        b = self.bot(background=False, shown={"dialog_skip": 0.9})
        b.state.available.return_value = True
        b.activity.return_value = {"IsDialoguePlaying": False}
        self.assertEqual(b.skip_button(None)[0], "scene")

    def test_behind_dialog_waits_then_clicks(self):
        b = self.bot(background=True, shown={"dialog_skip": 0.9})
        with mock.patch.object(handlers.time, "monotonic", return_value=100.0):
            self.assertIsNone(clear.clear_blockers(b))
        with mock.patch.object(handlers.time, "monotonic", return_value=131.0):
            self.assertEqual(clear.clear_blockers(b), "대화 넘기기")
        b.click.assert_called_once()


class ArbeitTest(unittest.TestCase):
    def test_buttons_filter_keeps_titles(self):
        items = [("국경 수비대 물자 보급", 1400, 880), ("지원하기", 1756, 975), ("진행하기", 1756, 671)]
        with mock.patch.object(arbeit.ocr, "find_texts", return_value=items):
            got = arbeit._buttons(mock.Mock())
        self.assertIn(("국경 수비대 물자 보급", 1400, 880), got)  # 글자는 걸쳐도 남긴다 (카드 제목 짐작용)
        self.assertIn(("진행하기", 1756, 671), got)
        self.assertNotIn(("지원하기", 1756, 975), got)

    def test_card_title(self):
        # 카드: 제목 / NPC 위치·'n시간 남음' / 설명(두 줄) / 버튼
        items = [("국경 수비대 물자 보급", 1400, 300), ("가이레흐 언덕 · 1일 11시간 남음", 1450, 340),
                 ("설명 첫 줄", 1450, 380), ("설명 둘째 줄", 1450, 410), ("진행하기", 1756, 470)]
        self.assertEqual(arbeit._card_title(items, 1756, 470), "국경 수비대 물자 보급")

    def test_same_tolerates_ocr(self):
        self.assertTrue(arbeit._same("국경 수비대 물자 보급", "국경 수비대 물자보급"))
        self.assertTrue(arbeit._same("별과 돌이 빚은 광석", "별과 돌이 빛은 광석"))
        self.assertFalse(arbeit._same("일생일대의 위기", "국경 수비대 물자 보급"))
        self.assertTrue(arbeit._same("영양 듬뿍 스튜", "영양 듬뿐 스튜"))  # 짧은 제목 한 글자 (2026-11-20)
        self.assertFalse(arbeit._same("영양 듬뿍 스튜", "영양 가득 스프"))

    def test_button_word_tolerates_ocr(self):
        self.assertTrue(arbeit._is("지원 하기", arbeit.APPLY))
        self.assertTrue(arbeit._is("지원하기》", arbeit.APPLY))
        self.assertFalse(arbeit._is("진행하기", arbeit.APPLY))
        self.assertFalse(arbeit._is("지원하기", arbeit.PROGRESS))
        self.assertFalse(arbeit._is("귀리를 먹다 보면 지원하기", arbeit.APPLY))

    def test_apply_missing_is_not_ok(self):
        """'구인 마감' 도 '지원하기' 도 못 읽으면 지원할 일이 없다고 보지 않는다 (2026-10-29: 목록이 있는데 0개 완료 OK)."""
        bot = mock.MagicMock()
        bot.cfg = {"monitor": MONITOR, "arbeit": {"list_pages": 1, "list_scroll_at": [0, 0], "accept": "x", "travel_timeout": 1}}
        with mock.patch.object(arbeit, "open_arbeit_tab"), \
                mock.patch.object(arbeit.ocr, "find_texts", return_value=[("구인 중", 1274, 167)]):
            self.assertEqual(arbeit._apply_top(bot), "missing")
        self.assertEqual(bot.snapshot.call_count, 2)

    def test_only_accepted_card_means_nothing_to_apply(self):
        """수락해 둔 일('진행하기')만 남은 목록은 지원할 일이 없는 것 (2026-10-30 '옷감이 필요해' 하나)."""
        bot = mock.MagicMock()
        bot.cfg = {"monitor": MONITOR, "arbeit": {"list_pages": 1, "list_scroll_at": [0, 0], "accept": "x", "travel_timeout": 1}}
        items = [("구인 중", 1274, 167), ("옷감이 필요해", 1400, 286), ("진행하기", 1756, 600)]
        with mock.patch.object(arbeit, "open_arbeit_tab"), mock.patch.object(arbeit.ocr, "find_texts", return_value=items):
            self.assertIs(arbeit._apply_top(bot), False)
        bot.snapshot.assert_not_called()

    # 건너뛴 일 하나('진행하기') 아래 구인 카드 둘 ('지원하기')
    LIST = [("옷감이 필요해", 1400, 230), ("티르 코네일 · 1일 남음", 1450, 270), ("진행하기", 1756, 400),
            ("양털 납품", 1400, 480), ("티르 코네일 · 3시간 남음", 1450, 520), ("지원하기", 1756, 640),
            ("신성한 강철", 1400, 700), ("지원하기", 1756, 860)]

    @staticmethod
    def quest(title):
        return {"QuestTitle": title, "Source": "pinned_sub", "Objectives": []}

    def round(self, query, skipped=None):
        bot = mock.MagicMock()
        bot.cfg = {"monitor": MONITOR, "arbeit": {"list_pages": 2, "list_scroll_at": [0, 0], "accept": "x", "travel_timeout": 1}}
        bot.marks = Marks(arb_titles=set())
        bot.interrupt_n = 0
        bot.state.query.side_effect = query
        r = arbeit._Round.__new__(arbeit._Round)
        r.bot, r.skipped, r.stuck, r.done, r.panel, r.unconfirmed = bot, dict(skipped or {}), [], [], None, 0
        r.verdicts, r.book = {}, {}
        return r

    def test_open_list_applies_without_reopening(self):
        """할 일을 찾으러 연 목록에 '지원하기' 가 보이면 창을 닫고 다시 열지 않고 그 자리를 누른다 (사용자 2026-11-23).
        지원 앞 추적 칸 제목은 창을 열기 전에 본다 — 창이 열려 있으면 CLI 가 추적 칸을 못 본다."""
        order = []

        def query(*a, **k):
            order.append("cli")
            return [self.quest("[긴급 의뢰] 사이드")] + ([self.quest("양털 납품")] if "apply" in order else [])

        def apply_top(bot, at, skip=None):
            order.append("apply")
            self.assertEqual(at, (1756, 640))  # 맨 위 '지원하기'
            return True
        r = self.round(query, {"옷감이 필요해": "가공 필요"})
        with mock.patch.object(arbeit, "_settle"), \
                mock.patch.object(arbeit, "open_arbeit_tab", side_effect=lambda b: order.append("open")), \
                mock.patch.object(arbeit.ocr, "find_texts", return_value=self.LIST), \
                mock.patch.object(arbeit, "_apply_top", side_effect=apply_top):
            self.assertEqual(r.pick(), (None, False))
            self.assertIsNotNone(r.panel)
            self.assertTrue(r.apply_new())
        # 고르기(CLI) → 창을 열기 전 추적 칸(CLI) → 창 열기 → 다시 열지 않고 지원 → 새 일 확인(CLI)
        self.assertEqual(order, ["cli", "cli", "open", "apply", "cli"])
        r.bot.to_main.assert_called_once()  # 창을 열기 전 한 번뿐 — 목록은 닫지 않았다
        self.assertIn("양털 납품", r.bot.marks.arb_titles)  # 사이드 퀘스트를 새 일로 알지 않았다
        self.assertIsNone(r.panel)

    def test_open_list_not_used_after_interrupt(self):
        """목록을 연 뒤 끼어든 창을 넘겼으면 목록이 닫혔을 수 있다 → 창을 새로 열어 지원한다. 추적 칸은 열기 전에 본 것 그대로."""
        r = self.round(lambda *a, **k: [])
        r.panel = arbeit._Panel(apply=(1756, 640), tracked=frozenset(), interrupts=0)
        r.bot.interrupt_n = 1
        with mock.patch.object(arbeit, "_apply_top", return_value=False) as top:
            self.assertFalse(r.apply_new())
        top.assert_called_once_with(r.bot, None, r.pre_skip)
        r.bot.state.query.assert_not_called()

    def test_closed_list_with_skipped_job_stops_without_reopening(self):
        """'구인 마감' 목록에 건너뛴 일만 남았으면 지원하러 창을 또 열지 않고 그만한다 (예전엔 닫고 다시 열어 마감을 또 봤다)."""
        items = self.LIST[:3] + [("새로운 아르바이트를 기다려주세요", 1500, 600)]
        r = self.round(lambda *a, **k: [], {"옷감이 필요해": "가공 필요"})
        with mock.patch.object(arbeit, "_settle"), mock.patch.object(arbeit, "open_arbeit_tab") as opened, \
                mock.patch.object(arbeit.ocr, "find_texts", return_value=items):
            self.assertIs(r.pick(), arbeit._STOP)
        opened.assert_called_once()
        self.assertIsNone(r.panel)
        self.assertEqual(r.bot.to_main.call_count, 2)  # 열기 전 · 닫기
        self.assertFalse(r.bot.marks.arb_closed)  # 수락해 둔 일이 남았다 — 숙제 확인(verify)은 '넘김'

    def test_apply_top_uses_open_list_first(self):
        """첫 시도는 열어 둔 목록의 자리를 바로 누른다 (창 다시 열기·앞 정리 없음). 수락을 못 하면 다시 할 땐 창을 새로 연다."""
        bot = mock.MagicMock()
        bot.cfg = {"monitor": MONITOR, "arbeit": {"list_pages": 1, "list_scroll_at": [0, 0], "accept": "x", "travel_timeout": 1}}
        with mock.patch.object(arbeit, "open_arbeit_tab") as opened, mock.patch.object(arbeit, "_fast_travel"), \
                mock.patch.object(arbeit, "_wait_accept", return_value=True), \
                mock.patch.object(arbeit.monitor.Monitor, "settle") as settle:
            self.assertTrue(arbeit._apply_top(bot, (1756, 640)))
        opened.assert_not_called()
        settle.assert_not_called()
        bot.click.assert_called_once_with((1756, 640))
        bot.reset_mock()
        with mock.patch.object(arbeit, "open_arbeit_tab") as opened, mock.patch.object(arbeit, "_fast_travel"), \
                mock.patch.object(arbeit, "_wait_accept", side_effect=[False, True]), \
                mock.patch.object(arbeit.ocr, "find_texts", return_value=[("지원하기", 1756, 700)]), \
                mock.patch.object(arbeit.monitor.Monitor, "settle"):
            self.assertTrue(arbeit._apply_top(bot, (1756, 640)))
        opened.assert_called_once()
        self.assertEqual([c.args[0] for c in bot.click.call_args_list], [(1756, 640), (1756, 700)])

    def test_missing_items(self):
        job = {"title": "x", "objectives": [
            {"Description": "<b>은 광석</b> 보유 82/100", "IsCompleted": False},
            {"Description": "상급 생가죽 보유 20/20", "IsCompleted": True},
            {"Description": "아이던에게 납품", "IsCompleted": False}]}
        self.assertEqual(arbeit.missing_items(job), ["은 광석 보유 82/100"])
        self.assertEqual(arbeit._item_name("은 광석 보유 82/100"), "은 광석")


class ShotTest(unittest.TestCase):
    """실제 캡처로 OCR 판정 확인. 그림은 tests/fixtures — tools/make_fixture.py 로 시험이 읽는 영역만 남기고
    나머지를 검게 지운 것 (캡처 원본은 캐릭터 이름이 보여 captures/ 에만 둔다). 없으면 건너뜀.
    예전엔 logs/shots 의 캡처를 그대로 읽어, 스크린샷을 정리하다 캡처가 지워졌다 (2026-10-25) — 다시 찍어 넣었다.
    '진행하기' 가 보이는 아르바이트 목록만 아직 없다 (그날 아르바이트를 다 한 캐릭터뿐이었다)."""
    FIXTURES = Path(__file__).resolve().parent / "fixtures"

    def frame(self, name):
        p = self.FIXTURES / name
        if not p.exists():
            self.skipTest(f"시험 그림 없음: {name}")
        import cv2
        import numpy as np
        return cv2.imdecode(np.fromfile(str(p), np.uint8), cv2.IMREAD_COLOR)

    def entry_texts(self, name):
        from mabi import gamedata as gd, ocr
        f = self.frame(name)
        top = [t for t, *_ in ocr.find_texts(f, gd.region("abyss_entry_top"))]
        right = [t for t, *_ in ocr.find_texts(f, gd.region("abyss_entry_right"))]
        return top, right

    def test_abyss_dead_screen(self):  # 2026-10-25 실기: 혼자 쓰러짐, 남은 부활 횟수 3/3 + '여기서 부활' 버튼
        from mabi.vision import Vision
        from mabi import paths as P
        f = self.frame("abyss_dead_revives3.png")
        self.assertIsNotNone(Vision(P.load().templates).find(f, "revive_here"))

    def test_abyss_entry_together(self):  # 2026-10-25 실기: 함께하기 탭, 입구 근처 → '입장하기'
        from mabi import gamedata as gd
        top, right = self.entry_texts("abyss_entry_together.png")
        self.assertTrue(any(gd.text("abyss_together") in t for t in top))
        self.assertTrue(any(gd.text("abyss_enter") in t for t in right))

    def test_arbeit_closed(self):  # 2026-10-25 실기: 오늘 아르바이트를 다 함 — '구인 마감', 누를 버튼 없음
        from mabi import gamedata as gd
        bot = mock.Mock()
        bot.frame.return_value = self.frame("questwin_arbeit_closed.png")
        items = arbeit._buttons(bot)
        self.assertTrue(any(w in arbeit.ocr.nospace(t) for t, _, _ in items for w in gd.words("arbeit_closed")))
        self.assertFalse([t for t, _, _ in items if arbeit.ocr.nospace(t) in (arbeit.PROGRESS, arbeit.APPLY)])

    def test_arbeit_panel_button(self):  # 퀘스트 창 아르바이트 탭, 다 보이는 '진행하기' 하나 (아르바이트가 남은 날 찍을 것)
        bot = mock.Mock()
        bot.frame.return_value = self.frame("questwin_arbeit.png")
        got = [(t, y) for t, _, y in arbeit._buttons(bot) if arbeit.ocr.nospace(t) == arbeit.PROGRESS]
        self.assertEqual(len(got), 1)


class RevivesLeftTest(unittest.TestCase):
    def test_packet_first(self):
        from mabi.packet_monitor import PacketMonitor
        import time
        m = PacketMonitor(None)
        m.status, m.last_rx = "running", time.monotonic()
        bot = mock.Mock(packets=m)
        self.assertIsNone(abyss.revives_left(bot))  # 모름 → 화면 글자로
        m.apply("revive.count", {"used": 1, "max": 3})
        self.assertEqual(abyss.revives_left(bot), 2)
        m.apply("revive.count", {"used": 3, "max": 3})
        self.assertEqual(abyss.revives_left(bot), 0)  # 다 씀 → 나가기
        m.apply("revive.count", {"used": 1, "max": 6})  # 최대는 판마다 다르다 (파티 보스전 6)
        self.assertEqual(abyss.revives_left(bot), 5)


class AttendanceTest(unittest.TestCase):
    """오전 6시가 지나 필드로 나오면 뜨는 출석 대사 — 어비스 반복처럼 접속 단계를 안 거쳐도 넘긴다."""

    def bot(self, date, shown=("dialog_log",), dialogue=True, at_main=False):
        b = mock.Mock()
        b.cfg = {"monitor": MONITOR, "login": {"attendance_skip": "attendance_skip", "first_dialog_xy": [960, 540]},
                 "arbeit": {"dialog_log": "dialog_log"}}
        b.attendance_date = date
        b.marks = Marks()
        b.vision.has.return_value = True
        b.vision.find.side_effect = lambda f, n: Match(n, 5, 5, 10, 10, 0.9) if n in shown else None
        b.packets.ok = True
        b.packets.state.in_dialogue = dialogue
        b.packets.state.attending.return_value = False  # 출석 시작 패킷은 따로 (test_monitor.AttendanceTest)
        b.skip_button.return_value = None
        b.at_main.return_value = at_main
        return b

    def test_skip_button_always(self):
        from mabi import situation
        b = self.bot(game_date(), shown=("attendance_skip",))
        self.assertEqual(situation.clear_attendance(b, frame=object()), "출석부 건너뛰기")
        b.click.assert_called_once()

    def test_first_line_only_after_date_change(self):
        from mabi import situation
        self.assertIsNone(situation.clear_attendance(self.bot(game_date()), frame=object()))
        b = self.bot("2000-01-01")
        self.assertEqual(situation.clear_attendance(b, frame=object()), "출석 첫 대사")
        b.click.assert_called_once_with((960, 540))
        self.assertIsNone(situation.clear_attendance(self.bot("2000-01-01", dialogue=False), frame=object()))
        # 대화 신호만 있고 대화 창이 없으면 (각인 강화 창 등 다른 창 위) 누르지 않는다
        b = self.bot("2000-01-01", shown=())
        self.assertIsNone(situation.clear_attendance(b, frame=object()))
        b.click.assert_not_called()


if __name__ == "__main__":
    unittest.main()
