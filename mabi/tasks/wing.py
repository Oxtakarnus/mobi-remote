"""날개 매크로 — 일반·심층 던전을 게임의 '자동 재도전' 으로 되풀이하게 들어가는 것까지 (2026-12-20 사용자).

임무 화면 위 소탕 칸의 '선택됨' 을 눌러 끄면 (은동전·공물을 안 쓴다 — 일반 던전은 더블 루팅도 같이 꺼진다) 입장하기
왼쪽에 '자동 재도전' 스위치가 나온다. 켜면 입장 버튼이 '(날개 3) 입장하기' 가 되고, 들어가면 게임이 정령의 날개로 판을
되풀이한다. 리모콘은 들어가 진행 중이 된 것까지 보고 끝낸다 (그 뒤 반복은 게임 몫).
캐릭터 고르기·접속·화면 설정은 어비스·레이드 반복과 같은 틀(repeat.Repeat)을 쓴다.

설정 [wing] (카드가 채운다): dungeon · difficulty(최고 / 일반 / 어려움 / 매우 어려움 / 심층 — 심층은 심층 던전 탭) · floor · zone · slot.
"""
from .. import gamedata as gd
from ..bot import Bot
from ..exceptions import CannotProceed, Locked, NotSeen, StepTimeout
from ..place import DUNGEON, place
from . import exits
from .dungeon import DIFFICULTIES, HIGHEST, entry_lock, select_zone
from .repeat import Repeat
from .space import wait_dungeon
from .ui_text import has_word, read_button
from .worldmap import go_to_place

DEEP = "심층"  # 난이도 칸의 심층 던전 (일반 심층 — 고난도 '매우 어려움' 이 열린 던전도 '어려움' 으로, dungeon.deep_plain)
CHOICES = [HIGHEST, *DIFFICULTIES, DEEP]  # 카드 난이도 칸
SWITCH_DX = 88  # '자동 재도전' 글자 가운데 → 왼쪽 스위치 가운데 (1920 기준, 2026-12-20 서리 계곡·페론 고분 심층 실측)


def _texts(bot: Bot, key: str, frame=None):
    from ..ocr import find_texts
    return find_texts(bot.frame() if frame is None else frame, gd.region(key))


def _same(a: str, b: str) -> bool:
    from ..ocr import nospace
    return nospace(a) == nospace(b)


def open_window(bot: Bot, dungeon: str, deep: bool) -> None:
    """지도로 던전 입구까지 가서 던전 창을 열고 고른 탭(던전 / 심층 던전)으로."""
    ui = bot.ui
    m = go_to_place(bot, dungeon, arrive=[ui["dungeon_tab_normal"], ui["dungeon_tab_deep"]],
                    timeout=bot.cfg["silver"]["travel_timeout"])
    bot.sleep(1, 1.5)
    if deep and m.name != ui["dungeon_tab_deep"]:
        # '심층 던전' 탭 (선택 안 된 것) — 글자로 누른다. 탭이 없으면 그 던전엔 심층 던전이 없다
        hit = next(((x, y) for t, x, y in _texts(bot, "dungeon_tabs") if _same(t, gd.text("deep_tab"))), None)
        if hit is None:
            raise CannotProceed(f"'{dungeon}' 던전 창에 심층 던전 탭이 없음 → {bot.snapshot('wing_tab').name}")
        bot.click(hit)
        bot.wait(ui["dungeon_tab_deep"], timeout=5)
        bot.sleep(0.8, 1.2)
    elif not deep and m.name == ui["dungeon_tab_deep"]:
        bot.click(ui["dungeon_tab_normal_off"], timeout=5)
        bot.wait(ui["dungeon_tab_normal"], timeout=5)
        bot.sleep(0.8, 1.2)


def open_mission(bot: Bot) -> None:
    """던전 창에서 Space('…구역 진입') → 임무 화면."""
    ui = bot.ui
    bot.key("space")
    bot.wait_any([ui["dungeon_mission_enter"], ui["dungeon_mission_enter_deep"], ui["dungeon_mission_enter_silver"],
                  ui["dungeon_retry_enter"]], timeout=15)
    bot.sleep(0.8, 1.2)


def sweep_off(bot: Bot) -> None:
    """소탕 칸이 '선택됨' 이면 눌러 끈다 (이미 '도전' 이면 그대로). 끄면 은동전·공물을 안 쓴다."""
    for _ in range(3):
        hits = _texts(bot, "mission_sweep")
        on = next(((x, y) for t, x, y in hits if _same(t, gd.text("double_loot_selected"))), None)
        if on is None:
            if any(_same(t, gd.text("double_loot_on")) for t, _, _ in hits):
                return
            raise NotSeen(f"소탕 칸 버튼을 못 읽음 ({[t for t, _, _ in hits]}) → {bot.snapshot('wing_sweep').name}")
        bot.click(on)
        bot.sleep(0.8, 1.2)
    raise NotSeen(f"소탕 칸을 눌러도 '선택됨' 그대로 → {bot.snapshot('wing_sweep').name}")


def retry_switch(bot: Bot, frame=None) -> tuple[tuple[int, int], bool] | None:
    """'자동 재도전' 스위치 (자리, 켜짐). 소탕을 켠 임무 화면엔 없다 → None. 켜지면 초록, 꺼지면 회색."""
    frame = bot.frame() if frame is None else frame
    hit = next(((x, y) for t, x, y in _texts(bot, "mission_bottom", frame) if _same(t, gd.text("auto_retry"))), None)
    if hit is None:
        return None
    x, y = hit[0] - SWITCH_DX, hit[1]
    b, g, r = frame[y - 10:y + 10, x - 10:x + 10].reshape(-1, 3).mean(0)
    return (x, y), bool(g > r + 30 and g > b + 15)


def retry_on(bot: Bot) -> None:
    """'자동 재도전' 을 켠다 (게임이 지난번 것을 기억해 이미 켜져 있기도 하다)."""
    for _ in range(3):
        sw = None
        for _ in range(3):  # 소탕을 끈 뒤 아래 줄이 바뀌는 동안
            if (sw := retry_switch(bot)) is not None:
                break
            bot.sleep(0.5, 0.7)
        if sw is None:
            raise NotSeen(f"'자동 재도전' 이 안 보임 → {bot.snapshot('wing_retry').name}")
        xy, on = sw
        if on:
            return
        bot.click(xy)
        bot.sleep(0.6, 0.9)
    raise NotSeen(f"'자동 재도전' 을 눌러도 안 켜짐 → {bot.snapshot('wing_retry').name}")


class WingStart(Repeat):
    KIND = "wing"
    TITLE = "날개 매크로"

    def target(self) -> str:
        a = self.a
        return f"{a.get('dungeon')} {a.get('difficulty') or HIGHEST} {a.get('floor')}-{a.get('zone')}"

    def where(self) -> str:
        return place(self.bot).kind or ""

    def setup(self) -> None:
        pass

    def leave_for_switch(self, at: str) -> None:
        exits.leave_instance(self.bot)  # 다른 캐릭터로 바꾸기 전에 던전 안(지난 매크로 등)이면 나온다

    def loop(self, at: str) -> None:
        bot, a = self.bot, self.a
        diff, floor, zone = a.get("difficulty") or HIGHEST, int(a["floor"]), int(a["zone"])
        deep = diff == DEEP
        if diff not in CHOICES:
            raise CannotProceed(f"알 수 없는 난이도 '{diff}' ({' / '.join(CHOICES)})")
        exits.leave_instance(bot)  # 이 캐릭터가 이미 던전 안(지난 매크로)이면 나와서 다시 들어간다
        bot.to_main()
        below = None
        while True:
            self.emit(stage="entry")
            open_window(bot, a["dungeon"], deep)
            chosen = select_zone(bot, diff, floor, zone, below=below, deep=deep)
            open_mission(bot)
            lock = entry_lock(bot)
            if not lock:
                break
            # 구역 표시는 있는데 임무 화면이 잠겼다고 한다 — 최고 난이도면 한 단계 낮춰 다시 (silver.dungeon_once 와 같다)
            if diff != HIGHEST or chosen in ("", DIFFICULTIES[0]):
                raise Locked(f"미해금 — {lock}")
            bot.log.info(f"'{chosen}' {floor}층 {zone}구역은 아직 못 돎 ({lock}) → 한 단계 낮춰 다시")
            below = chosen
            bot.to_main()
        sweep_off(bot)
        retry_on(bot)
        price, win, ko = read_button(bot.frame(), gd.region("wing_enter"))
        if not price or not has_word(gd.text("dungeon_enter"), win, ko):
            raise NotSeen(f"날개 입장 버튼을 못 읽음 '{win}' / '{ko}' → {bot.snapshot('wing_enter').name}")
        bot.log.info(f"날개 매크로 입장: {self.target()} ({chosen or ('심층' if deep else '창에 열린 난이도')}) — 날개 {price}")
        bot.step("wing_enter", "날개 매크로 입장")
        bot.key("space")
        state = wait_dungeon(bot, lambda s: s == "InProgress", bot.cfg["timing"]["loading"], interval=2)
        if state == "" or (state is None and place(bot).kind != DUNGEON):
            raise StepTimeout(f"날개 매크로 입장 확인 실패 → {bot.snapshot('wing_in').name}")
        self.stat["clears"] = 1  # 시작함 (카드 진행 줄)
        self.emit(stage="play", clears=1)
        bot.log.info("날개 매크로 시작됨 — 이후 반복은 게임이 한다")


def repeat(bot: Bot, cfg: dict, runs: int = 0, minutes: float = 0, on_event=lambda e: None,
           character: dict | None = None, loot=None, iface=None) -> dict:
    """[wing] 설정대로 고른 캐릭터로 날개 매크로를 건다 (runs·minutes 는 쓰지 않는다 — 반복 틀과 모양을 맞춘 것)."""
    return WingStart(bot, cfg, runs, minutes, on_event, character, loot, iface).run()
