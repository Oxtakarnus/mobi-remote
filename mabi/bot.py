"""태스크가 사용하는 고수준 조작 API — 작업 하나의 실행 문맥 (Bot).

게임 하나와의 연결(창·캡처·입력·Vision·CLI·패킷)은 GameSession(mabi/session.py)이 쥐고, Bot 은 그것을 들고
작업마다 다른 것(설정·캐릭터·단계 기록·멈춤 키·시간 상한·뒤에서 돌기·끼어들기 …)과 기다림을 맡는다.
bot.window · bot.packets · bot.activity() 처럼 연결 쪽 것도 Bot 에서 그대로 부른다 (session 에 넘긴다).

좌표는 모두 게임 클라이언트 기준이며, 클릭 시 화면 좌표로 변환한다.
F12(설정 game.stop_key)를 누르면 다음 대기/캡처 시점에 StopRequested 가 발생해 전체 실행이 중단된다.
5초 안에 멈추지 못하면 프로세스를 강제로 끝낸다 (inputs.StopWatcher).
"""
import ctypes
import logging
import random
import time
from contextlib import contextmanager
from dataclasses import dataclass, field
from pathlib import Path

import numpy as np

from . import keys
from .game_state import Activity
from .inputs import StopWatcher, vk_of
from . import cutpoint, judge, packet_monitor
from .session import GameSession
from .vision import Match
from .exceptions import AuthBlocked, ForegroundBlocked, MissingTemplate, Overweight, StepTimeout, StopRequested


DEADLINE_GRACE = 60.0   # 숙제 시간 상한을 넘긴 뒤 정리(나오기 등)에 주는 시간 (초) — 이것도 넘기면 또 StepTimeout
LOAD_LOOK_AFTER, LOAD_LOOK_EVERY = 30.0, 20.0  # 로딩이 이만큼 넘게 가면 이 간격으로 화면에서 네트워크 창을 본다 (wait_loaded)


@dataclass
class Marks:
    """Bot 하나에 걸쳐 다른 모듈(점검자·출석·아르바이트)이 기억하는 시각·값. 예전엔 모듈마다 bot 에 밑줄 속성
    (bot._skip_seen 등)을 붙이고 getattr 기본값으로 읽어, 이름이 틀려도 조용히 기본값이 나왔다. 이제 칸을 여기 적는다."""
    # 점검자 (monitor)
    network_looked: float = 0.0       # '네트워크가 불안정' 창을 마지막으로 글자로 본 때 (detect.look)
    network_tries: list[float] = field(default_factory=list)  # '다시 시도하기' 를 누른 때들 (handlers.network)
    skip_seen: float | None = None    # 뒤에서 도는 중 '대화 넘기기' 를 처음 본 때 (handlers.skip)
    confirm_keyed: float = 0.0        # 뒤에서 '확인' 을 Space 로 보낸 때 (handlers.confirm)
    attendance_clicked: float = 0.0   # 출석 대사를 누른 때 (situation)
    # NPC 대화 (tasks.dialogue) — 덩어리(PacketState.changed_at['dialogue'])마다
    talk_taps: tuple[float | None, int] = (None, 0)  # (덩어리, 그 덩어리에서 넘기기를 누른 수)
    talk_audit: tuple[float | None, bool] = (None, False)  # (마지막으로 기록한 덩어리, 출처끼리 견줬나) — View.audit
    # 아르바이트 (tasks.arbeit)
    gatherable: tuple[int | None, set[str]] | None = None  # (캐릭터 슬롯, 채집으로 구할 수 있는 물품) — 캐릭터마다 한 번 묻고 기억
    arb_titles: set[str] | None = None  # 아르바이트 탭에서 본 카드 제목 (None = 아직 안 봄)
    arb_read: list[list[str]] = field(default_factory=list)  # 카드 버튼을 못 찾았을 때 쪽마다 읽은 글자
    arb_scrolled: int = 0             # 아르바이트 목록을 내린 쪽 수
    arb_closed: bool = False          # 구인 마감이고 수락한 일도 없음
    arb_make: dict[str, int] | None = None  # '필요한 아이템이 없습니다' 창에서 정한 CLI 로 만들 물품 {이름: 모자란 개수} (short_of → _Round.work)
    # 접속 (tasks.login)
    auth_fails: int = 0               # 접속 오류(계정 인증 실패) 창을 본 횟수 — 두 번째면 AuthBlocked


# 음식을 먹은(또는 못 먹은) 뒤 다시 B 를 누르기까지 (초)
EAT_GAP = 60
# 빠른 이동(T)을 눌러도 예약 답이 없으면 몇 번까지 누르나 — 키가 안 먹은 것 (창이 뒤에 있었거나 입력이 빠짐)
FAST_TRAVEL_TRIES = 2
FAST_TRAVEL_REPLY = 2.0  # T 를 누른 뒤 예약 답을 기다리는 시간 (초) — 실측 같은 때(ms) 온다


def _share(frame, name: str, test) -> float:
    """화면의 ui.json 영역 name 에서 test(픽셀 BGR 줄 → 참거짓)가 참인 픽셀의 비율 (0~1)."""
    from . import gamedata as gd
    x, y, w, h = gd.region(name)
    px = frame[y:y + h, x:x + w].reshape(-1, 3).astype(int)
    return float(test(px).mean()) if px.size else 0.0


def _green(px):
    """게임의 초록 버튼 색 (초록이 파랑·빨강보다 40 넘게 큼)."""
    return (px[:, 1] > px[:, 2] + 40) & (px[:, 1] > px[:, 0] + 40)


def _dark_panel(px):
    """창 바탕의 어두운 회색 (서버 연결 끊김 창 — BGR 약 51·39·34)."""
    return (px.max(axis=1) < 70) & (np.ptp(px, axis=1) < 25)


def run_limit_shown(frame) -> bool:
    """연속 실행 제한 창이 이 화면에 떠 있나. 창의 '종료' 버튼 자리(ui.json regions run_limit_button)가 초록인지 먼저 보고
    (창이 있으면 97% 초록, 없는 화면은 0% — 2026-11-10 캡처), 초록이면 창 자리 글자로 확인한다 (OCR). 끊는 자리마다
    부르므로(mabi/restart.watch) 평소엔 색만 본다."""
    from . import gamedata as gd, ocr
    if _share(frame, "run_limit_button", _green) < 0.6:
        return False
    texts = "".join(ocr.nospace(t) for t, _, _ in ocr.find_texts(frame, gd.region("run_limit_popup")))
    return any(ocr.nospace(w) in texts for w in gd.words("run_limit"))


def kick_why(code: int) -> str:
    """세션 강제 종료 알림의 로그 글 (사유 83 = 점검)."""
    return f"패킷: 서버가 세션을 끊음 (사유 {code}{' · 점검' if code == 83 else ''})"


def server_down_shown(frame) -> bool:
    """게임 서버와 연결이 끊긴 창('게임 서버와 연결이 끊어졌습니다. 잠시 후 다시 접속해주세요. (ERROR 83)' + 넓은 초록
    '확인')이 이 화면에 떠 있나. 목요일 정기 점검·임시 점검으로 서버가 내려가면 뜨고 게임을 끌 때까지 남는다
    (2026-11-12 06:00 — 리모콘은 어비스 보스방에서 13분을 그대로 있었다). 창 아래 넓은 초록 버튼(server_down_button)과
    그 위 어두운 창 바탕(server_down_panel)을 색으로 먼저 보고 (이 창 97%·100% — 녹화·실패 화면 262장 중 둘 다 맞는 다른
    화면 없음, 2026-11-12), 맞으면 창 글자로 확인한다 (OCR). 점검자가 상황을 볼 때마다 부르므로 평소엔 색만 본다.
    보다가 터지면(OCR 오류 등) 아니라고 본다 — 이 확인 하나 때문에 상황 판단(monitor.detect.look)이 막히면 안 된다."""
    from . import gamedata as gd, ocr
    try:
        if _share(frame, "server_down_button", _green) < 0.6 or _share(frame, "server_down_panel", _dark_panel) < 0.6:
            return False
        texts = "".join(ocr.nospace(t) for t, _, _ in ocr.find_texts(frame, gd.region("server_down_popup")))
    except Exception:  # noqa: BLE001
        logging.getLogger("mabi").debug("서버 연결 끊김 창을 확인하지 못함", exc_info=True)
        return False
    return any(w in texts for w in gd.words("server_down"))


class Bot:
    def __init__(self, cfg: dict, paths, dry_run: bool = False, force_exit: bool = True, cli=None,
                 session: GameSession | None = None):
        """session: 이미 있는 게임 연결을 같이 쓴다 (gui 의 DailyApi._game_session). 없으면 이 작업만의 연결을 만든다."""
        self.cfg = cfg
        self.paths = paths
        self.log = logging.getLogger("mabi")
        self.session = session if session is not None else GameSession(cfg, paths, dry_run=dry_run, cli=cli)
        i = cfg["input"]
        self.delay = (i["delay_min"], i["delay_max"])
        self.stopper = StopWatcher(vk_of(cfg["game"]["stop_key"]), log=self.log, force_exit=force_exit)
        self.ui = cfg["ui"]
        self.counters = cfg["counters"]
        self.input_mark: int | None = None  # 마지막으로 누르기 직전의 패킷 번호 (아직 누른 적 없으면 None — 지금 상태만 본다)
        self.character: dict | None = None  # 지금 숙제 중인 캐릭터 ({"slot", "name"}), runner 가 설정
        self.watch_weight = False  # 가방이 꽉 찼는지 감시 (숙제 중에만), runner 가 설정
        self._weight_at = 0.0
        self.daily = None  # 오늘 진행 기록 (profile.DailyState), runner 가 설정
        self.also_done: set[str] = set()  # 다른 태스크 안에서 함께 끝낸 태스크 id (runner 가 완료로 기록)
        self.on_clear = None  # 클리어 신호가 온 순간 부를 함수 (clear.cleared_now) — 숙제가 그 자리에서 횟수를 기록
        self.done_at_clear = False  # 이 숙제의 클리어를 이미 함 — 뒤 정리 중 멈춰도 오늘 완료로 기록 (runner)
        self.verified = False  # 지금 숙제가 스스로 완료를 확인했다 (runner 가 다시 확인하지 않는다 — 가이드를 두 번 열던 것)
        self.task_id: str | None = None  # 지금 하는 숙제 id, runner 가 설정
        # 이 숙제를 지난번에 어디까지 했나 ({"stage", "at", ...}) — 도중에 끊겼으면 있다. 숙제가 보고 이어 한다
        self.resume: dict | None = None
        self.deadline: float | None = None  # 지금 숙제의 시간 상한 (monotonic, runner 가 정함) — check_stop 이 본다
        self.on_step = None  # 단계가 바뀔 때 (step, text) — runner 가 화면(작업 큐 카드·오버레이)에 알리려고 설정
        self.marks = Marks()  # 다른 모듈이 이 Bot 에 걸쳐 기억하는 것
        self.monitor = None   # 이 Bot 의 점검자 (monitor.of 가 처음 부를 때 만든다)
        self._frame: np.ndarray | None = None  # 이 작업이 마지막으로 찍은 화면 (find(fresh=False))
        # 게임을 앞으로 가져오지 않고 한다 — 화면은 가려져 있어도 찍고(PrintWindow), 키는 창에 직접 보낸다.
        # 클릭은 그렇게 안 되므로 누를 때만 잠깐 앞으로 가져왔다가 원래 창을 되돌린다 (어비스 반복 중에 쓴다)
        self.background = False
        # 봇을 만들 때(게임을 앞으로 가져오기 전) 쓰던 창 — 뒤로 보내 도는 숙제(나이트메어 드릴)가 그 창을 돌려준다
        self.user_window = ctypes.windll.user32.GetForegroundWindow()
        # 기다리는 게 오래 안 나오면 막는 화면(대화·연출·퀘스트 클리어 확인·화면 터치)을 넘겨 본다 (tasks.clear.clear_blockers).
        # 혼자 오래 도는 일(일일 숙제·어비스 반복)만 켠다 — runner·abyss.repeat 가 설정
        self.auto_clear = False
        self._clearing = False
        # 무작위 이벤트 끼어들기 (monitor.interrupts) — 기본은 없다고 보고, 패킷 신호가 있으면 기본 동작(check_stop) 안에서
        # 화면을 한 번 본다. 화면에 떠 있을 때만 하던 일을 멈추고 넘긴다.
        # _npc_owned: NPC 대화를 태스크가 다루는 중 (npc_talk) · _interrupting: 끼어들기·점검 중 (다시 끼어들지 않는다)
        self.interrupts = not dry_run
        self._npc_owned = 0
        self._interrupting = False
        self._switching = 0  # 게임을 끄거나 켜는 중 (game_switching) — check_stop 이 멈춤 요청만 본다
        self._interrupt_off: dict[str, float] = {}
        self._watch = None          # monitor.interrupts.Watch (처음 볼 때 만든다)
        self.interrupt_spent = 0.0  # 끼어들기에 쓴 시간 합 — 기다리는 쪽이 시간 상한을 그만큼 늘린다
        self.interrupt_n = 0        # 끼어들기를 넘긴 횟수 — 늘었으면 하던 동작이 막혔을 수 있어 다시 한다 (act·press.until)
        # 반사 (monitor.reflex) — 빠른 이동처럼 뜨면 늘 같은 것을 하는 동작. check_stop 이 0.1초마다 본다.
        # _reflex_off: 작업이 잠깐 꺼 둔 반사 {이름: 겹친 수} (reflex_off)
        self.reflexes = not dry_run
        self._reflex_list = None
        self._reflex_off: dict[str, int] = {}
        self._reflexing = False
        # 연출의 '장면 넘기기' 를 누르나. 어비스·던전을 도는 동안은 끈다 — 연출은 스스로 끝나고, 누르면 뒤에서 돌던 게임이
        # 앞으로 튀어나온다 (2026-10-25 사용자: "어비스나 던전 돌 동안은 장면 넘기기를 안해도 될 것 같아")
        self.scene_skip = True
        # 출석을 넘긴 게임 날짜 (situation.attendance_due). 시작할 때는 이미 넘긴 것으로 본다 — 접속 단계가 출석을 따로
        # 넘기고, 이 실행 도중 오전 6시를 넘기면 (어비스 반복 등) 그때부터 출석 대사를 넘길 준비를 한다
        from .profile import game_date
        self.attendance_date = game_date()

    def step(self, step: str, text: str = "", **data) -> None:
        """숙제 안의 단계를 오늘 기록에 남긴다 (끊긴 뒤 다시 시작하면 bot.resume 으로 돌아온다).
        step 은 단계 키 (숙제마다 정한 고정 이름 — 이어 하기는 이걸로 판단), text 는 로그·화면용 설명."""
        self.log.info(f"  · [{step}] {text}" if text else f"  · [{step}]")
        if self.daily is not None and self.character and self.task_id:
            self.daily.set_step(self.character["slot"], self.task_id, step, text, **data)
        if self.on_step:
            self.on_step(step, text)  # runner._emit 이 화면 쪽 오류를 삼킨다
        # 정해진 시간에만 하는 일이 열렸으면 여기(단계가 바뀌는 때)서 끊고 그 일을 먼저 — 기록한 뒤라 이 단계부터 이어 한다
        cutpoint.check(self, step)

    def check_in(self) -> None:
        """작업·숙제를 시작할 때마다 (처음이든 일시정지 뒤 이어 하기든) 지금 상태부터 다시 본다 — 패킷이 기억하는 지난
        상태를 믿고 시작하지 않는다 (PacketMonitor.reconcile). 캐릭터 선택 화면·로딩이면 CLI 가 답하지 않아 그런 상태는
        모름으로 둔다. CLI 연결 여부도 여기서 다시 묻는다 — 처음 한 번 정한 값이 실행 내내 남아 있었다.
        메인 화면이면 배고픔도 본다 — 접속 직후(출석 화면 뒤) 'B' 표시가 늦게 떠 놓치고, 요일 던전은 메인 화면으로
        돌아오지 않고 바로 출발해 배고픈 채로 갔다 (11-05 사용자)."""
        try:
            if self.at_main():
                self.eat_if_hungry()
        except Exception as e:  # noqa: BLE001 — 먹기 확인이 작업 시작을 막으면 안 된다
            self.log.debug(f"시작 점검: 배고픔 확인 실패 {e}")
        if self.packets.status != "running":
            return
        self.state.available(refresh=True)
        self.session.cli_checked = time.monotonic()
        act = self.activity(max_age=0)
        changed = self.packets.reconcile(act)
        from . import situation
        situation.check_attendance(self)
        if changed or not act:
            self.log.info(f"시작 점검 ({'CLI' if act else 'CLI 응답 없음 → 모름으로'}): "
                          + (", ".join(changed) if changed else "패킷 상태와 같음"))
        else:
            self.log.debug("시작 점검: 패킷 상태와 CLI 가 같음")

    # ---- 게임 연결 (GameSession 에 넘긴다 — 바깥에서는 bot.window · bot.packets · bot.activity() 그대로) ----
    window = property(lambda self: self.session.window)
    screen = property(lambda self: self.session.screen)
    vision = property(lambda self: self.session.vision)
    input = property(lambda self: self.session.input)
    digits = property(lambda self: self.session.digits)
    cli = property(lambda self: self.session.cli)
    state = property(lambda self: self.session.state)
    packets = property(lambda self: self.session.packets)
    box = property(lambda self: self.session.box)
    shot_dir = property(lambda self: self.session.shot_dir)

    def activity(self, max_age: float = 1.0) -> dict | None:
        return self.session.activity(max_age)

    def environment(self, max_age: float = 3.0) -> dict | None:
        return self.session.environment(max_age)

    def _act_state(self, act: dict | None) -> Activity:
        return self.session._act_state(act)

    def overweight(self) -> str | None:
        return self.session.overweight()

    def just_arrived(self) -> bool:
        """패킷: 맵에 들어온 지 설정 timing.after_map 초가 안 됐다 (로딩 화면이 걷힌 직후 HUD·창이 아직 뜨는 중일 수 있다)."""
        p = self.packets
        return bool(p.ok and not p.state.loading and p.state.entered_at
                    and time.monotonic() - p.state.entered_at < self.cfg["timing"]["after_map"])

    def map_loading(self) -> bool | None:
        return self.session.map_loading()

    def is_loading(self) -> bool:
        return self.session.is_loading()

    def in_game(self, since: int | None = None) -> bool:
        return self.session.in_game(since)

    def auto_traveling(self, act: dict | None = None) -> bool:
        return self.session.auto_traveling(act)

    def fast_travel_ok(self, act: dict | None = None) -> bool:
        return self.session.fast_travel_ok(act)

    def in_combat(self, act: dict | None = None, cli_first: bool = False) -> bool:
        return self.session.in_combat(act, cli_first)

    def dialogue_playing(self, act: dict | None = None) -> bool:
        return self.session.dialogue_playing(act)

    def cutscene_playing(self) -> bool | None:
        return self.session.cutscene_playing()

    def resumed_at(self, *steps: str) -> dict | None:
        """지난번에 이 숙제가 steps 중 한 단계에서 끊겼으면 그 기록."""
        r = self.resume
        return r if r and r.get("step") in steps else None

    # ---- 기본 ----
    def check_stop(self) -> None:
        if self.stopper.stopped.is_set():
            raise StopRequested()
        if self._switching:
            return
        self.check_server()
        if self.deadline and time.monotonic() > self.deadline:
            # 숙제 하나의 시간 상한 (runner 가 정함). 안쪽 대기마다 상한이 있어도 그것들이 되풀이되면 끝없이 늘어진다.
            # 지우지 않고 정리할 시간만 더 준다 — 화면 확인 등이 except Exception 으로 이 예외를 삼켜도 다시 끊긴다
            # (지우면 그 숙제는 상한 없이 돈다). 숙제가 끝나면 runner 가 지운다
            self.deadline = time.monotonic() + DEADLINE_GRACE
            raise StepTimeout(f"숙제가 시간 상한 안에 끝나지 않음 → {self.snapshot('task_timeout').name}")
        self.check_weight()
        self.check_reflex()
        self.check_interrupt()

    def check_server(self) -> None:
        """패킷이 서버가 세션을 끊었다고 알리면(점검 등 — server_kicked) 화면에 끊김 창이 뜨길 기다리지 않고 바로 게임을 끄고
        작업 큐를 일시정지한다 (사용자 2026-11-19 — 어차피 게임은 못 쓴다). 화면 창은 점검자·실패 처리가 그대로 본다."""
        code = self.server_kicked()
        if code is None:
            return
        self.shut_down_for_server(kick_why(code))
        raise StopRequested()

    def server_kicked(self) -> int | None:
        """패킷: 서버가 이 세션을 끊었나 — 사유 번호(83 = 점검) 또는 None (packet_monitor.kicked)."""
        if self.input.dry_run:
            return None
        code = self.packets.kicked()
        return code if isinstance(code, int) else None

    def shut_down_for_server(self, why: str | None = None) -> str:
        """서버 연결이 끊겨 게임을 끄고 작업 큐를 일시정지한다 (restart.server_down). 끄는 동안 check_stop 이 다시 들어오지
        않게 막고, 패킷 알림은 처리한 것으로 둔다. 큐에 남긴 메모를 돌려준다."""
        from . import restart
        self.packets.kick_handled()
        with self.game_switching():
            return restart.server_down(self, why)

    @contextmanager
    def game_switching(self):
        """게임을 끄거나 켜는 동안 (restart — 다시 켜기·서버 끊김) check_stop 은 멈춤 요청만 본다. 서버 끊김·시간 상한·무게·
        끼어들기는 게임이 떠 있어야 뜻이 있다 — 끄기 직전 남은 '대화 중' 신호로 끼어들기가 30초를 쓰고, 꺼진 뒤 켜는 동안
        다시 와서 없는 창을 찍다가 '게임 다시 켜기' 가 실패했다 (2026-11-22 08:09)."""
        self._switching += 1
        try:
            yield
        finally:
            self._switching -= 1

    def check_interrupt(self) -> None:
        """패킷이 무작위 이벤트(NPC 가 말을 걺·출석)를 알리면 화면을 한 번 보고, 떠 있으면 하던 일을 멈추고 점검자가 넘긴 뒤
        돌아간다 (monitor.interrupts). 화면에 없으면 아무것도 안 한다 — 신호만으로 기다리지 않는다.
        뒤에서 도는 중(어비스 반복)은 클릭이 게임을 앞으로 가져오므로 하지 않는다 — 거기선 태스크의 점검자가 본다."""
        if self._interrupting or not self.interrupts or not self.packets.ok:
            return
        from .monitor import interrupts
        if self._watch is None:
            self._watch = interrupts.Watch()
        what = self._watch.due(self)  # 패킷 상태와 시각만 본다 — 0.1초마다 불려도 가볍다
        if not what or time.monotonic() < self._interrupt_off.get(what, 0) or self.behind():
            return
        if not self.window.find():
            return  # 게임 창이 없다 (꺼짐) — 볼 화면이 없다
        self._interrupting = True
        t0 = time.monotonic()
        try:
            if interrupts.handle(self, what):
                self.interrupt_n += 1
        finally:
            self._interrupting = False
            self.interrupt_spent += time.monotonic() - t0

    def check_reflex(self) -> None:
        """할 때가 된 반사를 한다 (monitor.reflex — 빠른 이동 등). 작업은 그런 동작을 직접 부르지 않는다.
        반사 안의 기다림이 다시 여기로 들어오지 않게 막고, 끼어들기를 넘기는 중에는 하지 않는다."""
        if not self.reflexes or self._reflexing or self._interrupting:
            return
        from .monitor import reflex
        if self._reflex_list is None:
            self._reflex_list = reflex.make()
        # 반사가 누른 키는 작업의 '마지막 입력' 이 아니다 — input_mark 를 그대로 둔다. 작업은 이 표시 뒤에 이동·로딩이
        # 시작됐나로 자기 클릭이 먹었는지 보는데, 반사가 T 를 누르며 표시를 옮기면 이미 온 이동 시작을 못 본다
        mark = self.input_mark
        self._reflexing = True
        try:
            reflex.tick(self, self._reflex_list, {k for k, n in self._reflex_off.items() if n > 0})
        finally:
            self._reflexing = False
            self.input_mark = mark

    @contextmanager
    def reflex_off(self, *names: str):
        """이 구간은 반사 names 를 하지 않는다 — 작업이 처리 코드 대신 '여기선 하지 마' 만 알린다."""
        for n in names:
            self._reflex_off[n] = self._reflex_off.get(n, 0) + 1
        try:
            yield
        finally:
            for n in names:
                self._reflex_off[n] -= 1

    def interrupt_cooldown(self, what: str, secs: float) -> None:
        self._interrupt_off[what] = time.monotonic() + secs

    @contextmanager
    def npc_talk(self):
        """이 동안 NPC 대화는 태스크 몫 — 끼어들기로 넘기지 않는다 (메뉴가 1~2초 늦게 떠 그 전에 넘기면 놓친다)."""
        self._npc_owned += 1
        try:
            yield
        finally:
            self._npc_owned -= 1

    @contextmanager
    def npc_free(self):
        """npc_talk 안에서 다른 숙제의 판(끊긴 주말 어비스·필드 보스 전투)을 마칠 때 — 그동안 NPC 대화는 그 숙제를 따로
        돌릴 때처럼 끼어들기·점검자 몫으로 돌려놓는다."""
        prev, self._npc_owned = self._npc_owned, 0
        try:
            yield
        finally:
            self._npc_owned = prev

    def npc_owned(self) -> bool:
        return self._npc_owned > 0

    @contextmanager
    def no_interrupt(self):
        """끼어들지 않는 구간 (점검자가 화면을 보고 처리하는 중 등)."""
        prev, self._interrupting = self._interrupting, True
        try:
            yield
        finally:
            self._interrupting = prev

    def pause_as_key(self) -> None:
        """멈춤 키(F12)를 누른 것과 같은 일시정지 — 사람이 F12 로 이어 한다. 뒤이어 대기·캡처 때 StopRequested.
        (pause 는 조작 사이의 기본 대기다)"""
        self.stopper.pause()

    def check_weight(self, every: float = 20) -> None:
        """watch_weight 가 켜져 있으면 every 초마다 CLI 로 가방 무게를 보고, 꽉 찼으면 Overweight."""
        if not self.watch_weight or time.monotonic() - self._weight_at < every:
            return
        self._weight_at = time.monotonic()
        if why := self.overweight():  # 무게를 넘으면 자동 이동·전투가 멈추므로 던전 안이라도 바로 그만둔다
            raise Overweight(why)

    def wait_packet(self, pred, timeout: float, since: int | None = None) -> bool | None:
        """패킷 상태(self.packets.state)가 pred 를 만족할 때까지. True 만족 / False 시간 초과 /
        None 감시가 꺼졌거나 서버 패킷이 끊김 — 부르는 쪽은 CLI·화면으로 넘어간다.
        since: 이 이벤트 번호(packets.mark · input_mark) 뒤에 한 번이라도 만족했으면 바로 True — 로딩·이동 시작처럼
        금방 지나가는 상태를 기다릴 때. 누르기 전에 찍은 번호를 넘긴다."""
        end = time.monotonic() + timeout
        while True:
            self.check_stop()
            if not self.packets.ok:
                return None
            if pred(self.packets.state) if since is None else self.packets.saw(pred, since):
                return True
            left = end - time.monotonic()
            if left <= 0:
                return False
            self.packets.changed(min(left, 1.0))

    def wait_loaded(self, timeout: float) -> bool | None:
        """패킷으로 맵 로딩이 끝날 때까지 (로딩 중이 아니면 바로 True). False 시간 초과, None 모름 → 화면·CLI 로.
        로딩이 LOAD_LOOK_AFTER 초 넘게 가면 LOAD_LOOK_EVERY 마다 '네트워크가 불안정' 창을 찾아 '다시 시도하기' —
        이 창은 로딩 화면 위에 떠서 패킷만 보면 끝까지 모른다 (2026-11-29 어비스 입장 로딩에서 10분을 그냥 기다림)."""
        if self.map_loading() is None:
            return None
        start = time.monotonic()
        end = start + timeout
        while True:
            left = end - time.monotonic()
            r = self.wait_packet(lambda s: self.map_loading() is not True, max(0.0, min(left, LOAD_LOOK_EVERY)))
            if r is not False or time.monotonic() >= end:
                return r
            if time.monotonic() - start >= LOAD_LOOK_AFTER:
                self.network_retry()

    def network_retry(self) -> bool:
        """화면에 '네트워크가 불안정' 창이 있으면 '다시 시도하기' (monitor.handlers.network — 거푸 뜨면 일시정지). 눌렀으면 True."""
        from .monitor import detect, handlers
        xy = detect.network_popup(self, self.frame())
        if not xy:
            return False
        handlers.network(self, None, detect.Seen(detect.NETWORK, xy, src="ocr"))
        return True

    def fast_travel(self) -> bool:
        """빠른 이동(T) — 먼 곳으로 자동 이동 중이면 누른다. 먹었으면 True. 반사(monitor.reflex.FastTravel)가 이동마다 부른다 —
        작업은 부르지 않는다 (예전엔 이동마다 작업이 불러, 빠뜨린 검은 구멍은 걸어서 갔다).
        먹었나는 빠른 이동 예약 답(내 요청에만 온다)으로 본다 — 예전엔 누르기만 하고 먹은 것으로 봐 안 먹으면 끝까지 걸어갔다.
        답이 없으면 FAST_TRAVEL_TRIES 번까지. 패킷을 못 쓰면 누른 것으로."""
        key = keys.of(self, "fast_travel")
        if not key:
            return False
        for n in range(FAST_TRAVEL_TRIES):
            if not self.fast_travel_ok():
                return False
            self.log.info("빠른 이동" if not n else "빠른 이동: 예약 답이 없음 → 한 번 더")
            mark = self.packets.mark()
            self.key(key)
            if not self.packets.ok or self._fast_travel_taken(mark):
                return True
        self.log.warning("빠른 이동: T 를 눌러도 예약 답이 없음")
        return False

    def _fast_travel_taken(self, mark: int) -> bool:
        """mark 뒤에 빠른 이동이 예약됐나 — 예약 답(fast_travel.reserve_ok)이나 예약 상태(FastTravelState Reserved…, 같은 때
        온다 — 둘 중 하나만 받아도)."""
        return self.packets.wait(("fast_travel.reserve_ok", "fast_travel.state"), FAST_TRAVEL_REPLY, after=mark,
                                 check=lambda v: str(v.get("state_name", "Reserved")).startswith("Reserved")) is not None

    def skip_button(self, frame=None, skip=()) -> tuple[str, Match] | None:
        """오른쪽 위 넘기기 버튼과 그 종류 ("scene" 연출 / "dialog" 대화). 없으면 None.
        두 버튼은 같은 자리에 '넘기기' 글자가 같고 반투명이라 그림만으로는 헷갈린다 — 밝은 보스 출현 연출의
        '장면 넘기기' 가 '대화 넘기기' 로 잡혀 눌렸다 (2026-10-25 어비스). 그래서 종류는 패킷 → CLI → 그림 순으로 정한다:
        패킷이 컷신 중이면 연출, 대화 중이면 대화, 둘 다 아니면 (대화로 누를 일이 없으니) 연출로 본다."""
        frame = self.frame() if frame is None else frame
        hits = [m for n in (self.ui.get("dialog_skip"), self.ui.get("scene_skip"))
                if n and n not in skip and self.vision.has(n) and (m := self.vision.find(frame, n))]
        if not hits:
            return None
        m = max(hits, key=lambda h: h.score)
        cut = self.cutscene_playing()
        if cut:
            return "scene", m
        p = self.packets
        if cut is not None and p.ok and (p.state.fresh or p.state.in_dialogue):
            return ("dialog" if p.state.in_dialogue else "scene"), m
        act = self.activity()
        if act is not None and "IsDialoguePlaying" in act:
            return ("dialog" if act["IsDialoguePlaying"] else "scene"), m
        return ("scene" if m.name == self.ui.get("scene_skip") else "dialog"), m

    def behind(self) -> bool:
        """뒤에서 도는 중인가 (게임이 앞에 없음) — 클릭하면 게임이 앞으로 튀어나온다."""
        return bool(self.background) and not self.window.is_foreground() and not self.input.dry_run

    def to_back(self, window: int | None = None) -> None:
        """게임을 뒤로 보내고 하던 창(window, 기본 user_window)을 돌려준다 — 이 뒤로 background (키는 창에 직접 보내고,
        클릭할 때만 잠깐 앞으로 가져왔다 되돌린다). 어비스·레이드 반복(Repeat.to_back)·나이트메어 드릴·뱅가드가 같이 쓴다."""
        self.background = True
        self.window.give_back(self.user_window if window is None else window)

    @contextmanager
    def behind_while(self, on: bool = True):
        """이 구간은 게임을 뒤에 두고 한다 (on 일 때 to_back). 끝나면(예외로 끝나도) background 를 끈다 —
        들어간 뒤로만 뒤에서 도는 숙제(나이트메어 드릴·뱅가드 브리치)."""
        try:
            if on:
                self.to_back()
            yield
        finally:
            self.background = False

    def may_skip_scene(self) -> bool:
        """연출의 '장면 넘기기' 를 눌러도 되나 — 어비스·던전 중(scene_skip 꺼짐)이나 뒤에서 도는 중이면 기다린다."""
        return self.scene_skip and not self.behind()

    def is_dead(self, act: dict | None = None) -> bool:
        """내 캐릭터가 쓰러졌나. 패킷 상태가 알면 그것 — CLI 를 물을 때마다 CLI 답으로 맞춰지고 (일어난 신호를 놓쳐도
        CLI 가 살아 있다면 고쳐진다), 패킷이 방금 바꾼 값은 둔다 (부활 창 신호가 CLI IsDead 보다 약 3초 빠르다, death1 실측).
        모르면 CLI. act 는 이미 받아 둔 get_activity 결과 (없으면 묻는다 — 물으면서 패킷 상태도 맞춰진다)."""
        p = self.packets
        if act is None:
            act = self.activity()
        st = p.state
        recent = (p.ok and st.dead is not None
                  and time.monotonic() - st.changed_at.get("dead", 0.0) < packet_monitor.CLI_LAG)
        ui = self.ui.get("revive")
        return bool(judge.decide(self, "쓰러짐", [
            ("패킷 방금", lambda: st.dead if recent else None),  # 부활 창 신호가 CLI IsDead 보다 약 3초 빠르다
            ("CLI", lambda: Activity.of(act).dead if act else None),
            ("패킷", lambda: st.dead if p.ok else None),
            # 화면은 둘 다 모를 때만 본다 — 부활한 뒤에도 버튼이 잠깐 남는다
            ("화면 부활 버튼", lambda: True if (not act and not p.ok and ui and self.vision.has(ui)
                                                and self.vision.find(self.frame(), ui)) else None),
        ]).value)

    def sleep(self, a: float, b: float | None = None) -> None:
        end = time.monotonic() + (random.uniform(a, b) if b else a)
        while True:
            self.check_stop()
            left = end - time.monotonic()
            if left <= 0:
                return
            time.sleep(min(0.1, left))

    def pause(self) -> None:
        """조작 사이의 기본 대기."""
        self.sleep(*self.delay)

    def frame(self) -> np.ndarray:
        self.check_stop()
        if self.background and not self.input.dry_run:
            img = self.session.capture(behind=True)
            if img is not None:
                self._frame = img
                return img
        # 화면을 그대로 캡처하므로 다른 창(터미널, 알림 등)이 위에 있으면 인식이 틀어진다
        self.ensure_focus()
        self._frame = self.session.capture()
        return self._frame

    def _require_template(self, name: str) -> None:
        if not self.vision.has(name):
            raise MissingTemplate(f"템플릿 '{name}' 이 없습니다. tools/capture.py 로 만들어 주세요.")

    # ---- 인식 ----
    def find(self, name: str, region=None, threshold=None, fresh: bool = True) -> Match | None:
        self._require_template(name)
        frame = self.frame() if fresh or self._frame is None else self._frame
        return self.vision.find(frame, name, region, threshold)

    def find_all(self, name: str, region=None, threshold=None) -> list[Match]:
        self._require_template(name)
        return self.vision.find_all(self.frame(), name, region, threshold)

    def exists(self, name: str, **kw) -> bool:
        return self.find(name, **kw) is not None

    def wait_any(self, names: list[str], timeout: float = 10, interval: float = 0.4) -> Match:
        for n in names:
            self._require_template(n)
        start = time.monotonic()
        end, checked, spent = start + timeout, start, self.interrupt_spent
        while True:
            frame = self.frame()
            for n in names:
                m = self.vision.find(frame, n)
                if m:
                    return m
            now = time.monotonic()
            end, spent = end + self.interrupt_spent - spent, self.interrupt_spent  # 끼어들기에 쓴 시간만큼 더 기다린다
            if now > end:
                raise StepTimeout(f"{timeout:.0f}s 안에 {names} 중 아무것도 나타나지 않음")
            if self.auto_clear and now - start > 4 and now - checked > 3:
                checked = now
                self.clear_blockers(skip=names, ocr=now - start > 8)
            self.sleep(interval)

    def clear_blockers(self, skip=(), ocr: bool = False) -> str | None:
        """막는 화면 하나를 넘긴다 (tasks.clear.clear_blockers). 넘겼으면 로그에 남긴다."""
        if self._clearing:
            return None
        from .tasks.clear import clear_blockers
        self._clearing = True
        try:
            what = clear_blockers(self, skip, ocr)
        finally:
            self._clearing = False
        if what:
            self.log.info(f"막는 화면 넘김: {what}")
            self.sleep(1.0, 1.4)
        return what

    def wait(self, name: str, timeout: float = 10, interval: float = 0.4) -> Match:
        return self.wait_any([name], timeout, interval)

    def read_counter(self, name: str) -> int | None:
        """재화 현재값 (예: 'silver', 'tribute'). CLI 조회가 안 되면 HUD 숫자를 판독한다."""
        if self.state.available():
            value = self.state.currency(self.counters["cli_names"][name])
            if value is not None:
                return value
        value = self.digits.read_stable(self.screen.grab, self.counters[name])
        if value is None:
            path = self.snapshot(f"counter_{name}_unreadable")
            self.log.warning(f"{name} 숫자 판독 실패 → {path.name}")
        return value

    # ---- 조작 ----
    def ensure_focus(self) -> None:
        """게임 창이 앞에 없으면 가져온다. 포커스를 옮긴 직후 첫 키 입력은 게임이 무시하므로
        효과 없는 키(Shift)를 한 번 먼저 보낸다."""
        if self.input.dry_run or (self.window.is_foreground() and not GameSession.posted):
            return
        if GameSession.posted:  # 앞에 있어도 — 비활성인 줄 아는 채로 앞에 있을 수 있다
            # 뒤에서 키를 보낸 뒤(post_key) 처음 앞으로 가져오면 게임이 그 활성화를 놓쳐 키·클릭을 무시했다
            # (2026-10-23). 앞으로 → 다른 창(작업 표시줄) → 다시 앞으로, 두 번째 활성화부터 받는다
            self.window.focus()
            self.sleep(1.0)
            self.window.give_back(ctypes.windll.user32.FindWindowW("Shell_TrayWnd", None))
            self.sleep(1.0)
            GameSession.posted = False
        self.window.focus()
        self.sleep(0.8)
        self.session.send_key("shift")
        self.sleep(0.3)

    def click_xy(self, x: int, y: int) -> bool:
        """기준(1920x1080) 좌표를 누른다. 게임 해상도가 달라도 비율대로 실제 자리를 누른다 (Screen.to_screen).
        눌렀으면 True. 게임 창을 앞으로 못 가져오면 누르지 않고 False — 그대로 누르면 다른 창을 누른다. 조용히 넘기면
        부른 쪽은 눌렀다고 믿으므로, 연달아 SKIP_LIMIT 번 못 누르면 StepTimeout 으로 알린다 (구조 점검 2026-10-30, 뒤에서 도는 반복은 빼고)."""
        self.input_mark = self.session.mark_input(f"클릭 ({x}, {y})")  # 누르기 직전 패킷 번호 — wait_packet(since=) 로 '누른 뒤' 를 본다
        if self.background and not self.window.is_foreground() and not self.input.dry_run:
            prev = ctypes.windll.user32.GetForegroundWindow()
            self.ensure_focus()
            if not self.window.is_foreground():
                # 사람이 다른 창에서 입력 중이면 Windows 가 앞으로 가져오기를 막는다 — 그대로 누르면 그 창을 누른다
                # (2026-10-28 레이드 나가기 4번 헛클릭). 이번 클릭은 건너뛰고 부른 쪽이 다시 시도하게 둔다
                return self._click_skipped(x, y)
            self.session.click_at(x, y)
            self.sleep(0.3)
            self.window.give_back(prev)
            self.pause()
            self._skipped_clicks = 0
            return True
        self.ensure_focus()
        if not self.window.is_foreground() and not self.input.dry_run:
            return self._click_skipped(x, y)
        self.session.click_at(x, y)
        self.pause()
        self._skipped_clicks = 0
        self._front_since = None
        return True

    SKIP_LIMIT = 5
    FRONT_LIMIT = 60  # 게임 창을 이만큼(초) 계속 앞으로 못 가져오면 다른 창이 막은 것으로 보고 전체를 멈춘다

    def _front_lost(self) -> None:
        """앞으로 가져오기 실패 — 앞에서 하는 일(사람이 안 쓰는 동안)인데 FRONT_LIMIT 초 넘게 이어지면 ForegroundBlocked.
        2026-12-07 윈도 '장치 설정' 알림이 맨 앞을 잡아 캐릭터마다 접속 실패로 한 시간을 돌았다."""
        if self.background:
            return
        now = time.monotonic()
        since = getattr(self, "_front_since", None)
        if since is None:
            self._front_since = now
            return
        if now - since >= self.FRONT_LIMIT:
            self._front_since = None
            from .window import foreground_name
            raise ForegroundBlocked(f"다른 창({foreground_name()})이 {int(now - since)}초 넘게 게임 앞을 막고 있어 멈춥니다."
                                    f" 그 창을 닫고 이어 하세요 → {self.snapshot('front_blocked').name}")

    def _click_skipped(self, x: int, y: int) -> bool:
        n = self._skipped_clicks = getattr(self, "_skipped_clicks", 0) + 1
        self.log.warning(f"게임 창을 앞으로 가져오지 못해 ({x}, {y}) 클릭을 건너뜀 ({n}/{self.SKIP_LIMIT})")
        self._front_lost()
        # 뒤에서 도는 반복(어비스·레이드)은 사람이 다른 창을 쓰는 게 정상이라 기다렸다 다시 누르게 둔다
        if n >= self.SKIP_LIMIT and not self.background:
            self._skipped_clicks = 0
            raise StepTimeout(f"게임 창을 앞으로 가져오지 못해 {n}번 연달아 누르지 못함 (다른 창이 입력을 잡고 있음?)"
                              f" → {self.snapshot('click_skipped').name}")
        self.sleep(2.0)
        return False

    def long_press(self, x: int, y: int, seconds: float) -> bool:
        """기준 좌표를 seconds 초 동안 누르고 있는다 (나이트메어 드릴 입장 컷신은 화면을 길게 눌러야 넘어간다).
        게임을 앞으로 가져와 누른다. 못 가져왔으면 누르지 않고 False."""
        self.input_mark = self.session.mark_input(f"길게 누름 ({x}, {y}) {seconds:.1f}초")
        self.ensure_focus()
        if not self.window.is_foreground() and not self.input.dry_run:
            return self._click_skipped(x, y)
        self.session.press_at(x, y, seconds)
        self.pause()
        return True

    def hover_off(self, x: int = 300, y: int = 540) -> None:
        """커서를 버튼이 없는 자리(왼쪽 가운데)로 치운다. 누른 버튼 위에 커서가 남아 있으면 마우스를 올린 효과로
        그림이 커져 템플릿이 안 맞는다 (2026-10-24 퀘스트 창 아르바이트 탭 0.85)."""
        self.session.move_to(x, y)

    def scroll(self, x: int, y: int, notches: int) -> None:
        """기준 좌표 (x, y) 에서 휠. notches > 0 위로, < 0 아래로."""
        self.ensure_focus()
        self.session.scroll_at(x, y, notches)

    def drag(self, x1: int, y1: int, x2: int, y2: int, steps: int = 20) -> None:
        """기준 좌표 (x1, y1) → (x2, y2) 로 끈다 (지도 이동 등)."""
        self.ensure_focus()
        self.session.drag_between(x1, y1, x2, y2, steps)

    def click(self, target: str | Match | tuple[int, int], timeout: float = 10) -> Match | None:
        """템플릿 이름이면 나타날 때까지 기다렸다가 중앙을 클릭."""
        if isinstance(target, str):
            m = self.wait(target, timeout)
            self.log.debug(f"click {m.name} score={m.score:.2f} at {m.center}")
            self.click_xy(*m.center)
            return m
        if isinstance(target, Match):
            self.click_xy(*target.center)
            return target
        self.click_xy(*target)
        return None

    def click_if(self, name: str, **kw) -> bool:
        m = self.find(name, **kw)
        if m:
            self.click_xy(*m.center)
        return m is not None

    def click_steps(self, steps: list[str], timeout: float = 10) -> None:
        for step in steps:
            self.click(step, timeout)

    def key(self, key: str) -> None:
        self.input_mark = self.session.mark_input(f"키 {key}")  # 누르기 직전 패킷 번호 (click_xy 와 같음)
        if self.background and not self.window.is_foreground() and not self.input.dry_run:
            self.session.post_key(key)
            self.pause()
            return
        self.ensure_focus()
        if not self.window.is_foreground() and not self.input.dry_run:
            # 앞으로 못 가져왔으면 SendInput 키는 맨 앞의 다른 창으로 간다 — 창에 직접 보낸다
            self.log.warning(f"게임 창을 앞으로 가져오지 못함 → 키 {key} 를 창에 직접 보냄")
            self._front_lost()
            self.session.post_key(key)
            self.pause()
            return
        self._front_since = None
        self.session.send_key(key)
        self.pause()

    # ---- 복구 ----
    def dismiss_popups(self, max_n: int = 6) -> int:
        """남은 창(공지·새 이벤트 창·스텔라 픽·퀘스트 완료 확인 …)을 점검자가 닫는다. NPC 대화는 건드리지 않는다. 닫은 개수."""
        from . import monitor
        mon, ctx = monitor.of(self), monitor.Ctx("popups", "남은 창 닫기", talk=False)
        closed = 0
        for _ in range(max_n):
            seen = mon.check(ctx, guard=False)
            if not seen.done or seen.done in monitor.WAITS:
                break
            closed += 1
            self.sleep(0.4, 0.6)
        return closed

    def close_event_popup(self, hit=None) -> str:
        """이벤트 안내 창 (콜라보 종료 안내 등 — 이벤트마다 그림이 달라 창마다 그림을 두지 않는다) 을 닫는다. 그런 창에 늘 있는
        왼쪽 아래 '오늘 그만 보기' 로 알아보고 그것을 눌러 오늘은 다시 안 뜨게 한다 (사용자 11-30). 그래도 남으면 오른쪽 위
        둥근 X, 그래도면 ESC. 메뉴(ESC) 위에 떠 '게임 종료'·메뉴 항목 클릭을 먹는다 (11-30 12:09 캐릭터 바꾸기 세 번 실패).
        hit: 이미 찾은 '오늘 그만 보기' (없으면 지금 화면에서 찾는다). 닫았으면 한 일 글자, 창이 없으면 ''."""
        lg = self.cfg["login"]
        today, close_x = lg.get("event_today_hide"), lg.get("event_close_x")
        if not (today and self.vision.has(today)):
            return ""
        hit = hit or self.vision.find(self.frame(), today)
        if not hit:
            return ""
        how = "오늘 그만 보기"
        self.click(hit)
        self.sleep(0.8, 1.1)
        frame = self.frame()
        if self.vision.find(frame, today):
            x = close_x and self.vision.has(close_x) and self.vision.find(frame, close_x)
            if x:
                how += " → X"
                self.click(x)
            else:
                how += " → ESC"
                self.key("esc")
            self.sleep(0.8, 1.1)
            if self.vision.find(self.frame(), today):
                self.log.warning(f"이벤트 안내 창이 닫히지 않음 ({how}) → {self.snapshot('event_popup').name}")
                return ""
        self.log.info(f"이벤트 안내 창 닫음 ({how})")
        return f"이벤트 안내 창 닫음 ({how})"

    def run_limit_popup(self) -> bool:
        """화면 위 가운데에 '너무 오랫동안 실행되고 있습니다 · 재시작' 창이 떠 있나 (run_limit_shown). 끊어도 되는 자리마다
        (mabi/restart.watch)와 실패했을 때(outcome.escalate) 본다. 그 자리는 판단에 쓰지 않는다 (ui.json covers).
        창의 '종료' 는 누르지 않는다 — 게임을 다시 켤 때는 창 닫기 신호로 끈다 (mabi/restart)."""
        try:
            return run_limit_shown(self.frame())
        except Exception:  # noqa: BLE001 — 확인 실패가 실패 처리를 막으면 안 된다
            return False

    def server_down_popup(self) -> bool:
        """게임 서버와 연결이 끊긴 창(점검 등)이 떠 있나 (server_down_shown). 점검자는 상황마다 보고(monitor.detect
        SERVER_DOWN), 일이 실패했을 때도 본다(outcome.escalate) — 떠 있으면 게임을 끄고 일시정지 (mabi/restart.server_down)."""
        try:
            return server_down_shown(self.frame())
        except Exception:  # noqa: BLE001 — 확인 실패가 실패 처리를 막으면 안 된다
            return False

    def at_main(self, frame=None) -> bool:
        """필드 메인 화면인가 — 메인 화면 판정은 모두 여기 하나로 본다 (frame 을 주면 그 화면으로).
        패킷이 맵 로딩 중이라고 하면 아니다 (로딩 화면 직전·직후 HUD 가 잠깐 보인다).
        '창이 하나도 안 열림' 은 패킷·CLI 에 없어서 (get_activity MainButtonState 는 창을 열어도 Compass — 2026-11-09)
        그 다음은 HUD 그림으로 본다: ESC 글자, 애매하면 K·I 키 표시까지 (templates/index.json hud_main assist)."""
        if self.map_loading() or self.packets.at_charselect():
            return False
        if frame is not None:
            return self.vision.find(frame, self.ui["main_hud"]) is not None
        return self.exists(self.ui["main_hud"])

    def no_food(self, look: bool = True) -> bool:
        """이 캐릭터가 오늘 먹을 음식이 없나. 배고픈데 음식이 없으면 좌상단에 빨간 원 + 식기 아이콘이 뜬다.
        그 상태에서 B 를 누르면 제작 창이 열리므로, 한 번 보이면 오늘 기록해 두고 먹기를 시도하지 않는다.
        look: 지금 화면도 본다 (메인 화면일 때만 의미가 있다)."""
        slot = self.character["slot"] if self.character else None
        if self.daily is not None and slot is not None and self.daily.flag(slot, "no_food"):
            return True
        name = self.ui.get("food_none")
        if not look or not name or not self.vision.has(name) or not self.exists(name):
            return False
        self.log.info("음식 없음 표시 → 오늘은 음식 먹기를 하지 않음")
        if self.daily is not None and slot is not None:
            self.daily.set_flag(slot, "no_food")
        return True

    def eat_if_hungry(self) -> bool:
        """메인 화면으로 돌아올 때·싸우는 동안 본다: 좌상단 음식 아이콘('B' 표시)이 떠 있으면 B 를 눌러 음식을 먹는다.
        그 아이콘이 게임이 '지금 먹으라' 고 띄우는 표시이고, 없을 때 B 는 아무 의미가 없다 (사용자 2026-12-04 — 아이콘만 본다).
        CLI 포만감으로 누르던 때(11-22~12-04)는 포만감 25~6% 에서 누른 B 가 40번 넘게 모두 아이템 사용 답이 없었다.
        안 먹히면 경고를 남기고 EAT_GAP 뒤 다시 본다.
        하루 횟수 제한은 없다 (예전 run.food_max=2 — 드릴에서 2번을 채운 뒤 배고파도 못 먹어 사용자가 없앰, 2026-11-08).
        음식이 없으면 (no_food) 누르지 않는다. 먹은 횟수는 기록만 한다. 일일 미션 쪽에서는 음식을 먹지 않는다."""
        slot = self.character["slot"] if self.character else None
        tracked = self.daily is not None and slot is not None
        if time.monotonic() < getattr(self, "_eat_after", 0.0):
            return False  # 방금 먹었거나 못 먹었다 — 한동안 다시 누르지 않는다
        if self.no_food(look=False):
            return False
        name = self.ui.get("food_b")
        if not name or not self.vision.has(name) or not self.exists(name):
            return False
        # 배고픈데 음식이 없으면 B 가 제작 창을 연다 — 화면의 '음식 없음' 표시로 본다 (배고플 때만 보므로 드물다)
        if self.no_food():
            return False
        # 쓰러져 있으면 B 가 먹히지 않는다 — 레이드 전멸 뒤 나가지 못한 채 2분마다 B 와 '먹지 못함' 경고만 남았다
        # (2026-11-23 13:00~13:06). 부활하면 EAT_GAP 뒤 다시 본다
        if self.is_dead():
            self.log.debug("배고프지만 쓰러져 있음 → 먹지 않음")
            self._eat_after = time.monotonic() + EAT_GAP
            return False
        why = "음식 표시"
        mark = self.packets.mark()
        self.key(keys.of(self, "food"))
        # 패킷: 먹으면 아이템 사용 답(내 요청에만 온다)이 온다. 안 오면 못 먹은 것 (어비스 판 안에서 6초마다 3분 넘게 B 만
        # 누른 일 — 2026-10-27). 예전엔 포만감 알림을 기다렸는데 함께하기에선 남이 먹은 것도 온다 (캡처 board1·arbeit1·party-1120).
        # 먹었어도 'B' 표시가 바로 안 사라지므로 먹은 뒤에도 EAT_GAP 동안은 다시 누르지 않는다
        got = self.packets.wait("item.use_ok", 4, after=mark) if self.packets.ok else None
        self._eat_after = time.monotonic() + EAT_GAP
        if self.packets.ok and got is None:
            self.log.warning(f"{why} → B 를 눌렀지만 먹지 못함 (아이템 사용 답 없음) → {EAT_GAP:.0f}초 뒤 다시")
            return False
        n = self.daily.bump(slot, "food") if tracked else 0
        me = self.packets.state.me
        sat = self.packets.wait("char.satiety", 0.5, after=mark, check=lambda v: v.get("actor") in (None, me)) \
            if got is not None else None
        full = f" · 포만감 {sat.vals.get('satiety')}" if sat is not None else ""
        self.log.info(f"{why} → 음식 먹기 (B){f' — 오늘 {n}번째' if tracked else ''}{full}")
        self.sleep(1.5, 2)
        return True

    def to_main(self, tries: int = 10) -> None:
        """ESC 와 팝업 닫기를 반복해서 필드 메인 화면으로 돌아온다. 돌아오면 배고픔도 확인한다."""
        exit_dialog = self.ui["exit_dialog"]
        wait_end = time.monotonic() + 120  # 로딩·연출을 기다리는 건 tries 와 따로 (그 동안은 누르는 게 없다)
        n = 0
        while n < tries:
            if self.at_main():
                self.eat_if_hungry()
                return
            # 타이틀·캐릭터 선택 화면에서 ESC 를 누르면 뒤로 가다가 '게임을 종료하시겠습니까?' 가 뜬다
            if self.packets.at_charselect() or self.exists(self.ui["title_start"]) or self.exists(self.ui["charselect_title"]):
                raise StepTimeout("게임 밖(타이틀/캐릭터 선택) 화면이라 메인으로 돌아갈 수 없음")
            waiting = time.monotonic() < wait_end
            if waiting and self.map_loading():  # 패킷: 맵을 옮기는 중 — ESC 를 누르지 않고 기다린다
                self.wait_loaded(min(self.cfg["timing"]["loading"], wait_end - time.monotonic()))
                continue
            # 출석 대사·대화·연출·퀘스트 완료 '확인'·화면 터치는 점검자가 (상황 판단을 태스크마다 따로 두지 않는다).
            # 연출은 스스로 끝나길 기다리되, 120초가 넘으면 넘기기를 누른다
            from . import monitor
            seen = monitor.of(self).check(monitor.Ctx("to_main"), guard=False)
            if seen.done == monitor.Did.SCENE and not waiting and (hit := self.skip_button()):
                self.click(hit[1])
                n += 1
                continue
            if seen.done:
                n += seen.done not in monitor.WAITS or not waiting  # 기다림도 120초 뒤엔 횟수에 넣는다
                self.sleep(0.6, 1.0)
                continue
            n += 1
            if self.vision.has(exit_dialog) and self.exists(exit_dialog):
                self.key("esc")  # '취소' (ESC 배지) — 단축키로
                continue
            if self.exists(self.ui["menu_quit"]):  # 메뉴(ESC)가 열려 있음 → ESC 로 닫고 애니메이션 대기
                self.key("esc")
                self.sleep(1.2, 1.6)
                continue
            # 템플릿이 안 맞는 퀘스트 완료 창 — ESC 로는 안 닫혀 캐릭터 바꾸기 등이 멈췄다 (2026-10-24 사용자) → 글자로도
            if monitor.of(self).check(monitor.Ctx("to_main"), guard=False, ocr=True).done:
                continue
            if self.just_arrived():
                # 맵에 막 들어와 HUD 가 아직 안 보일 수 있다 — 여기서 ESC 를 누르면 닫을 창이 없어 ESC 메뉴가 열린다
                # (사냥터 입장 직후 검은 구멍으로 가려다 메뉴를 열고 닫느라 20초씩 썼다, 2026-11-12). 횟수는 센다
                self.sleep(0.8, 1.2)
                continue
            self.key("esc")
            self.sleep(0.8, 1.3)
        if not self.at_main():
            # 화면을 남긴다 — 어비스 수리 가던 길에 이것만 남고 무슨 화면이었는지 몰랐다 (2026-10-28 다른 PC 로그)
            raise StepTimeout(f"메인 화면으로 돌아오지 못함 → {self.snapshot('to_main').name}")

    def to_charselect(self) -> None:
        """메인 화면 → 메뉴 → 게임 종료 → '캐릭터 선택 화면으로'."""
        self.to_main()
        self.menu_to_charselect(tidy=True)

    def menu_to_charselect(self, tidy: bool = False) -> None:
        """ESC 메뉴 → 게임 종료 → '캐릭터 선택 화면으로'. 메인 화면을 거치지 않는다 — 콘텐츠에서 못 나온 채(처음 보는 창·
        쓰러짐)에도 메뉴만 열리면 나간다 (exits.leave_instance 의 안전장치). tidy: ESC 로 메뉴가 안 열리면 가린 창을 닫고
        메인 화면으로 돌아가 다시 (to_charselect)."""
        ui = self.ui
        # 음식 먹는 동작 직후 등에는 ESC 가 무시되기도 하므로 메뉴가 열릴 때까지 몇 번 시도한다
        for i in range(3):
            self.key("esc")
            try:
                self.wait(ui["menu_quit"], timeout=5)
                self.close_event_popup()  # 메뉴 위에 뜬 이벤트 안내 창이 '게임 종료' 클릭을 먹는다
                break
            except StepTimeout:
                if i == 2:
                    raise
                if tidy:
                    # 메인 HUD 가 보이는 채로 뜬 퀘스트 완료 창이 ESC 를 먹는다 (2026-10-24 어비스 3판 뒤 캐릭터 바꾸기)
                    self.clear_blockers(ocr=True)
                    self.to_main()
        from .tasks import press
        dialog = ui["dialog_to_charselect"]

        def reopen():  # 메뉴가 닫혔으면 다시 연다
            if self.close_event_popup():
                return
            if not self.exists(ui["menu_quit"]) and not self.exists(dialog):
                self.key("esc")
                self.sleep(1.0, 1.3)
        # '게임 종료' 를 눌렀는데 창이 안 뜨면 다시 누른다 — 한 번 누르고 창만 기다리다 실패했다 (판정 점검 2026-11-16)
        press.until(self, lambda: self.click(ui["menu_quit"]), lambda: press.poll(self, lambda: self.exists(dialog), 6),
                    "게임 종료", again=reopen, shot="menu_quit")
        # 창이 뜨는 애니메이션 중에 클릭하면 아래 '시작 화면으로'가 눌릴 수 있어 단축키(Space)를 쓴다
        self.sleep(0.8, 1.2)
        press.until(self, lambda: self.key("space"), lambda: press.poll(self, lambda: not self.exists(dialog), 4),
                    "캐릭터 선택 화면으로", shot="to_charselect")
        errors = [n for n in ui.get("login_errors", []) if self.vision.has(n)]
        m = self.wait_any([ui["charselect_title"], ui["title_start"], *errors], timeout=60)
        if m.name in errors:  # login.run 이 확인을 누르고 쉬었다가 다시 시도한다
            raise StepTimeout(f"접속 오류 창 ({m.name})")
        if m.name == ui["title_start"]:
            self.log.warning("캐릭터 선택 대신 타이틀로 나감 → 게임 시작")
            self.key("space")  # 타이틀 '게임 시작' (Space 배지)
            self.wait(ui["charselect_title"], timeout=60)
        self.state.available(refresh=True)

    def dump_box(self, tag: str) -> str:
        """블랙박스(직전 30초 화면·누른 것·패킷)를 스크린샷 폴더에 남기고 폴더 이름을 돌려준다 (못 남기면 "")."""
        return self.session.dump_box(tag, behind=bool(self.background))

    def snapshot(self, tag: str) -> Path:
        """지금 화면을 스크린샷 폴더에 (뒤에서 도는 중이면 게임 창만)."""
        return self.session.snapshot(tag, behind=bool(self.background))
