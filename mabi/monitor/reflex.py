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


def make() -> list[Reflex]:
    """Bot 하나에 붙는 반사들 (반사마다 그 Bot 에서 기억하는 것이 있어 새로 만든다). 화면을 막는 끼어들기가 먼저."""
    return [Interrupt(), FastTravel()]


def tick(bot, reflexes: list[Reflex], off) -> None:
    """할 때가 된 반사를 한다. off: 지금 꺼 둔 반사 이름들."""
    for r in reflexes:
        if r.name in off:
            continue
        if r.due(bot):
            r.run(bot)
