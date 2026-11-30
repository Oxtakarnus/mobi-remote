"""임무 게시판 제작 스크롤 (주간 숙제): 네 마을 임무 게시판에서 '제작 스크롤: …' 을 이번 주 살 수 있는 만큼 산다.

흐름 (2026-11-19 직접 해 봄, 사용자 설명):
  게시판까지: 지금 마을(CLI)이 그 마을이면 퀵 내비게이터('.') '일반' 탭 → '임무 게시판' — 마을 안에서 지도(M)를 열면
  캐릭터 둘레만 보여 게시판 아이콘이 화면 밖일 수 있다 (사용자). 다른 곳이면 지도 → 월드맵 → 마을 → 그 지역 맵의
  게시판 아이콘(그림 map_board) → '여기로 가기'(Space). 둘 다 자동 이동 → 빠른 이동(T) → 도착하면 게시판 대화가 저절로 열린다.
  → 메뉴 '임무 목록'(Space) → 대사 한 마디를 넘기면 상점 창 (왼쪽 위 '<마을> 게시판', 오른쪽에 카드가 한 줄에 4장)
  → '제작 스크롤' 카드를 누르면 오른쪽 아래 구입 창 (이름 · '구입 n/3' · 수량 · '구입하기'(Space))
  → Shift+E (+10 — 남은 수만큼으로 맞춰진다) → Space → 구입 성공 패킷(shop.buy_ok) · 구입 창이 닫히고 카드가 '일시 품절'
  → 목록을 내려 다음 카드들 → 다 사면 ESC(상점 닫기) → 작별 인사 → 메인 화면.
살 수 있나: 상점을 열 때 목록 패킷은 오지 않는다 → 카드의 '구입 n/3'·'일시 품절' 글자. 다 산 카드를 눌러도 구입 창은 뜨지만
  버튼이 '구입 조건 필요 아이템 보기' 로 바뀐다 → Space 전에 버튼이 '구입하기' 인지 꼭 본다. 구입 창의 ESC 는 구입 창만 닫는다.
  상점이 열린 채 오른쪽 위 '대화 넘기기' 자리를 누르면 골드 표시가 눌려 '보유한 재화' 창이 뜬다 → 상점이 보이면 대사를 넘기지 않는다.
끝냈나: CLI·패킷에 없다 → 이번 주(월요일 오전 6시부터) 캐릭터마다 다 산 마을을 기록한다 (state/board-week.json).
마을마다 파는 제작 스크롤과 사는 데 드는 생활 스킬 레벨은 게임 시트에 있다 (sheetfacts board_scrolls — 마을마다 2~3종,
  '대장 기술 7' 등). 캐릭터 생활 스킬(CLI get_my_info)이 모자라 하나도 못 사는 마을은 가지 않고, 시트의 스크롤을 다 보면
  목록을 더 내리지 않는다. 시트를 못 읽으면 예전처럼 다 가 보고 끝까지 내린다.
"""
import re
import time
from dataclasses import dataclass

from .. import gamedata as gd, profile, sheetfacts
from ..bot import Bot
from ..exceptions import CannotProceed, NotSeen
from ..ocr import find_texts, nospace
from ..store import JsonStore
from . import dialogue, worldmap
from .arrival import go_talk, quick_nav

BUY, SOLD, UNKNOWN = "buy", "sold", ""
_COUNT = re.compile(r"(\d+)/(\d+)")


@dataclass(frozen=True)
class Card:
    """상점 카드 하나. title 은 제목 줄을 위에서부터 띄어쓰기 없이 이은 것, (x, y) 는 누를 자리(카드 그림),
    state 는 BUY(살 수 있음) · SOLD(이번 주 다 삼) · UNKNOWN(상태 글자를 못 읽음 — 눌러서 구입 창으로 본다)."""
    title: str
    x: int
    y: int
    state: str

    @property
    def key(self) -> str:
        """같은 카드를 알아보는 열쇠 — OCR 이 ':'·'!' 를 섞어 읽어도 같게 한글·영숫자만."""
        return re.sub(r"[^0-9A-Za-z가-힣]", "", self.title)

    @property
    def craft(self) -> bool:
        return gd.text("board_craft") in self.title


def status_of(text: str) -> str | None:
    """카드 상태 글자 → BUY · SOLD · UNKNOWN('구입' 인데 n/m 을 못 읽음). 상태 글자가 아니면 None."""
    t = nospace(text)
    if gd.text("board_soldout") in t:
        return SOLD
    if not t.startswith(gd.text("board_count")):
        return None
    m = _COUNT.search(t)
    if not m:
        return UNKNOWN
    return BUY if int(m[1]) < int(m[2]) else SOLD


def parse_cards(items, region) -> list[Card]:
    """카드 칸 글자들 [(글자, x, y)] → 카드들. 상태 글자('구입 n/3'·'일시 품절') 하나가 카드 하나이고, 제목은 그 위
    board_title_from~to 상자 안의 줄들 (가운데 정렬 — 한 줄이든 두 줄이든). 상태 줄이 칸 안에 들어와야 할 자리인데
    못 읽은 제작 스크롤 제목은 상태 UNKNOWN 카드로 (상태 줄이 칸 밖이면 목록을 내린 뒤에 본다)."""
    (fx, fy), (tx, ty), (cx, cy) = gd.point("board_title_from"), gd.point("board_title_to"), gd.point("board_card_click")
    bottom = region[1] + region[3]
    cards, used = [], set()
    for t, sx, sy in items:
        state = status_of(t)
        if state is None:
            continue
        lines = sorted((y, x, s) for s, x, y in items if sx + fx < x < sx + tx and sy + fy < y < sy + ty)
        used.update((s, x, y) for y, x, s in lines)
        cards.append(Card("".join(nospace(s) for _, _, s in lines), sx + cx, sy + cy, state))
    word = gd.text("board_craft")
    for t, x, y in items:
        if (t, x, y) in used or word not in nospace(t) or y - fy > bottom:
            continue
        sy = y - (fy + ty) // 2  # 상태 줄이 있을 자리 (제목 상자의 가운데에서 거꾸로)
        cards.append(Card(nospace(t), x + cx, sy + cy, UNKNOWN))
    return cards


def visit_order(towns: list[str], here: str | None) -> list[str]:
    """들를 순서 — 지금 있는 마을이 들어 있으면 거기부터 (지도를 열지 않고 퀵 내비게이터로 바로 간다), 나머지는 설정 순서."""
    first = [t for t in towns if worldmap.same_town(t, here)]
    return first + [t for t in towns if t not in first]


class Week:
    """이번 주(월요일 오전 6시부터) 캐릭터마다 다 산 마을 — state/board-week.json {"week": 날짜, "done": {슬롯: [마을]}}.
    주가 바뀌면 지난 기록은 버린다."""

    def __init__(self, path, now=None):
        self.store, self.week = JsonStore(path, {}), profile.game_week(now)

    @classmethod
    def of(cls, bot: Bot) -> "Week":
        return cls(bot.paths.state / "board-week.json")

    def _data(self) -> dict:
        d = self.store.load()
        return d if d.get("week") == self.week else {"week": self.week, "done": {}}

    def done(self, slot) -> list[str]:
        return list(self._data()["done"].get(str(slot), [])) if slot is not None else []

    def add(self, slot, town: str) -> None:
        if slot is None:
            return
        d = self._data()
        towns = d["done"].setdefault(str(slot), [])
        if town not in towns:
            towns.append(town)
        self.store.save(d)


def _slot(bot: Bot):
    return bot.character["slot"] if bot.character else None


def _texts(frame, key: str) -> list[str]:
    return [nospace(t) for t, _, _ in find_texts(frame, gd.region(key))]


def shop_title(bot: Bot, frame=None) -> str | None:
    """상점 창이 열려 있으면 왼쪽 위 제목 ('이멘마하게시판' — 구입 창이 열려 있으면 앞이 잘린다), 아니면 None."""
    title = "".join(_texts(bot.frame() if frame is None else frame, "board_shop_title"))
    return title if gd.text("board_shop") in title else None


# 넓은 칸에서는 글자 찾기가 마을 이름 덩어리를 놓칠 때가 있다 — 그러면 칸을 좁혀 다시 읽는다 (폭, 화면 px).
# 2026-11-26 테스터 PC 콜헨: 420px 칸에서 '게시판' 만 읽혀 다른 마을 상점으로 보고 멈춤. 300·240px 에선 '콜헨게시판'.
# 가장 긴 '이멘마하 게시판' 도 300px 안에 든다
TITLE_NARROW = (300, 240)


def is_town_shop(bot: Bot, town: str, title: str) -> bool:
    """열린 게시판 상점(제목 title)이 town 것인가. 제목에 마을 이름이 없으면 좁은 칸으로 다시 읽어 본다."""
    if worldmap.similar(title, town) >= 0.6:
        return True
    frame = bot.frame()
    x, y, w, h = gd.region("board_shop_title")
    for nw in TITLE_NARROW:
        again = "".join(nospace(t) for t, _, _ in find_texts(frame, (x, y, min(w, nw), h)))
        if worldmap.similar(again, town) >= 0.6:
            bot.log.debug(f"게시판 상점 제목 '{title}' → 좁혀 다시 읽음 '{again}'")
            return True
    return False


def _panel_button(bot: Bot) -> str | None:
    """구입 창(오른쪽 아래)의 버튼 글자 — '구입하기' · 다 산 물품은 '구입 조건 필요 아이템 보기'. 구입 창이 없으면 None.
    창이 열렸나는 이 버튼으로만 본다: 이름 칸은 목록을 내린 위치에 따라 카드 제목이 그 높이에 걸려, 창이 닫혔는데 열린
    것으로 읽었다 (2026-11-19 이멘마하 — 구입은 됐는데 '구입 창이 안 닫힘' 으로 멈춤). 닫히면 그 자리엔 구입·판매 탭뿐이다."""
    for t in _texts(bot.frame(), "board_panel_button"):
        if any(w in t for w in gd.words("board_panel")):
            return t
    return None


def _close_panel(bot: Bot, c: dict) -> None:
    """구입 창이 열려 있으면 ESC — 구입 창만 닫힌다."""
    if _panel_button(bot) is not None:
        bot.key("esc")
        _wait(lambda: _panel_button(bot) is None, c["buy_timeout"], bot)


def _wait(cond, timeout: float, bot: Bot) -> bool:
    end = time.monotonic() + timeout
    while not cond():
        if time.monotonic() > end:
            return False
        bot.sleep(0.4, 0.6)
    return True


def go(bot: Bot, town: str, c: dict) -> None:
    """town 의 임무 게시판까지 가서 대화가 열릴 때까지. 지금 그 마을이면 퀵 내비게이터, 아니면 지도의 게시판 아이콘."""
    if worldmap.same_town(worldmap.current_town(bot), town):
        how = "퀵 내비게이터"

        def start():
            bot.click(quick_nav(bot, "board_nav_tab", "board_nav", "board_nav"))
    else:
        how = "지도"

        def start():
            worldmap.pick_icon(bot, town, c["icon"], gd.text("board_nav"), "board_map")
            bot.key("space")  # 여기로 가기
    bot.log.info(f"{town} 임무 게시판으로 ({how})")
    go_talk(bot, start, f"{town} 임무 게시판", "board_go", c["travel_timeout"])


def open_shop(bot: Bot, town: str, c: dict) -> None:
    """게시판 대화에서 '임무 목록' 을 골라 상점 창까지. 고르기·대사 넘기기는 점검자 (Ctx choose). 상점이 보이면 더 넘기지 않는다
    — 넘기기 자리가 상점의 골드 표시다. 다른 마을 게시판이면 NotSeen (퀵 내비게이터는 가까운 게시판으로 간다)."""
    from .. import monitor
    mon = monitor.of(bot)
    ctx = monitor.Ctx("board", f"{town} 임무 게시판", choose=gd.text("board_menu"))
    end = time.monotonic() + c["shop_timeout"]
    while time.monotonic() < end:
        title = shop_title(bot)
        if title is not None:
            if not is_town_shop(bot, town, title):
                raise NotSeen(f"{town} 이 아닌 게시판 상점 ('{title}') → {bot.snapshot('board_town').name}")
            bot.log.info(f"{town} 게시판 상점 열림")
            return
        done = mon.check(ctx, guard=False).done
        if done in (monitor.Did.LINE, monitor.Did.TALK_SKIP):
            _wait(lambda: shop_title(bot) is not None, 3, bot)  # 대사를 넘긴 뒤 상점이 뜨기 전에 또 누르지 않게
        elif not done:
            bot.sleep(0.8, 1.2)
        # 선택지를 기다리거나 고른 뒤엔 상점이 아직 안 뜬다 — '임무 목록' 대사를 넘겨야 뜬다. 예전엔 그때도 상점 제목을
        # 3초 넘게 거듭 읽었다 (2026-11-30 마을마다 두 번, 글자 읽기가 느릴 땐 10초씩)
    raise NotSeen(f"{town} 게시판에서 상점 창이 열리지 않음 → {bot.snapshot('board_shop').name}")


def buy(bot: Bot, card: Card, c: dict) -> str | None:
    """카드 하나를 남은 만큼 산다 → 산 물품 이름, 이번 주 다 샀으면 None. 골드 부족 등 실패 패킷이면 CannotProceed.
    글자 읽기는 한 번에 1~3초라 (11-30 실측 — 스크롤 하나에 12초) 꼭 필요한 것만 읽는다: 구입 창 버튼은 한 번 읽은 것을
    그대로 쓰고, 이름은 카드 제목으로, 됐는지는 패킷(shop.buy_ok)으로 본 뒤 창이 닫혔나만 확인한다."""
    bot.click((card.x, card.y))
    button = None

    def opened() -> bool:
        nonlocal button
        button = _panel_button(bot)
        return button is not None
    if not _wait(opened, c["buy_timeout"], bot):
        raise NotSeen(f"카드 '{card.title}' 를 눌렀는데 구입 창이 안 뜸 → {bot.snapshot('board_panel').name}")
    name = card.title
    if gd.text("board_buy") not in button:
        bot.log.info(f"{name}: 이번 주 다 삼 (구입 창 버튼이 '구입하기' 가 아님)")
        _close_panel(bot, c)
        return None
    p = bot.packets
    mark = p.mark()
    bot.key("shift+e")  # +10 — 남은 수만큼으로 맞춰진다
    bot.sleep(0.4, 0.6)
    bot.key("space")    # 구입하기
    end = time.monotonic() + c["buy_timeout"]
    while p.ok and time.monotonic() < end:
        if p.find("shop.buy_fail", mark):
            raise CannotProceed(f"{name} 구입 실패 (패킷 — 골드 부족 등) → {bot.snapshot('board_buy_fail').name}")
        if p.find("shop.buy_ok", mark):
            # 구입 창이 닫혀야 다음 카드를 누를 수 있다 (창이 카드 칸을 가린다)
            if not _wait(lambda: _panel_button(bot) is None, c["buy_timeout"], bot):
                raise NotSeen(f"{name} 구입은 됐는데 구입 창이 닫히지 않음 → {bot.snapshot('board_buy').name}")
            bot.log.info(f"{name}: 구입 성공 (패킷)")
            return name
        bot.sleep(0.2, 0.3)
    while time.monotonic() < end:  # 패킷을 못 볼 때는 화면으로
        bot.sleep(0.5, 0.7)
        if bot.packets.find("shop.buy_fail", mark):
            raise CannotProceed(f"{name} 구입 실패 (패킷 — 골드 부족 등) → {bot.snapshot('board_buy_fail').name}")
        if _panel_button(bot) is None:
            ok = "구입 성공 (패킷)" if bot.packets.find("shop.buy_ok", mark) else "구입 창 닫힘"
            bot.log.info(f"{name}: {ok}")
            return name
    raise NotSeen(f"{name} 구입하기 뒤 구입 창이 닫히지 않음 → {bot.snapshot('board_buy').name}")


def _same_view(a: list[int], b: list[int]) -> bool:
    """목록이 그대로인가 — 상태 글자 y 들이 그대로 (글자 위치 흔들림 12px 까지)."""
    return len(a) == len(b) and all(abs(x - y) <= 12 for x, y in zip(a, b))


def _cards(bot: Bot, region, timeout: float) -> list:
    """보이는 카드. 하나도 안 보이면 보일 때까지 기다린다 — 빈 화면은 '모름' 이다 (그리는 중이거나 창이 가림).
    카드가 그려지기 전에 읽으면 목록을 내려 첫 화면 카드를 건너뛰고, 빈 화면 둘을 '목록이 그대로 = 끝' 으로 보면
    그 마을을 이번 주 완료로 적는다 (점검 2026-11-22). 끝내 안 보이면 NotSeen."""
    end = time.monotonic() + timeout
    while not (cards := parse_cards(find_texts(bot.frame(), region), region)):
        if time.monotonic() > end:
            raise NotSeen(f"게시판 상점에 카드가 안 보임 → {bot.snapshot('board_cards').name}")
        bot.sleep(0.4, 0.6)
    return cards


def scrolls_of(town: str) -> list[dict] | None:
    """그 마을 게시판의 제작 스크롤 [{name, skill, level}] (게임 시트). 모르면 None."""
    table = sheetfacts.get("board_scrolls") or {}
    return next((v for k, v in table.items() if worldmap.same_town(k, town)), None)


def living_skills(bot: Bot) -> dict[str, int] | None:
    """생활 스킬 레벨 {이름: 레벨} (CLI get_my_info). 모르면 None."""
    me = bot.state.query("get_my_info") if bot.state.available() else None
    rows = (me or {}).get("LivingSkills") if isinstance(me, dict) else None
    if not rows:
        return None
    return {s["DisplayName"]: s.get("Level") or 0 for s in rows if isinstance(s, dict) and s.get("DisplayName")}


def can_buy(scrolls: list[dict], skills: dict[str, int]) -> list[dict]:
    """생활 스킬 레벨로 살 수 있는 스크롤. 스킬 이름을 모르는 조건은 살 수 있는 것으로 본다 (가서 본다)."""
    return [s for s in scrolls if not s.get("skill") or s["skill"] not in skills or skills[s["skill"]] >= s["level"]]


def _known(card: Card, names) -> str | None:
    """카드가 시트의 어느 스크롤인가 (OCR 제목 열쇠가 시트 이름 열쇠를 품거나 그 반대)."""
    k = card.key
    return next((n for n in names if (nk := re.sub(r"[^0-9A-Za-z가-힣]", "", n)) and (nk in k or k in nk)), None)


def buy_all(bot: Bot, c: dict, expect=None, fresh: bool = False) -> list[str]:
    """보이는 제작 스크롤을 다 사고 목록을 내리기를 더 안 내려갈 때까지 → 산 물품 이름들.
    산 카드는 '일시 품절' 로 바뀌어 다시 읽으면 빠진다. 다 산 줄 몰랐던 카드(구입 창 버튼이 다름)는 넘긴다(skip).
    expect: 이 상점의 제작 스크롤 이름들 (게임 시트) — 모두 보고 다룬 뒤엔 목록을 다시 읽거나 내리지 않는다.
    fresh: 상점을 방금 열었다 (구입 창이 열려 있을 리 없어 확인하지 않는다)."""
    region = gd.region("board_cards")
    if not fresh:
        _close_panel(bot, c)  # 구입 창을 연 채 끊겼다 이어 하면 카드 칸이 가려져 있다
    bought, skip, prev, seen = [], set(), None, set()
    handled: set[str] = set()  # 시트 이름 중 사거나 다 산 것으로 본 것
    for _ in range(c["max_pages"]):
        for _ in range(12):  # 한 화면 카드 8장 + 다시 읽기 여유
            cards = _cards(bot, region, c["buy_timeout"])
            if expect:  # 이미 품절(이번 주 산 것)인 스크롤도 다룬 것
                handled |= {n for k in cards if k.craft and k.state == SOLD and (n := _known(k, expect))}
            todo = [k for k in cards if k.craft and k.state != SOLD and k.key not in skip]
            if not todo:
                break
            card = todo[0]
            name = buy(bot, card, c)
            if name:
                bought.append(name)
            else:
                skip.add(card.key)
            if expect and (n := _known(card, expect)):
                handled.add(n)
            if expect and handled >= set(expect):
                bot.log.debug(f"게시판: 제작 스크롤 {len(expect)}종을 다 다룸 → 목록을 다시 읽지 않음")
                return bought
        else:
            raise NotSeen(f"게시판 카드를 너무 여러 번 눌러 봄 → {bot.snapshot('board_cards').name}")
        if expect:
            seen |= {n for k in cards if k.craft and (n := _known(k, expect))}
            if len(seen) >= len(expect):
                bot.log.debug(f"게시판: 제작 스크롤 {len(expect)}종을 다 봄 → 목록을 더 내리지 않음")
                break
        ys = sorted(k.y for k in cards)
        if prev is not None and _same_view(prev, ys):
            break  # 더 안 내려감 = 끝
        prev = ys
        bot.scroll(*gd.point("board_scroll"), -c["scroll_notches"])
        bot.sleep(0.8, 1.1)
    return bought


def _close_shop(bot: Bot) -> bool:
    """대화 처리기: 상점(이나 구입 창)이 떠 있으면 ESC — 구입 창이 열려 있으면 그것만 닫혀 한 번 더 온다.
    상점이 닫히면 작별 인사 덩어리가 온다 (패킷) — 그때까지만 기다린다 (패킷을 모르면 예전처럼 1초 남짓)."""
    if shop_title(bot) is None:
        return False
    before = dialogue.now(bot).step
    bot.key("esc")
    if dialogue.wait_next(bot, before, 2) is None:
        bot.sleep(1.0, 1.4)
    return True


def leave(bot: Bot) -> None:
    """상점 닫기 → 작별 인사 넘기기 → 메인 화면."""
    dialogue.leave(bot, handlers=(lambda: _close_shop(bot),))


def _shop_of(bot: Bot, town: str) -> bool:
    """town 게시판 상점이 이미 열려 있나 (구입 중에 끊겼다 이어 하기). 다른 마을 게시판 상점이면 닫는다."""
    title = shop_title(bot)
    if title is None:
        return False
    if is_town_shop(bot, town, title):
        return True
    leave(bot)
    return False


def run(bot: Bot, cfg: dict) -> str:
    """NPC 대화를 스스로 다루는 일 — 그동안 대화는 끼어들기로 넘기지 않는다 (Bot.npc_talk, monitor.interrupts)."""
    with bot.npc_talk():
        return _task(bot, cfg)


def _task(bot: Bot, cfg: dict) -> str:
    c = cfg["board"]
    week, slot = Week.of(bot), _slot(bot)
    done = week.done(slot)
    left = [t for t in visit_order(c["towns"], worldmap.current_town(bot)) if t not in done]
    if not left:
        return "이번 주 이미 함"
    bot.background = False  # 클릭이 많다 — 게임을 앞에 둔다
    got, skills = [], living_skills(bot)
    for town in left:
        scrolls = scrolls_of(town)
        if scrolls and skills is not None and not can_buy(scrolls, skills):
            need = ", ".join(f"{s['name']} — {s['skill']} {s['level']}" for s in scrolls)
            bot.log.info(f"{town} 게시판: 생활 스킬이 모자라 살 스크롤이 없음 ({need}) → 가지 않음")
            week.add(slot, town)
            got.append(f"{town} 스킬 부족")
            continue
        fresh = False
        if _shop_of(bot, town):
            bot.log.info(f"{town} 게시판 상점이 이미 열려 있음 → 거기서 이어 함")
        else:
            bot.step("board_go", f"{town} 임무 게시판으로 이동")
            go(bot, town, c)
            open_shop(bot, town, c)
            fresh = True
        bot.step("board_buy", f"{town} 게시판 제작 스크롤 사기")
        names = buy_all(bot, c, [s["name"] for s in scrolls] if scrolls else None, fresh=fresh)
        leave(bot)
        week.add(slot, town)
        got.append(f"{town} {len(names)}종")
        bot.log.info(f"{town} 게시판 끝 — 새로 산 것 {len(names)}종{': ' + ', '.join(names) if names else ''}")
    return " · ".join(got)


def verify(bot: Bot, cfg: dict) -> bool:
    return set(cfg["board"]["towns"]) <= set(Week.of(bot).done(_slot(bot)))
