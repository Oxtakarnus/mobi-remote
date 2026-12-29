"""던전·사냥터 한 판 — 단계 고르기·입장(더블 루팅 확인) → 진행 → 클리어 뒤(clear.after_clear). 개별 숙제 태스크가 조합해서 쓴다.

던전 진행 상태는 CLI get_activity 의 Dungeon.State 로 판단한다.
  NotInDungeon → (입장) InProgress → Cleared → (보상 화면에서 나가기) NotInDungeon
입장하면 자동 전투가 저절로 켜진다 (던전, 사냥터, 검은 구멍 모두).
우하단 ASSIST(H)는 자동 스킬 사용 여부라 켜져 있어야 하므로 절대 누르지 않는다. 클리어 후 화면 흐름:
  '화면을 터치해 주세요' → 보상 연출('장면 넘기기') → 보상 화면(추가 루팅 Space / 나가기 ESC)
  → (아르바이트로 들어온 경우) '퀘스트 클리어' 확인 → 필드
추가 루팅은 요일 던전에만 있다 (다른 던전, 심층 던전, 사냥터에는 없음).
"""
import time

from .. import gamedata as gd, situation
from ..bot import Bot
from ..exceptions import CannotProceed, Locked, StepTimeout
from ..game_state import FIELD_CLEARED, FIELD_RUNNING
from ..place import FIELD
from .clear import after_clear, cleared_now, touch_prompt
from .fight import watch
from .space import hunt_quest, wait_dungeon
from .steps import wait_until
from .ui_text import has_word, read_button
from .worldmap import go_to_place


def _in_ctx(bot: Bot, what: str):
    from .. import monitor
    return monitor.Ctx(bot.task_id or "dungeon", what, revive=True)


DIFFICULTIES = ("일반", "어려움", "매우 어려움")   # 쉬운 것부터
# 정한 층·구역이 열린 가장 높은 난이도 (사용자 2026-12-20). 설정의 "" 도 이것 — 창은 대개 높은 단계로 열려 뜻이 같다
HIGHEST = "최고"
# 던전 창 탭을 누른 뒤 커서를 치울 자리 — 가운데 캐릭터들 위 (왼쪽 가운데는 단계 카드라 피한다)
TAB_HOVER_OFF = (960, 300)


# 임무 화면 (ui 키) — 단계 '진입' 뒤·'다시 하기' 뒤에 뜨는 것 (일반·심층·은동전·다시 하기)
MISSION_SCREENS = ("dungeon_mission_enter", "dungeon_mission_enter_deep", "dungeon_mission_enter_silver", "dungeon_retry_enter")


def mission_screens(bot: Bot) -> list[str]:
    return [bot.ui[k] for k in MISSION_SCREENS]


def open_window(bot: Bot, dungeon: str, deep: bool, timeout: float) -> None:
    """지도로 던전 입구까지 가서 던전 창을 열고 고른 탭(던전 / 심층 던전)으로. 심층 던전이 있는 던전(피오드·룬다 제외)은
    창이 '심층 던전' 탭으로 열린다 — 일반 던전을 돌 땐 반드시 '던전' 탭으로 바꾼다 (구역 확인·입장 가격 확인으로 한 번 더 막는다).
    '심층 던전' 탭은 글자로 누른다. 탭이 없으면 그 던전엔 심층 던전이 없다."""
    from ..ocr import find_texts, nospace
    ui = bot.ui
    m = go_to_place(bot, dungeon, arrive=[ui["dungeon_tab_normal"], ui["dungeon_tab_deep"]], timeout=timeout)
    bot.sleep(1, 1.5)
    # 탭은 창이 다 뜬 뒤 다시 본다 — 창이 떠오르는 중간 그림에선 심층 탭 창도 '던전' 탭 켜짐에 맞는다
    # (2026-12-29 날개 매크로: 심층 탭으로 열렸는데 '던전' 으로 보고 심층 탭을 누름). 못 알아보면 도착 때 본 것
    tab = situation.dungeon_tab(bot)
    on_deep = tab == "deep" if tab else m.name == ui["dungeon_tab_deep"]
    if deep and not on_deep:
        want = nospace(gd.text("deep_tab"))
        hit = next(((x, y) for t, x, y in find_texts(bot.frame(), gd.region("dungeon_tabs")) if nospace(t) == want), None)
        if hit is None:
            raise CannotProceed(f"'{dungeon}' 던전 창에 심층 던전 탭이 없음 → {bot.snapshot('dungeon_tab').name}")
        bot.click(hit)
        bot.hover_off(*TAB_HOVER_OFF)   # 탭 위에 커서가 남으면 커진 탭이 템플릿에 안 맞는다
        bot.wait(ui["dungeon_tab_deep"], timeout=5)
        bot.sleep(0.8, 1.2)
    elif not deep and on_deep:
        bot.click(ui["dungeon_tab_normal_off"], timeout=5)
        bot.hover_off(*TAB_HOVER_OFF)
        bot.wait(ui["dungeon_tab_normal"], timeout=5)
        bot.sleep(0.8, 1.2)


def open_mission(bot: Bot, press: bool = True) -> None:
    """던전 창에서 단계 '진입'(Space) → 임무 화면이 뜰 때까지. press=False 면 이미 눌렀다 (보상 화면의 '다시 하기').
    점검자가 막는 화면을 먼저 정리한다. 다시 누르지는 않는다 — 임무 화면이 늦게 뜬 것이면 두 번째 Space 가 가격 확인 없이
    '입장하기' 가 된다."""
    missions = mission_screens(bot)
    if press:
        from .. import monitor
        ctx = monitor.Ctx(bot.task_id or "dungeon", "던전 단계 진입", keep_dungeon_window=True)
        if not monitor.of(bot).act(ctx, "단계 진입", lambda: bot.key("space"),
                                   lambda: any(bot.exists(n) for n in missions), within=15, tries=1):
            raise StepTimeout(f"던전 창에서 진입했는데 임무 화면이 안 뜸 → {bot.snapshot('dungeon_mission').name}")
    bot.wait_any(missions, timeout=15)
    bot.sleep(0.8, 1.2)


def select_unlocked(bot: Bot, dungeon: str, difficulty: str, floor: int, zone: int, deep: bool, timeout: float) -> str:
    """던전 창 열기 → 난이도·층·구역 → 임무 화면까지 가서 이 캐릭터가 들어갈 수 있나 본다. 고른 난이도를 돌려준다.
    구역 표시는 있는데 임무 화면이 잠겼다고 하면 (입장 전이라 비용은 그대로) 최고 난이도로 돌 땐 한 단계 낮춰 다시 —
    임무 화면에서 던전 창으로 돌아가는 길은 확인 전이라 나와서 지도로 다시 연다. 정한 난이도·가장 쉬운 것이면 Locked."""
    highest = difficulty in ("", HIGHEST)
    below = None
    while True:
        open_window(bot, dungeon, deep, timeout)
        chosen = select_zone(bot, difficulty, floor, zone, below=below, deep=deep)
        open_mission(bot)
        lock = entry_lock(bot)
        if not lock:
            return chosen
        if not highest or chosen in ("", DIFFICULTIES[0]):
            raise Locked(f"미해금 — {lock}")
        bot.log.info(f"'{chosen}' {floor}층 {zone}구역은 아직 못 돎 ({lock}) → 한 단계 낮춰 다시")
        below = chosen
        bot.to_main()


def difficulty_buttons(bot: Bot) -> list[tuple[str, tuple[int, int]]]:
    """일반 던전 창 위쪽에 보이는 난이도 버튼 (이름, 자리), 어려운 것부터. '어려움' 은 '매우 어려움' 안에도 있어 글자가
    똑같은 칸만 본다. 안 고른 버튼은 회색이라 잠긴 것처럼 보이지만 눌린다."""
    from ..ocr import find_texts, nospace
    found: dict[str, tuple[int, int]] = {}
    for t, x, y in find_texts(bot.frame(), gd.region("dungeon_difficulty")):
        name = next((d for d in DIFFICULTIES if nospace(d) == nospace(t)), None)
        if name and name not in found:
            found[name] = (x, y)
    return [(d, found[d]) for d in reversed(DIFFICULTIES) if d in found]


def pick_difficulty(bot: Bot, difficulty: str) -> None:
    """정한 난이도 버튼을 누른다. 버튼이 없으면 그 던전에 그 난이도가 아직 없는 것 (서리 계곡은 어려움까지 — 2026-12-18)
    → Locked. 잠겼는지는 구역 표시와 임무 화면(entry_lock)에서 안다."""
    if difficulty not in DIFFICULTIES:
        raise CannotProceed(f"알 수 없는 난이도 '{difficulty}' ({' / '.join(DIFFICULTIES)} / {HIGHEST})")
    buttons = difficulty_buttons(bot)
    hit = next((xy for name, xy in buttons if name == difficulty), None)
    if hit is None:
        raise Locked(f"난이도 '{difficulty}' 버튼이 없음 (보이는 것 {[n for n, _ in buttons]}) "
                     f"→ {bot.snapshot('difficulty').name}")
    bot.click(hit)
    bot.sleep(0.8, 1.2)


def entry_lock(bot: Bot) -> str | None:
    """임무 화면(던전·사냥터 같음)에서 이 캐릭터가 아직 못 도는 난이도·구역인가 — 그 까닭 글자, 아니면 None.
    던전: 입장 버튼 위 빨간 말풍선 '매우 어려움 1층 2구역을 클리어해야 입장할 수 있습니다.' (두 줄로 나뉘기도 한다)
    사냥터: 임무 목록 자리 '지금은 진행할 수 있는 임무가 없습니다.' — 입장 버튼에 가격이 없다 (들어가도 전리품 없음)."""
    from ..ocr import find_texts, nospace
    frame = bot.frame()
    for key in ("entry_locked", "field_no_mission"):
        texts = [t for t, _, _ in sorted(find_texts(frame, gd.region(key)), key=lambda h: (h[2], h[1]))]
        if nospace(gd.text(key)) in nospace("".join(texts)):
            return " ".join(texts)
    return None


def select_zone(bot: Bot, difficulty: str, floor: int, zone: int, below: str | None = None, deep: bool = False) -> str:
    """일반 던전 창에서 난이도와 층-구역을 고르고, 진입 버튼 글자로 확인한다. 고른 난이도를 돌려준다.
    difficulty 가 최고("" 도 같음)면 보이는 난이도를 어려운 것부터 눌러 그 구역 표시가 있는 첫 난이도 — below 가 있으면
    그보다 낮은 것만 (임무 화면에서 잠겼다고 나와 한 단계 낮춰 다시 할 때). 난이도 버튼을 못 읽으면 창에 열린 그대로 ("").
    그 난이도 버튼이나 구역 표시가 없으면 (이 캐릭터가 아직 못 도는 곳) Locked. deep: 심층 던전 탭 (구역 이름 D1-3 —
    같은 구역 그림이 맞는다, 진입 버튼은 '심층 2층 3구역 진입') — 일반 심층(deep_plain)으로 두고 "" 를 돌려준다."""
    if deep:
        deep_plain(bot)
        _pick_zone(bot, floor, zone, bot.find(f"zone_{floor}-{zone}"), deep)
        return ""
    if difficulty in ("", HIGHEST):
        return _select_highest(bot, floor, zone, below, deep)
    pick_difficulty(bot, difficulty)
    _pick_zone(bot, floor, zone, bot.find(f"zone_{floor}-{zone}"), deep)
    return difficulty


def deep_very_hard(bot: Bot) -> bool:
    """심층 던전 창이 '매우 어려움'(그 주 고난도 심층 — 공물 퀘스트가 가는 곳)으로 선택돼 있나. 공물 숙제와 같은 그림."""
    return bot.exists(bot.ui["dungeon_deep_veryhard"])


def deep_plain(bot: Bot) -> None:
    """심층 던전 탭을 일반 심층('어려움')으로 둔다. 심층 탭은 대개 난이도가 하나지만, 그 주 고난도 심층이 열린 던전은
    '어려움'·'매우 어려움' 버튼이 나오고 창이 '매우 어려움' 으로 열린다 (2026-12-21 페론 고분 D2-1). 리모콘의 심층은
    일반 심층이다 (사용자 2026-12-23) — 매우 어려움이면 '어려움' 을 누르고, 그래도 매우 어려움이면 멈춘다."""
    if not deep_very_hard(bot):
        return
    hit = next((xy for name, xy in difficulty_buttons(bot) if name == DIFFICULTIES[1]), None)
    if hit is None:
        raise CannotProceed(f"심층 던전 창이 '매우 어려움' 인데 '어려움' 버튼이 안 보임 → {bot.snapshot('deep_plain').name}")
    bot.log.info("심층 던전 창이 '매우 어려움'(고난도 심층)으로 열림 → '어려움' 으로 바꿈")
    bot.click(hit)
    bot.sleep(0.8, 1.2)
    if deep_very_hard(bot):
        raise CannotProceed(f"'어려움' 을 눌러도 심층 '매우 어려움' 그대로 → {bot.snapshot('deep_plain').name}")


def _select_highest(bot: Bot, floor: int, zone: int, below: str | None, deep: bool = False) -> str:
    buttons = difficulty_buttons(bot)
    if below is not None:
        buttons = [(n, xy) for n, xy in buttons if DIFFICULTIES.index(n) < DIFFICULTIES.index(below)]
        if not buttons:
            raise Locked(f"'{below}' 보다 낮은 난이도에서도 {floor}층 {zone}구역을 못 돎")
    elif not buttons:
        bot.log.warning(f"난이도 버튼을 못 읽음, 창에 열린 난이도로 → {bot.snapshot('difficulty').name}")
        _pick_zone(bot, floor, zone, bot.find(f"zone_{floor}-{zone}"), deep)
        return ""
    for name, xy in buttons:
        bot.click(xy)
        bot.sleep(0.8, 1.2)
        m = bot.find(f"zone_{floor}-{zone}")
        if m:
            bot.log.info(f"난이도 '{name}' 에서 {floor}층 {zone}구역이 열림")
            _pick_zone(bot, floor, zone, m, deep)
            return name
        bot.log.info(f"난이도 '{name}' 에선 {floor}층 {zone}구역 표시가 없음 → 한 단계 아래")
    raise Locked(f"{floor}층 {zone}구역 표시가 어느 난이도에도 없음 ({'·'.join(n for n, _ in buttons)}) "
                 f"→ {bot.snapshot('zone').name}")


def _pick_zone(bot: Bot, floor: int, zone: int, m, deep: bool = False) -> None:
    """찾은 구역 표시(m)를 누르고 진입 버튼 글자로 확인한다. 템플릿 파일이 없으면 find 가 이미 MissingTemplate."""
    ui = bot.ui
    if not m:
        # 아직 안 깬 보스 구역은 '1-3' 글자 없이 해골만, 앞 구역을 안 깬 구역은 사슬로 막혀 글자가 안 보인다 (2026-12-18
        # 피오드 매우 어려움·서리 계곡) → 이 캐릭터는 아직 못 도는 구역
        raise Locked(f"{floor}층 {zone}구역 표시가 없음 (아직 안 깬 구역) → {bot.snapshot('zone').name}")
    bot.click(m)
    bot.sleep(0.8, 1.2)
    want = f"{floor}층 {zone}구역"
    _, win, ko = read_button(bot.frame(), ui["enter_button_region"])
    text = ko or win
    if has_word(gd.text("dungeon_deep"), win, ko) != deep:  # 심층 던전이 있는 던전은 창이 심층 탭으로 열린다. 은동전 숙제가 심층으로 들어가면 안 된다
        raise CannotProceed(f"{'일반' if deep else '심층'} 던전 구역이 선택됨: 버튼 '{text}' → {bot.snapshot('zone').name}")
    if not has_word(want, win, ko):
        raise CannotProceed(f"구역 선택 확인 실패: 버튼 '{text}' / '{win}' (기대 '{want}') → {bot.snapshot('zone').name}")
    bot.log.info(f"구역 선택: {text}")


# 임무 화면 왼쪽 '더블 루팅' 칸 (ui.json double_loot) — 꺼져 있으면 '도전' 버튼, 켜면 '선택됨'. 사냥터·던전 임무 화면이 같다


def mission_button(bot: Bot, expect_cost: int) -> tuple[int | None, str, str]:
    """임무 화면 입장 버튼 (가격, Windows 글자, 한글 글자). 가격이 expect_cost(소탕 + 더블 루팅)보다 적으면 더블 루팅이
    꺼진 것 → '도전' 을 눌러 켜고 다시 읽는다. 켜짐 여부는 게임이 캐릭터·장소마다 기억해서 어떤 캐릭터는 꺼진 채
    열려 은동전 숙제를 통째로 건너뛰었다 (2026-11-01 사용자: 꺼져 있으면 켜기). 그래도 다르면 부르는 쪽이 멈춘다."""
    from ..ocr import find_texts, nospace
    ui = bot.ui
    price, win, ko = read_button(bot.frame(), ui["mission_button_region"])
    if price is None or price >= expect_cost:
        return price, win, ko
    on = nospace(gd.text("double_loot_on"))
    hit = next(((x, y) for t, x, y in find_texts(bot.frame(), gd.region("double_loot")) if nospace(t) == on), None)
    if hit is None:
        return price, win, ko
    bot.log.info(f"입장 비용 {price} — 더블 루팅 꺼짐 → '도전' 눌러 켬")
    bot.click(hit)
    bot.sleep(0.8, 1.2)
    return read_button(bot.frame(), ui["mission_button_region"])


def enter_from_dungeon_window(bot: Bot, clear_timeout: float, extra_loot: int = 0,
                              expect_cost: int | None = None, again: str | None = None,
                              on_mission: bool = False) -> str:
    """던전 창(단계 선택)이 열린 상태에서 선택된 단계로 입장해 끝까지 진행. 반환 'clear' | 'fail' | 'again'.
    expect_cost 가 있으면 임무 화면의 입장 버튼 가격(예: 은동전 20 = 소탕 10 + 더블 루팅 10)을 확인한다.
    on_mission: 단계 '진입' 을 이미 눌렀다 (select_unlocked · 보상 화면의 '다시 하기') — 임무 화면만 기다린다.
    again: 보상 화면에서 누를 반복 버튼('다시 하기'), 또는 보상 화면에서 그 버튼(누르지 않으면 None)을 돌려주는 함수.
    누르면 'again' 을 반환한다."""
    open_mission(bot, press=not on_mission)
    lock = entry_lock(bot)
    if lock:
        raise Locked(f"미해금 — {lock}")
    if expect_cost is not None:
        price, win, ko = mission_button(bot, expect_cost)
        if price != expect_cost or not has_word(gd.text("dungeon_enter"), win, ko):
            raise CannotProceed(f"입장 버튼 '{win}' / '{ko}' — 비용 {expect_cost} 이 아님 (더블 루팅 꺼짐?) "
                                f"→ {bot.snapshot('mission_cost').name}")
    bot.step("dungeon_enter", "던전 입장")
    bot.key("space")                     # 임무 선택 '입장하기' (일반 던전은 은동전, 심층 던전은 공물 소모)
    return play_dungeon(bot, clear_timeout, extra_loot, again)


def play_dungeon(bot: Bot, clear_timeout: float, extra_loot: int = 0, again: str | None = None) -> str:
    """입장 직후부터 클리어 → 보상 → 필드 복귀까지. 반환: 'clear' | 'fail' | 'again'(반복 버튼을 누름)
    도는 동안은 연출의 '장면 넘기기' 를 누르지 않는다 (bot.reflex_off("scene") — Bot.may_skip_scene)."""
    with bot.reflex_off("scene"):
        return _play_dungeon(bot, clear_timeout, extra_loot, again)


def wait_entered(bot: Bot) -> str | None:
    """'입장하기' 뒤 던전이 진행 중이 될 때까지. "InProgress", 모르면 None (화면으로 판단할 것), 못 들어갔으면 StepTimeout.
    진행 신호를 못 봤어도 던전 맵에 와 있으면 들어간 것으로 본다 — 입장하며 비용(은동전·공물·날개)을 냈을 수 있고, 오류로
    끝내면 정리가 던전에서 나가 버린다 (판정 점검 2026-11-16)."""
    # 이미 깬 상태(Cleared)도 들어간 것 — 창 없이 바로 들어간 던전을 이동 대기 뒤에 이어받을 때 (arrival.ENTERED)
    entered = wait_dungeon(bot, lambda s: s in ("InProgress", "Cleared"), bot.cfg["timing"]["loading"], interval=2)
    if entered == "":
        from ..place import DUNGEON, place
        if place(bot).kind != DUNGEON:
            raise StepTimeout(f"던전 입장 확인 실패 → {bot.snapshot('dungeon_in').name}")
        bot.log.warning("던전 진행 신호는 못 봤지만 던전 맵 안 → 이어 함")
        entered = "InProgress"
    return entered


def _play_dungeon(bot: Bot, clear_timeout: float, extra_loot: int, again: str | None) -> str:
    entered = wait_entered(bot)
    if entered is not None:
        bot.step("in_dungeon", "던전 진행 중")
        ctx = _in_ctx(bot, "던전 진행 중")
        end = time.monotonic() + clear_timeout
        while True:
            state = wait_dungeon(bot, lambda s: s != "InProgress", 3)
            if state:
                break
            if state is None:  # 패킷도 CLI 도 끊김 → 클리어 화면으로
                wait_until(bot, lambda: touch_prompt(bot), max(1.0, end - time.monotonic()), 2.0, "클리어 화면")
                state = "Cleared"
                break
            watch(bot, ctx)  # 쓰러짐·끼어든 창
            if time.monotonic() > end:
                raise StepTimeout("던전 클리어 대기 시간 초과")
        result = "clear" if state == "Cleared" else "fail"
        if result == "clear":
            cleared_now(bot, "던전")
        bot.step("dungeon_reward", "던전 클리어 → 보상·나가기" if result == "clear" else f"던전 끝남({state}) → 나가기")
        if result == "fail":
            bot.log.warning(f"던전 종료 상태: {state} → {bot.snapshot('dungeon_end').name}")
    else:
        # CLI 를 못 쓰면 클리어 화면이 뜰 때까지 기다린다 (그림 틀만 보면 반투명 글자를 놓쳐 clear_timeout 까지 섰다)
        wait_until(bot, lambda: touch_prompt(bot), clear_timeout, 2.0, "클리어 화면")
        result = "clear"
        cleared_now(bot, "던전")

    if after_clear(bot, extra_loot, again) and result == "clear":
        return "again"
    return result


def dungeon_once(bot: Bot, open_steps: list[str], lack: list[str] = (), clear_timeout: float = 600) -> str:
    """메인 화면에서 open_steps 를 눌러 던전 창을 연 뒤 1회 진행.
    반환: 'clear' | 'fail' | 'lack'(입장 재화 부족)"""
    ui = bot.ui
    bot.to_main()
    bot.click_steps(open_steps)
    if lack:
        bot.key("space")
        m = bot.wait_any([*lack, ui["dungeon_mission_enter"]], timeout=15)
        if m.name in lack:
            bot.to_main()
            return "lack"
        bot.key("space")
        return play_dungeon(bot, clear_timeout)
    return enter_from_dungeon_window(bot, clear_timeout)


def play_field(bot: Bot, place: str, clear_timeout: float, on_enter=None, again: str | None = None) -> str:
    """사냥터 창에서 '입장하기'(또는 '임무 시작')를 누른 뒤 클리어까지. 반환 'clear' | 'again'.
    입장하면 퀘스트 목록에 '<장소> 사냥 …' 퀘스트가 생기고, 클리어하면 사라진다 (CLI get_quests).
    on_enter(bot) 는 입장 직후 한 번 호출된다 (사냥터 안의 검은 구멍 처리 등). 그동안에도 사냥터 시간은 흐른다.
    again 을 주면 보상 화면에서 그 버튼('새 임무 선택')을 눌러 사냥터 창으로 바로 돌아가고 'again' 을 반환한다."""
    bot.step("field_enter", f"{place} 사냥터 입장", place=place)
    bot.key("space")
    # 패킷이 먼저 (사냥터 상태 InProgress + 사냥터 맵 로딩 끝 — 상태는 로딩 전에 먼저 온다), 못 쓰거나 안 오면 CLI 퀘스트 목록
    entered = bot.wait_packet(lambda s: s.field_state == FIELD_RUNNING and s.channel_type == FIELD and not s.loading,
                              bot.cfg["timing"]["loading"])
    if not entered:
        wait_until(bot, lambda: bool(hunt_quest(bot, place)), bot.cfg["timing"]["loading"] if entered is None else 10,
                   what="사냥터 입장")
    bot.step("in_field", f"사냥터 진행 중: {hunt_quest(bot, place)}", place=place)
    if on_enter:
        on_enter(bot)
    return wait_field(bot, place, clear_timeout, again)


def hunt_covered(bot: Bot) -> bool:
    """사냥 퀘스트 '없음' 을 믿을 수 없는 화면인가. CLI 퀘스트 목록은 화면에 보이는 추적 칸만 준다 → 지도 등 창이 열려
    HUD 가 가려지면 사냥 중이어도 '없음' 으로 나온다 (2026-10-23: 사냥 중 지도가 열려 클리어로 오판, 다음 던전으로 떠남).
    메인 화면도 클리어 화면(터치·보상 — 클리어하면 퀘스트가 사라진다)도 아니면 다른 창이 가린 것. 사냥터 판을 보는 곳
    (wait_field · 접속의 시작 정리)이 이 기준 하나를 쓴다."""
    from ..monitor.detect import reward_button
    frame = bot.frame()
    return not bot.at_main(frame) and not reward_button(bot, frame) and not touch_prompt(bot, frame)


def wait_field(bot: Bot, place: str, clear_timeout: float, again: str | None = None) -> str:
    """사냥터 안에서 클리어까지 기다리고 마무리. 반환 'clear' | 'again'.
    사냥터 안에서 끊긴 뒤 다시 시작했을 때도 이걸로 그 판을 끝까지 본다 (은동전은 이미 나갔다)."""
    def hunt():
        return hunt_quest(bot, place)

    end = time.monotonic() + clear_timeout
    ctx = _in_ctx(bot, "사냥터 진행 중")
    # 패킷이 사냥터 상태를 알면 그걸로 — 클리어 순간(WaitingForChannelTransfer) 바로 안다. 퀘스트 목록으로 보는 아래 방식은
    # 3번 연속(15초+) 확인이 필요하고 창이 HUD 를 가리면 오판했다. 감시가 도중에 끊기면 아래 방식으로 넘어간다
    while bot.packets.ok and bot.packets.state.field_state == FIELD_RUNNING:
        if bot.wait_packet(lambda s: s.field_state != FIELD_RUNNING, 5):
            break
        watch(bot, ctx)
        if time.monotonic() > end:
            raise StepTimeout("사냥터 클리어 대기 시간 초과")
    # 끝남 신호가 watch 하는 동안 와서 위 wait_packet 이 못 봤어도 패킷은 이미 안다 — 아래 퀘스트 목록 방식(3번 · 15초+)으로
    # 넘어가 클리어 화면 앞에 40초 가까이 서 있었다 (2026-10-28 08:32:43~08:33:21).
    # 클리어는 '채널 옮김 대기' 만 — 예전엔 아는 상태면 다 끝남으로 봐, 사냥터를 떠난 것(밖)도 클리어로 셌다 (2026-11-01 12:53).
    # 밖이거나 모르면 아래 퀘스트 목록 방식으로
    if bot.packets.ok and bot.packets.state.field_state == FIELD_CLEARED:
        bot.log.info(f"패킷: 사냥터 끝남 ({bot.packets.state.field_state})")
        cleared_now(bot, "사냥터")
        bot.step("field_reward", "사냥터 클리어 → 마무리")
        return "again" if after_clear(bot, again=again) else "clear"
    gone = 0
    covered_since = None
    # 조회 실패나 일시적인 빈 응답으로 끝났다고 오판하지 않도록 3번 연속 없어야 클리어로 본다
    while gone < 3:
        # 퀘스트 목록으로 보는 동안 패킷이 클리어를 알려 오면 바로 — 3번(15초+)을 다 채우지 않는다 (점검 2026-11-22:
        # 감시를 도중에 켰거나 맵 진입 때 사냥터 상태를 몰라 이 방식으로 왔을 때)
        if bot.packets.ok and bot.packets.state.field_state == FIELD_CLEARED:
            bot.log.info("패킷: 사냥터 끝남 (퀘스트 목록 확인 중)")
            break
        h = hunt()
        if h == "" and hunt_covered(bot):  # 창이 HUD 를 가려 '없음' 을 믿을 수 없다 — 셈에 넣지 않는다
            h = None
            covered_since = covered_since or time.monotonic()
            if time.monotonic() - covered_since > 30:  # 창이 계속 열려 있으면 닫는다 (사냥터 시간은 흐르고 있다)
                bot.log.info("사냥터: 창이 열려 진행 상황이 가려짐 → 닫음")
                try:
                    bot.to_main(tries=4)
                except StepTimeout:
                    pass
                covered_since = None
        else:
            covered_since = None
        gone = gone + 1 if h == "" else 0
        watch(bot, ctx)
        if time.monotonic() > end:
            raise StepTimeout("사냥터 클리어 대기 시간 초과")
        bot.sleep(5)
    cleared_now(bot, "사냥터")
    bot.step("field_reward", "사냥터 클리어 → 마무리")
    return "again" if after_clear(bot, again=again) else "clear"
