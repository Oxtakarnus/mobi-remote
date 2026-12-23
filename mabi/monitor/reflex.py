"""반사 — 언제 어디서 뜰지 모르지만 뜨면 늘 같은 것을 하는 동작을 한곳에서 (사용자 2026-12-23).

작업(요일 던전·아르바이트 …)은 자기 일의 결과만 본다 — 던전이 있나, 가기를 시작했나, 들어갔나, 깼나.
그 사이에 따라오는 것(빠른 이동 등)은 작업이 '이쯤 뜰 테니 누를 준비' 를 하지 않고, 반사가 신호를 보면 바로 한다.
예전엔 이동마다 작업이 bot.fast_travel() 을 불렀고, 하나를 빠뜨리면(검은 구멍 이동 — 자기 루프를 따로 돈다)
걸어서 갔다 (2026-12-22 사용자: 검은 구멍만 따로 돌리니 빠른 이동을 안 함).

Bot 기본 동작(check_stop — sleep·frame·wait_packet 이 늘 거친다)이 0.1초마다 tick 을 부른다. 별도 스레드가 누르지
않는다 — 작업의 입력 사이(기다리는 때)에만 끼므로 작업이 누르는 중간에 엉뚱한 키가 섞이지 않는다
(예전 끼어들기 monitor.interrupts 를 정할 때와 같은 까닭 — 2026-10-27). 반사 하나는 Reflex 를 이어 만들고 make() 목록에 넣는다:
  due(bot)  지금 할 때인가 — 0.1초마다 불리므로 가볍게 (패킷 상태·시각만, 화면·CLI 는 드물게)
  run(bot)  한다
작업이 반사를 막아야 하는 구간은 처리 코드 대신 bot.reflex_off(이름) 으로 알린다.
"""
import time

from . import interrupts
from .. import place


class Reflex:
    name = ""

    def due(self, bot) -> bool:
        raise NotImplementedError

    def run(self, bot) -> None:
        raise NotImplementedError


class Interrupt(Reflex):
    """끼어들기 — NPC 가 말을 걺·출석 (monitor.interrupts). 패킷 신호가 있으면 정한 때에만 화면을 보고, 떠 있으면 하던 일을
    멈추고 넘긴다. 넘겼으면 Bot.interrupt_n 을 늘린다 (Monitor.act · press.until 이 막혔던 시도를 다시 한다).
    뒤에서 도는 중(어비스 반복)은 클릭이 게임을 앞으로 가져오므로 하지 않는다 — 거기선 태스크의 점검자가 본다."""
    name = "interrupt"

    def __init__(self):
        self.watch = interrupts.Watch()
        self.what: str | None = None

    def due(self, bot) -> bool:
        if not bot.packets.ok:
            return False
        what = self.watch.due(bot)  # 패킷 상태와 시각만 본다 — 0.1초마다 불려도 가볍다
        if not what or bot.interrupt_held(what) or bot.behind() or not bot.window.find():  # 창이 없으면(꺼짐) 볼 화면이 없다
            return False
        self.what = what
        return True

    def run(self, bot) -> None:
        t0 = time.monotonic()
        try:
            if interrupts.handle(bot, self.what):
                bot.interrupt_n += 1
        finally:
            bot.interrupt_spent += time.monotonic() - t0


# 클리어 화면 — 화면을 보는 간격 · 글자로도 보는 간격 · 보지 않고 빈 곳을 누르는 간격 (처음 BLIND_FIRST 번은 짧게) (초)
TOUCH_LOOK = 1.0
TOUCH_OCR = 3.0
BLIND_FIRST, BLIND_GAP, BLIND_LATER = 3, 2.5, 10.0


class ClearTouch(Reflex):
    """클리어 화면 넘기기 — 던전·사냥터를 클리어했다는 패킷(그 화면이 뜨는 까닭)이 오면, 보상 화면(나가기·다시 하기)이 뜰
    때까지 TOUCH_LOOK 초마다 화면을 보고 '화면을 터치해 주세요' 가 보이면 Space. 반투명 글자라 그림으로 잘 안 잡혀 TOUCH_OCR 초마다
    글자로도 보고, 처음 BLIND_FIRST 번은 BLIND_GAP 초, 그 뒤엔 BLIND_LATER 초마다 보지 않고 빈 곳을 누른다 (clear.tap_blank —
    메인 화면의 Space 는 자동 전투다). 던전은 터치 → 보상 상자 연출 → 보상 메뉴 순이라 연출을 본 뒤로는 글자가 보일 때만 (11-04).
    연출·대화 중에는 누르지 않는다. 보상 화면이 보이면 그 클리어엔 손을 뗀다 — 무엇을 누를지(다시 하기·나가기)는 작업 몫.
    클리어 기록·판 세기도 작업이 한다 (clear.cleared_now). 패킷이 없으면 하지 않는다 — 작업(clear._clear_show)이 예전처럼 누른다."""
    name = "clear_touch"

    def __init__(self):
        self.kind = None
        self._reset()

    def _reset(self):
        self.looked = self.ocr_at = self.touched = 0.0
        self.blind, self.scened, self.done = 0, False, False

    def due(self, bot) -> bool:
        p = bot.packets
        if not p.ok:
            return False
        from ..tasks.clear import touch_kind
        kind = touch_kind(p.state)  # 일반 던전·사냥터만 (clear.TOUCH_MAPS)
        if kind != self.kind:
            self.kind = kind
            self._reset()
        if not kind or self.done:
            return False
        if p.state.cutscene:
            self.scened = True
            return False
        if p.state.in_dialogue or time.monotonic() - self.looked < TOUCH_LOOK:
            return False
        return bool(bot.window.find())

    def run(self, bot) -> None:
        from ..monitor.detect import reward_button
        from ..tasks.clear import tap_blank, touch_prompt, touch_prompt_visible
        now = self.looked = time.monotonic()
        frame = bot.frame()
        if reward_button(bot, frame):
            self.done = True  # 보상 화면 — 작업 몫
            return
        seen = touch_prompt(bot, frame, ocr=False)
        if not seen and now - self.ocr_at >= TOUCH_OCR:
            self.ocr_at = now
            seen = touch_prompt_visible(bot, frame)
        if seen:
            self.touched = now
            bot.key("space")
            bot.log.info("클리어 화면 넘김 (화면 터치)")
            return
        if self.kind == "dungeon" and self.scened:
            return
        if now - self.touched >= (BLIND_GAP if self.blind < BLIND_FIRST else BLIND_LATER):
            self.touched = now
            self.blind += 1
            tap_blank(bot)


# 자동 이동이 시작된 뒤 T 를 누르기까지 (초) — 시작 신호와 같은 때 누르면 먹지 않을 수 있어 예전부터 0.5초 두었다
FAST_AFTER = 0.5
# 패킷을 못 쓸 때 CLI 로 자동 이동을 보는 간격 (초)
CLI_EVERY = 3.0


class FastTravel(Reflex):
    """빠른 이동(T) — 자동 이동 중이고 게임이 빠른 이동이 된다고 알리면 그 이동에 한 번 누른다 (Bot.fast_travel).
    이동마다 한 번: 패킷은 자동 이동 시작 시각(changed_at['travel'])으로 이동을 가른다. 패킷을 못 쓰면 CLI 로 CLI_EVERY 마다
    보고, 이동이 끝난 것을 볼 때까지 다시 누르지 않는다."""
    name = "fast_travel"

    def __init__(self):
        self.done_trip: float | None = None  # 눌러 본 이동 (패킷 — 시작 시각)
        self.cli_done = False                # 패킷이 없을 때 — 이번 이동에 눌러 봄
        self.cli_looked = 0.0

    def due(self, bot) -> bool:
        p = bot.packets
        if p.ok and p.state.traveling is not None:
            s = p.state
            trip = s.changed_at.get("travel")
            return bool(s.traveling and s.fast_travel_ok and trip is not None and trip != self.done_trip
                        and time.monotonic() - trip >= FAST_AFTER)
        now = time.monotonic()
        if now - self.cli_looked < CLI_EVERY or not bot.window.find():
            return False
        self.cli_looked = now
        act = bot.activity(max_age=CLI_EVERY)
        if not act:
            return False
        if not bot.auto_traveling(act):
            self.cli_done = False
            return False
        return not self.cli_done and bot.fast_travel_ok(act)

    def run(self, bot) -> None:
        p = bot.packets
        if p.ok and p.state.traveling is not None:
            self.done_trip = p.state.changed_at.get("travel")
        else:
            self.cli_done = True
        bot.fast_travel()


# 반사가 연출을 넘기지 않는 맵 — 콘텐츠 안(던전·어비스·레이드·드릴·검은 구멍·뱅가드)·사냥터·필드 보스. 판 안 연출은
# 콘텐츠마다 규칙이 달라 그 작업이 정한다 (던전·어비스는 기다림, '연출은 항상 스킵' 은 Repeat, 보스 등장은 spear,
# 드릴 입장은 drill, 필드 보스 입장은 field_boss)
SCENE_KEEP = (place.FIELD, place.FIELD_BOSS)
SCENE_LOOK = 0.5    # 연출 중 화면을 보는 간격 (초)
SCENE_FIND = 15.0   # 연출이 시작된 뒤 버튼을 찾아보는 상한 (초) — 버튼이 늦게 뜰 때가 있다 (scenes.FIND)
SCENE_CLICKS = 3
SCENE_DELAY = 0.5


class Scene(Reflex):
    """연출 넘기기 — 콘텐츠 밖에서 연출(패킷 cutscene.play)이 이어지는 동안 SCENE_LOOK 초마다 화면을 한 번 보고, '장면 넘기기'
    버튼이 보이면 누른다 (SCENE_CLICKS 번까지, 연출이 시작된 뒤 SCENE_FIND 초까지). 버튼 자리를 짐작해 누르지는 않는다 —
    그 자리는 평소 화면에선 미니맵이다 (판 안에서 짐작까지 하는 것은 scenes.SceneSkip). 한 번에 붙잡지 않아 작업이 멈추지 않는다.
    맵을 모르면(패킷이 아직 모름) 밖으로 본다 — 예전에도 기본은 넘기기였다.
    누르지 않을 때: Bot.may_skip_scene 이 아니면 (scene_skip 꺼짐·reflex_off("scene")·뒤에서 도는 중)."""
    name = "scene"

    def __init__(self):
        self.scene = None   # 지금 보는 연출 (시작 시각)
        self.clicks = 0
        self.looked = 0.0

    def due(self, bot) -> bool:
        p = bot.packets
        if not p.ok:
            return False
        s = p.state
        start = s.changed_at.get("cutscene")
        if not s.cutscene or start is None:
            return False
        if start != self.scene:
            self.scene, self.clicks, self.looked = start, 0, 0.0
        now = time.monotonic()
        if self.clicks >= SCENE_CLICKS or now - start > SCENE_FIND or now - self.looked < SCENE_LOOK:
            return False
        kind = s.channel_type
        if place.is_instance(kind) or kind in SCENE_KEEP:
            return False
        return bot.may_skip_scene() and bool(bot.window.find())

    def run(self, bot) -> None:
        self.looked = time.monotonic()
        hit = bot.skip_button()
        if not hit or hit[0] != "scene":
            return
        if not self.clicks:
            bot.sleep(SCENE_DELAY)  # 막 뜬 버튼은 눌러도 안 먹을 때가 있다 (scenes.DELAY)
            if not bot.packets.state.cutscene:
                return
        self.clicks += 1
        bot.click(hit[1])
        bot.log.info(f"연출 넘김 ({self.clicks}번째 누름)")


def make() -> list[Reflex]:
    """Bot 하나에 붙는 반사들 (반사마다 그 Bot 에서 기억하는 것이 있어 새로 만든다). 화면을 막는 끼어들기가 먼저."""
    return [Interrupt(), Scene(), ClearTouch(), FastTravel()]


def tick(bot, reflexes: list[Reflex], off) -> None:
    """할 때가 된 반사를 한다. off: 지금 꺼 둔 반사 이름들."""
    for r in reflexes:
        if r.name in off:
            continue
        if r.due(bot):
            r.run(bot)
