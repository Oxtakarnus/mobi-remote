"""마족 공물 던전: 퀘스트 창(J) → 메인 탭 → '모험가 길드의 고난도 심층 공략' 카드의 '진행하기'.

이 퀘스트는 공물이 2개 이상일 때, 접속 후 몇 분이 지나야 나타난다 (CLI get_quests 로 확인).
'진행하기'를 누르면 이번 주 심층 던전 입구까지 이동해 '심층 던전' 탭, '매우 어려움'으로 던전 창이 열린다.
입장할 때마다 공물 cost 개가 소모된다. 숙제로는 하루 한 번(max_runs) — 퀘스트를 깨면 그 퀘스트가 목록에서 사라지고
공물이 남아 있어도 완료로 본다.
"""
import time

from .. import gamedata as gd, observed, situation
from ..bot import Bot
from ..exceptions import CannotProceed, NotSeen, StepTimeout
from .arrival import travel
from .dungeon import deep_very_hard, enter_from_dungeon_window
from . import ui_text
from .questwin import open_tab, questwin_buttons
from .steps import list_views, with_retries

QUEST_TITLE = gd.text("tribute_quest")
CARD_H = 450  # 퀘스트 카드 하나의 높이 (1920 기준, 제목 → '진행하기' 약 400px)
QUEST_SCROLL, QUEST_SCROLLS = 3, 8  # 퀘스트 창 목록을 한 번에 내리는 휠 칸 수 · 최대 몇 번 내려가며 볼지
TITLE_HALF = 15  # 글자로 찾은 제목(가운데 y) → 제목 그림 위쪽 y 로 맞추는 값
OPENED = ("tr_open", "travel", "dungeon_enter", "in_dungeon", "dungeon_reward")  # 퀘스트의 '진행하기' 를 누른 뒤 단계


def quest_visible(bot: Bot) -> bool | None:
    """CLI 퀘스트 목록에 고난도 퀘스트가 있나. 목록이 통째로 비었으면 None (모름) — 아르바이트·주간 목표도 없는 빈 목록이
    와서 3분을 기다리다 건너뛰었다 (2026-10-28 07:54, 사냥터 클리어 화면 정리 실패 뒤). 그때는 퀘스트 창에서 직접 찾는다."""
    quests = bot.state.query("get_quests") if bot.state.available() else None
    if not quests:
        return None
    return any(q.get("QuestTitle") == QUEST_TITLE for q in quests)


def not_yet(bot: Bot, cfg: dict, last: dict | None = None) -> str:
    """지금 하면 퀘스트를 기다리다 건너뛸 것 같으면 그 까닭 (아니면 ""). 숙제 순서(runner)가 보고 이 캐릭터의 다른 숙제 뒤로 미룬다.
    게임을 다시 켠 직후 앞 숙제(요일·은동전)가 이미 끝나 있으면 접속 1분 만에 공물 차례가 와서, 3분 기다려도 퀘스트가
    안 떠 건너뛰었다 (2026-11-13 08:17). 목록이 비었으면(None) 모르는 것이라 미루지 않는다 — run 이 퀘스트 창에서 찾는다.
    last: 오늘 이 숙제의 마지막 단계 기록. 퀘스트를 연 뒤(이동·던전 안)에 끊겼으면 미루지 않고 그 자리부터 잇는다."""
    if last and last.get("step") not in (None, "end", "tr_wait"):
        return ""
    return "고난도 퀘스트가 아직 없음" if quest_visible(bot) is False else ""


def cut_cleared(bot: Bot) -> str:
    """끊긴 판을 그사이 깼나 (깬 때 '시각 맵 이름', 아니면 ""). 이 숙제가 퀘스트를 연 뒤(이동·던전 안)에 끊겼고, 그 단계 뒤에
    이 캐릭터의 심층 던전 클리어가 관찰됐으면 — 접속 단계가 끊긴 판을 마쳤거나 멈춘 사이 사람이 깼다. 퀘스트가 목록에 없을
    때 본다. 예전엔 이 경우 오지 않을 퀘스트를 3~10분 기다리다 실패로 끝냈다 (점검 2026-11-22).
    끊긴 단계만으로는 깼다고 보지 않는다 — 게임을 다시 켜면 접속 뒤 몇 분은 남은 퀘스트도 목록에 없다."""
    last = bot.resume or {}
    return observed.deep_cleared_since(bot, last.get("ts")) if last.get("step") in OPENED else ""


def _wait_until(bot: Bot, c: dict) -> float:
    """퀘스트를 언제까지 기다리나 (monotonic). 지금부터 quest_wait 초, 이 연결로 접속한 때를 알면 접속 뒤 quest_login_wait 초까지는."""
    end = time.monotonic() + c["quest_wait"]
    login_at = getattr(bot.session, "login_at", 0.0)
    return max(end, login_at + c["quest_login_wait"]) if login_at else end


def _card_y(bot: Bot, c: dict, area) -> int | None:
    """지금 화면에서 고난도 카드 제목의 위쪽 y (없으면 None). 그림이 안 맞으면 제목 글자로 한 번 더 — 테스터 PC 에선 다시
    해도 같은 말로 실패했다 (그림이 없어 까닭 모름). 카드가 골라져 펼쳐지는 등 제목 그림이 달라 보일 수 있다."""
    card = bot.find(c["quest_card"])
    if card:
        return card.y
    hit = ui_text.match(ui_text.find_texts(bot.frame(), area), QUEST_TITLE, exact=False)
    return hit[2] - TITLE_HALF if hit else None


def open_quest(bot: Bot, c: dict) -> None:
    """퀘스트 창 메인 탭에서 고난도 퀘스트 카드의 '진행하기'를 누른다."""
    if not open_tab(bot, "main", timeout=10):
        raise NotSeen(f"퀘스트 창의 메인 탭을 찾지 못함 → {bot.snapshot('questwin').name}")
    # 맨 위부터 내려가며 찾는다 (list_views). 창은 지난번 스크롤 자리를 기억하고 (2026-10-26 월요일 — 주간 목표·전리품 카드가
    # 생긴 뒤 목록 끝만 보다 실패), 막 갱신된 카드 쪽으로 목록을 늦게 옮기기도 한다 (은동전 숙제 바로 뒤 — list_views).
    # 다른 퀘스트(주간 목표 등)가 위에 있으면 카드나 버튼이 화면 아래로 밀려나 목록을 내려 가며 본다
    area = gd.region("questwin_list")
    for _ in list_views(bot, area, tuple(c["list_scroll_at"]), QUEST_SCROLL, QUEST_SCROLLS):
        y = _card_y(bot, c, area)
        # 같은 카드의 '진행하기' = 제목 아래 카드 안(CARD_H 이내)에서 가장 가까운 주황색 버튼.
        # 주말에는 '주말에는 어비스!' 같은 이벤트 카드도 주황 '진행하기' 라, 고난도 카드 버튼이 화면 밖이면
        # 아래 카드 버튼을 눌러 이벤트 탭이 열렸다 (2026-10-24 16:37 — 7분 동안 던전 입구를 기다림).
        # 버튼이 아래 탭 줄에 걸쳐 반쯤 보이면 누르지 않고 (questwin_buttons) 내린다
        go = [b for b in questwin_buttons(bot, c["quest_go"]) if y is not None and 0 < b.y - y < CARD_H]
        if go:
            bot.click(go[0])
            return
    raise RuntimeError(f"고난도 퀘스트의 '진행하기' 버튼을 찾지 못함 → {bot.snapshot('tribute_go').name}")


def read_count(bot: Bot, hud: bool | None = None) -> dict:
    """공물 개수를 CLI 와 화면(HUD) 숫자로 같이 읽는다 → {"cli", "hud", "raw", "count"}.
    한쪽만 믿으면 틀렸을 때 까닭을 모른다 — 2026-12-20~24 한 캐릭터가 CLI 로는 2개인데 고난도 퀘스트가 안 떠 매일 실패,
    사용자는 공물이 모자랐던 것으로 봄. 둘이 다르면 적은 쪽으로 판단한다 (퀘스트는 공물이 cost 개 이상일 때만 뜬다).
    hud: 화면 숫자도 읽나 — 숫자 자리는 메인 화면 기준이라 None 이면 메인 화면일 때만."""
    if hud is None:
        hud = bot.at_main()
    raw = bot.state.currency_entry(bot.counters["cli_names"]["tribute"]) if bot.state.available() else None
    cli = int(raw.get("Amount", 0)) if raw else None
    seen = bot.digits.read_stable(bot.screen.grab, bot.counters["tribute"]) if hud else None
    known = [v for v in (cli, seen) if v is not None]
    return {"cli": cli, "hud": seen, "raw": raw, "count": min(known) if known else None}


def count_text(r: dict) -> str:
    return f"CLI {'?' if r['cli'] is None else r['cli']} · 화면 {'?' if r['hud'] is None else r['hud']}"


def quest_titles(bot: Bot) -> list[str]:
    quests = bot.state.query("get_quests") if bot.state.available() else None
    return [str(q.get("QuestTitle")) for q in quests or [] if isinstance(q, dict)]


def no_quest(bot: Bot, c: dict, first: dict, waited: float) -> str:
    """기다려도 고난도 퀘스트가 없을 때 — 다시 읽은 공물 개수, CLI 퀘스트 제목, 퀘스트 창 그림을 남긴다.
    공물이 모자라면 실패가 아니라 '진행 없음' 이다 → 그 말을 돌려준다. 아니면 까닭을 담아 CannotProceed."""
    bot.to_main()
    now = read_count(bot)
    bot.log.info(f"공물 다시 읽음: {count_text(now)} (처음 {count_text(first)}), CLI 재화 줄 {now['raw']}")
    if now["count"] is not None and now["count"] < c["cost"]:
        return f"공물 {now['count']}개 ({count_text(now)}, 처음엔 {first['count']}개로 읽힘), 진행 없음"
    titles = quest_titles(bot)
    shot = ""
    try:
        open_tab(bot, "main", timeout=10)
        shot = bot.snapshot("tribute_noquest").name
    except Exception as e:  # 그림은 덤이다 — 못 찍어도 까닭은 남긴다
        bot.log.warning(f"퀘스트 창 그림을 못 찍음: {e}")
    finally:
        bot.to_main()
    raise CannotProceed(f"공물 {now['count']}개({count_text(now)})인데 {waited:.0f}초 동안 고난도 퀘스트가 나타나지 않음 → 건너뜀"
                        f" — CLI 퀘스트 {len(titles)}개 {titles[:12]}" + (f" → {shot}" if shot else ""))


def verify(bot: Bot, cfg: dict) -> bool:
    """고난도 퀘스트를 깼으면 (목록에서 사라짐) 완료. 공물이 남아 있어도 숙제로는 하루 한 번이면 된다.
    공물이 모자라 못 도는 날도 완료."""
    if quest_visible(bot) is False:
        return True
    count = read_count(bot)["count"]  # run 과 같은 판정 (CLI·화면 중 적은 쪽)
    return count is not None and count < cfg["tribute"]["cost"]


def run(bot: Bot, cfg: dict) -> str:
    c = cfg["tribute"]
    # 심층 던전 창(매우 어려움)이 이미 열려 있으면 (이동 뒤 끊긴 채 다시 켬 등) 퀘스트 창을 건너뛰고 거기서 입장한다
    ready = situation.dungeon_tab(bot) == "deep" and deep_very_hard(bot)
    if ready:
        bot.log.info("심층 던전 창(매우 어려움)이 이미 열려 있음 → 바로 입장")
    else:
        bot.to_main()
    first = read_count(bot, hud=not ready)
    start = first["count"]
    if start is None:
        raise RuntimeError(f"공물 개수를 읽을 수 없어 중단 → {bot.snapshot('counter_tribute_unreadable').name}")
    if first["cli"] is not None and first["hud"] is not None and first["cli"] != first["hud"]:
        bot.log.warning(f"공물 개수가 서로 다름: {count_text(first)} → 적은 {start}개로 봄")
    bot.log.info(f"공물 {start}개 ({count_text(first)}), CLI 재화 줄 {first['raw']}")
    if start < c["cost"]:
        return f"공물 {start}개 ({count_text(first)}), 진행 없음"

    # 접속 직후에는 퀘스트가 아직 없을 수 있다
    # 단계: tr_wait(퀘스트 대기) → tr_open(n회차 진행하기) → travel → dungeon_enter → in_dungeon → dungeon_reward.
    # 몇 번 남았는지는 공물 개수가 알려 주므로 끊겨도 남은 만큼만 돈다 (던전 안이면 접속 단계가 클리어까지 본다)
    end = _wait_until(bot, c)
    if ready:
        return f"공물 {start} → " + _enter(bot, c, start)
    t0 = time.monotonic()
    if quest_visible(bot) is False and (when := cut_cleared(bot)):
        return f"공물 {start}개 — 끊긴 판을 {when} 에 깸 (고난도 퀘스트가 목록에 없음)"
    if not quest_visible(bot):
        bot.step("tr_wait", f"공물 {start}개 — 고난도 퀘스트가 나타나길 기다림 (최대 {end - t0:.0f}초)")
    while not (seen := quest_visible(bot)):
        if seen is None:
            bot.log.info("CLI 퀘스트 목록이 비어 있음 → 퀘스트 창에서 직접 찾음")
            break
        if time.monotonic() > end:
            # 기다릴 만큼 기다렸는데 없고 오늘 이 캐릭터가 심층 던전을 깼으면 사람이 먼저 한 것 — 실패로 남기지 않는다
            if (when := observed.deep_cleared_today(bot)):
                return f"공물 {start}개 — 고난도 퀘스트가 안 뜸, 오늘 {when} 클리어 → 이미 깬 것으로 봄"
            return no_quest(bot, c, first, time.monotonic() - t0)
        bot.log.info("고난도 퀘스트 대기 중")
        bot.sleep(5)  # 20초 간격이면 퀘스트가 뜬 뒤에도 한참 서 있어 멈춘 것처럼 보인다

    results = []
    count = start
    while count >= c["cost"] and len(results) < c["max_runs"] and quest_visible(bot) is not False:
        bot.step("tr_open", f"{len(results) + 1}회차 — 고난도 퀘스트 진행하기 (공물 {count}개)", tribute=count)
        def go():
            open_quest(bot, c)
            bot.step("travel", "심층 던전 입구로 이동")
            # 엉뚱한 버튼을 눌러 이동이 시작되지 않으면 travel 이 바로 알린다 (arrival.started)
            travel(bot, arrive=[c["dungeon_tab"]], timeout=c["travel_timeout"])

        with_retries(bot, "심층 던전 입구로 가기", go)
        # 탭이 보인 직후엔 난이도 버튼이 아직 덜 그려졌을 수 있다 (2026-10-22 오탐) → 몇 초 기다려 본다
        try:
            bot.wait(bot.ui["dungeon_deep_veryhard"], timeout=5)
        except StepTimeout:
            raise RuntimeError(f"던전 창에서 '매우 어려움'이 선택되어 있지 않음 → {bot.snapshot('tribute').name}")
        results.append(enter_from_dungeon_window(bot, c["clear_timeout"]))
        count = bot.read_counter("tribute")
        if count is None:
            break

    return f"공물 {start} → {count}, 클리어 {results.count('clear')}회, 실패 {results.count('fail')}회"


def _enter(bot: Bot, c: dict, start: int) -> str:
    """열려 있는 심층 던전 창에서 입장해 클리어까지 (한 번)."""
    r = enter_from_dungeon_window(bot, c["clear_timeout"])
    return f"{bot.read_counter('tribute')}, 클리어 {int(r == 'clear')}회, 실패 {int(r == 'fail')}회"
