"""주간 어비스·레이드 (주간 숙제): 캐릭터마다 어비스를 정한 판만큼 · 레이드를 정한 판만큼 클리어한다. 토·일요일엔 이벤트
퀘스트 '주말에는 어비스!'(어비스 클리어) · '주말에는 레이드!'(레이드 클리어)를 보고 남은 판만 한다. 한 캐릭터가 어비스 →
레이드를 마치면 다음 캐릭터로 간다 (캐릭터를 도는 것은 일일 숙제 실행기 runner).

판은 어비스·레이드 반복(abyss.AbyssRepeat · raid.RaidRepeat)을 그대로 쓴다 — 입장·매칭·부활·수리·보상·나가기가 같다.
세는 것은 들어간 판이 아니라 클리어한 판이다 (반복이 결과 패킷·화면으로 센다. 쓰러져 나오거나 시간을 넘긴 판은 다시 들어간다).
어느 던전·레이드를 어떤 난이도·방식(혼자하기·함께하기)으로 돌지는 주간 숙제 탭에서 고른다 → 카드가 [weekend.abyss] ·
[weekend.raid] 칸을 덮어쓴다. 몇 판인지(runs)는 퀘스트가 요구하는 수 — 퀘스트 창에서 진행도를 읽으면 남은 만큼만.
어비스를 '모든 어비스'(ALL_ABYSS)로 고르면 이번 주 어비스를 차례로 한 판씩 돈다 (2026-11-16 사용자: 3판이면 어비스마다 1판).

깼는지 (quest_state): HUD 추적 칸(CLI get_quests)에 있으면 아직 안 깬 것, 거기 없으면 퀘스트 창(J) 이벤트 탭의 카드에
'진행하기' 가 있나. 들어가기 전에만 본다 — 이미 깼으면 넘기고, 진행도를 읽으면 남은 판만. 다 돈 뒤에는 다시 열지 않는다:
반복이 결과 패킷으로 클리어를 세고 정한 판 수를 채워야 끝나므로, 그 수를 채웠으면 깬 것 (2026-11-14 사용자 —
실기에서 어비스 3판·레이드 1판을 채운 캐릭터는 모두 퀘스트가 깨져 있었다).
주말인지는 게임 날짜(오전 6시에 바뀜)의 요일로 본다. 주말이 아니면 퀘스트가 없으므로 확인 없이 정한 판 수만큼 돈다
(2026-11-16 사용자: 요일 제한은 두지 않는다 — 예전엔 작업 큐 카드가 토요일까지 기다렸다).
끊겼다 이어 하면 (먼저 할 카드에 밀림·멈춤·오류) 그 전에 깬 판은 오늘 기록(DailyState.clears)으로 빼고 남은 판만 한다 —
평일엔 확인할 퀘스트가 없어 정한 판을 처음부터 다 돌았다 (2026-11-23). 주말엔 퀘스트 진행도가 이미 뺀다.
"""
import re
from contextlib import contextmanager
from datetime import datetime
from typing import NamedTuple

from .. import gamedata as gd
from ..bot import Bot
from ..exceptions import CannotProceed
from ..place import ABYSS, RAID
from ..profile import RESET_HOUR
from . import abyss, questwin, raid, ui_text
from .steps import list_views

# 종류 → (숙제 이름, 장소 칸, 퀘스트 이름 글자 키 data/ui.json)
KINDS = {
    "abyss": ("주간 어비스", "dungeon", "weekend_abyss_quest"),
    "raid": ("주간 레이드", "raid", "weekend_raid_quest"),
}
# 끊긴 주말 숙제 → 그 판의 맵 종류. 접속의 시작 정리(tasks.FINISH_CUT → finish_cut)가 이 판 안이면 나가지 않고 마친다.
# 레이드 출항선은 넣지 않는다 — 판이 시작 전이라 내려도 잃는 게 없고, 이어 하면 매칭이 안 잡힐 때 접속 단계가 다시 태우기를
# 시간 상한까지 되풀이한다
INSIDE = {"weekend_abyss": (ABYSS,), "weekend_raid": (RAID,)}
QUEST_SCROLL = 3     # 퀘스트 창 목록을 한 번에 내리는 휠 칸 수
QUEST_SCROLLS = 8    # 최대 몇 번 내려가며 볼지
# 카드 제목 아래로 같은 카드의 '진행하기'·진행도를 찾는 높이. 고른(펼친) 카드는 목표 줄·답례까지 보여 제목→버튼이 276,
# 접힌 카드는 188 (2026-11-14 화면). 다음 카드의 버튼은 이보다 아래라 섞이지 않는다
CARD_H = 400
PROGRESS = re.compile(r"(\d+)\s*/\s*(\d+)")
ALL_ABYSS = "모든 어비스"  # 어비스 칸 선택지 — 이번 주 어비스를 한 판씩 돌아 가며 (plan)


def not_now(now: datetime | None = None) -> str:
    """주말 퀘스트가 없는 날이면 그 까닭, 주말(게임 날짜 토·일요일)이면 빈 문자열."""
    from datetime import timedelta
    day = (now or datetime.now()) - timedelta(hours=RESET_HOUR)
    return "" if day.weekday() >= 5 else "주말 퀘스트는 토·일요일(오전 6시부터 월요일 오전 6시 전까지)에만 있음"


# ---- 퀘스트 창

class Quest(NamedTuple):
    open: bool | None       # 퀘스트 창에 카드가 있나 (있으면 아직 안 깸) — 창을 못 열었으면 None
    done: int | None = None  # 진행도 'n/m' 의 n (못 읽었으면 None)
    goal: int | None = None  # 진행도 'n/m' 의 m

    def left(self, default: int) -> int:
        """남은 판 수 — 진행도를 읽었으면 그것으로, 아니면 default."""
        if self.done is not None and self.goal:
            return max(0, self.goal - self.done)
        return default


def _progress(items, title_y: int) -> tuple[int, int] | tuple[None, None]:
    """퀘스트 창에서 읽은 글자들 중 제목 아래 카드 안의 첫 'n/m'."""
    for t, _, y in sorted(items, key=lambda i: i[2]):
        if 0 <= y - title_y < CARD_H and (m := PROGRESS.search(t)):
            n, g = int(m.group(1)), int(m.group(2))
            if 0 < g <= 99 and n <= g:
                return n, g
    return None, None


def _from_tracker(bot: Bot, title: str) -> Quest:
    """HUD 퀘스트 추적 칸(CLI get_quests)에 이 퀘스트가 있으면 아직 안 깬 것 — 목표 줄에 'n/m' 이 있으면 진행도도.
    없다고 깬 것은 아니다 (창이 열렸거나 이동·로딩 중엔 추적 칸이 통째로 비고, 추적을 뺄 수도 있다) → 그땐 open=None."""
    from .. import richtext
    qs = bot.state.query("get_quests") if bot.state.available() else None
    for row in qs or []:
        if isinstance(row, dict) and ui_text.norm(title) in ui_text.norm(richtext.strip(row.get("QuestTitle", ""))):
            for o in row.get("Objectives") or []:
                if isinstance(o, dict) and (m := PROGRESS.search(richtext.strip(o.get("Description", "")))):
                    return Quest(True, int(m.group(1)), int(m.group(2)))
            return Quest(True)
    return Quest(None)


def _card_go(items, title_y: int) -> bool:
    """제목 아래 같은 카드 안에 '진행하기' 버튼 글자가 있나 (한 글자쯤 틀려도 — 완전 일치만 보면 '진행하기》' 같은 OCR 을
    버튼 없음 = 깸으로 넘겼다, 2026-11-16 점검)."""
    go = gd.text("questwin_go")
    return any(0 < y - title_y < CARD_H and ui_text.is_word(t, go) for t, _, y in items)


def _from_window(bot: Bot, title: str) -> Quest:
    """퀘스트 창(J) 이벤트 탭에서 카드를 찾는다 (2026-11-14 사용자 화면: 카드마다 제목·'N일 N시간 남음'·설명·'진행하기').
    카드에 '진행하기' 가 있으면 아직 안 깬 것. 제목은 보이는데 버튼이 없거나, 목록에 다른 주말 퀘스트 카드는 읽히는데
    이 카드만 없으면 깬 것. 이벤트 탭이 아예 없어도(이벤트 퀘스트를 다 깸) 깬 것.
    창을 못 열었거나 목록에서 주말 퀘스트 카드를 하나도 못 읽었으면 open=None (모름 — 정한 판 수만큼 돈다. 글자를 못 읽었다고
    깬 것으로 넘기지 않는다)."""
    from ..ocr import find_texts
    if not questwin.open_tab(bot, "event"):
        # 이벤트 퀘스트를 다 깨면 이벤트 탭이 통째로 없어진다 (2026-11-14 실기: 주말 두 퀘스트를 다 깬 캐릭터는 탭 줄이
        # 지도·퀘스트·아르바이트뿐). 창은 열렸는데(아르바이트 탭 글자가 보임) 이벤트 탭만 없으면 깬 것
        opened = ui_text.match(find_texts(bot.frame(), gd.region("questwin_tabs")), gd.text("arbeit_tab"), exact=False)
        bot.to_main()
        if opened:
            bot.log.info("퀘스트 창에 이벤트 탭이 없음 → 이벤트 퀘스트가 남지 않음")
            return Quest(False)
        bot.log.warning(f"퀘스트 창 이벤트 탭을 찾지 못해 '{title}' 를 확인 못 함 → {bot.snapshot('weekend_quest').name}")
        return Quest(None)
    area = gd.region("questwin_list")
    found = Quest(None)
    others = [gd.text(k) for _, _, k in KINDS.values() if gd.text(k) != title]
    for _ in list_views(bot, area, tuple(bot.cfg["tribute"]["list_scroll_at"]), QUEST_SCROLL, QUEST_SCROLLS):
        items = find_texts(bot.frame(), area)
        hit = ui_text.match(items, title, exact=False)
        if not hit:
            if any(ui_text.match(items, o, exact=False) for o in others):
                found = Quest(False)  # 다른 주말 카드는 읽힌다 — 목록을 제대로 읽는 중 (끝까지 이 카드가 없으면 깸)
            continue
        found = Quest(False)
        if _card_go(items, hit[2]):
            found = Quest(True, *_progress(items, hit[2]))
            break
        if hit[2] < area[1] + area[3] - CARD_H:  # 카드가 다 보이는데 '진행하기' 가 없다 (아래로 잘렸으면 더 내려서 본다)
            break
    bot.to_main()
    return found


def quest_state(bot: Bot, kind: str) -> Quest:
    """이 종류의 주말 퀘스트를 아직 안 깼나 — HUD 추적 칸(CLI)에 있으면 그것으로 (창을 안 열어도 된다), 아니면 퀘스트 창 이벤트 탭."""
    title = gd.text(KINDS[kind][2])
    q = _from_tracker(bot, title)
    where = "추적 칸"
    for _ in range(2):  # 창을 보는 사이 NPC 가 말을 걸어(끼어들기가 대화를 넘기며) 창이 닫혔으면 한 번 더
        if q.open is not None:
            break
        q, where = _from_window(bot, title), "이벤트 탭"
    bot.log.info(f"주말 퀘스트 '{title}' ({where}): " + (
        "확인 못 함" if q.open is None else "깸 (진행할 카드 없음)" if not q.open else
        "아직 안 깸" + (f" — 진행도 {q.done}/{q.goal}" if q.done is not None else "")))
    return q


# ---- 반복

@contextmanager
def _kept(bot: Bot):
    """반복이 바꾼 봇 설정(뒤에서 돌기·연출 넘기기·가방 무게 감시)을 숙제가 끝나면 되돌린다 — 다음 숙제·캐릭터 접속은
    예전처럼. 접속 단계 안에서 끊긴 판을 마쳤으면(finish_inside) 무게 감시는 꺼진 채로 돌아간다 (runner — 접속 중엔 안 본다)."""
    was = (bot.background, bot.scene_skip, bot.watch_weight)
    try:
        yield
    finally:
        bot.background, bot.scene_skip, bot.watch_weight = was


def picked(cfg: dict, kind: str) -> dict:
    """이번에 돌 것 — [kind] 칸(어비스·레이드 탭 설정)에 [weekend.kind] 칸(주간 숙제 탭에서 고른 것)을 덮는다.
    고른 던전·레이드가 이번 주에 없으면 (지난주에 고른 화이트 서큐버스 등) 이번 주 첫 것으로."""
    out = {**cfg[kind], **cfg["weekend"][kind], "slot": 0, "minutes": 0}
    place = KINDS[kind][1]
    now = list(gd.abysses(mode="solo" if out.get("mode") == "solo" else "party")) if kind == "abyss" else list(raid.raids())
    if now and out.get(place) not in (*now, ALL_ABYSS):
        out[place] = now[0]
    return out


def plan(pick: dict, kind: str, runs: int) -> list[tuple[str, int]]:
    """[(던전·레이드, 클리어 판 수)]. '모든 어비스' 면 이번 주 어비스(목록 순서)에 runs 판을 고루 나눈다 — 3판이면
    한 판씩, 남은 판이 어비스 수보다 적으면 앞에서부터 (진행도로는 어느 어비스를 깼는지 모른다)."""
    place = KINDS[kind][1]
    if kind != "abyss" or pick.get(place) != ALL_ABYSS:
        return [(pick[place], runs)]
    names = list(gd.abysses(mode="solo" if pick.get("mode") == "solo" else "party"))
    if not names:
        raise CannotProceed("이번 주 어비스 목록이 비어 있음 (게임 데이터 일정)")
    return [(n, runs // len(names) + (i < runs % len(names))) for i, n in enumerate(names) if i < runs]


def _repeat(bot: Bot, cfg: dict, kind: str, runs: int, place: str, finish: bool = False) -> dict:
    sub = {**cfg, kind: {**picked(cfg, kind), "runs": runs, KINDS[kind][1]: place}}
    cls = abyss.AbyssRepeat if kind == "abyss" else raid.RaidRepeat
    slot, task = (bot.character or {}).get("slot"), f"weekend_{kind}"

    def on_event(e):  # 판을 깰 때마다 오늘 기록에 — 끊겼다 이어 하면 이 판은 다시 하지 않는다 (run)
        if e.get("stage") == "clear" and slot is not None and bot.daily is not None:
            bot.daily.add_clear(slot, task, place)

    with _kept(bot):
        rep = cls(bot, sub, runs=runs, on_event=on_event)
        rep.finish = finish
        return rep.run()


def finish_cut(bot: Bot, cut: dict, kind: str | None) -> bool:
    """접속의 시작 정리(tasks.FINISH_CUT): 끊긴 주말 숙제의 판 안(INSIDE)에서 시작했으면 그 판을 마치고 나온다.
    판 밖이면 False — 접속이 예전처럼 나간다."""
    task = cut["task"]
    if kind not in INSIDE.get(task, ()):
        return False
    bot.step("weekend_inside_at_login", f"끊긴 주말 숙제 판 안에서 시작 ({kind}) → 그 판을 마침")
    finish_inside(bot, bot.cfg, task)
    return True


def finish_inside(bot: Bot, cfg: dict, task: str) -> None:
    """끊긴 주말 숙제의 판 안에서 다시 시작함: 나가지 않고 그 판만 마치고 나온다 — 예전엔 접속 단계가 바로 나가
    함께하기 파티 판을 버리고 다시 매칭했다 (점검 2026-11-22). 판 안이면 끝까지, 이미 끝나 보상 화면이면 보상만 받고,
    쓰러지면 거기서 그만 (Repeat.finish). 남은 판은 숙제가 제 차례에 퀘스트 진행도로 다시 센다.
    어비스는 지금 선 맵의 던전으로 돈다 — 계획의 첫 던전과 다를 수 있고, 흩어진 물길은 게임을 앞에 두고 돌아야 한다
    (AbyssRepeat.setup). 어디서 시작하나는 where 가 판의 단계로 본다."""
    from .exits import leave_instance
    kind = "abyss" if task == "weekend_abyss" else "raid"
    here = _abyss_here(bot) if kind == "abyss" else ""
    _repeat(bot, cfg, kind, 1, here or plan(picked(cfg, kind), kind, 1)[0][0], finish=True)
    leave_instance(bot)


def _abyss_here(bot: Bot) -> str:
    """지금 선 어비스 맵의 던전 이름 — 맵 이름 '흩어진 물길 (어비스 시즌2 3구역 …)' 의 앞. 어비스 맵이 아니거나 모르면 ''."""
    from ..place import place
    p = place(bot)
    return p.name.split(" (")[0].strip() if p.kind == ABYSS and p.name else ""


def _cleared_before(bot: Bot, task: str) -> dict[str, int]:
    """이 숙제를 끊긴 자리에서 이어 하는 것이면 그 전에 깬 판 {던전·레이드: 판 수}, 새로 하는 것이면 기록을 비우고 {}.
    실행기는 지난번에 끝까지 가지 못한(단계 기록이 '끝' 이 아닌) 숙제에만 bot.resume 을 준다 (runner.step)."""
    slot = (bot.character or {}).get("slot")
    if bot.daily is None or slot is None:
        return {}
    if bot.resume:
        return bot.daily.clears(slot, task)
    bot.daily.reset_clears(slot, task)
    return {}


def _minus(todo: list[tuple[str, int]], had: dict[str, int]) -> list[tuple[str, int]]:
    """계획에서 이미 깬 판을 던전·레이드마다 뺀다."""
    out = []
    for p, n in todo:
        n -= min(n, had.get(p, 0))
        if n:
            out.append((p, n))
    return out


def run(bot: Bot, cfg: dict, kind: str) -> str:
    name, place, _ = KINDS[kind]
    pick = picked(cfg, kind)
    target = f"{pick[place]} {pick.get('difficulty', '')} {'혼자하기' if pick.get('mode') == 'solo' else '함께하기'}"
    runs, q = int(pick.get("runs") or 1), Quest(None)
    weekday = bool(not_now())
    if weekday:  # 주말 퀘스트가 없는 날 — 확인 없이 정한 판 수만큼
        bot.log.info(f"{name}: 주말이 아님 → 퀘스트 확인 없이 정한 판 수만큼")
    else:
        q = quest_state(bot, kind)
        if q.open is False:
            bot.verified = True
            return "이미 깸 (퀘스트 창에 없음)"
        runs = q.left(runs)
    if runs <= 0:  # 진행도는 다 찼는데 카드가 남음 (완료 창을 아직 안 넘김 등) — 한 판 돌아 본다
        runs = 1
    bot.log.info(f"{name}: {target} — 클리어 {runs}판" + (f" (진행도 {q.done}/{q.goal})" if q.done is not None else ""))
    todo = plan(pick, kind, runs)
    had = _cleared_before(bot, f"weekend_{kind}")
    if weekday and had:  # 확인할 퀘스트가 없는 날 — 끊기기 전에 깬 판은 오늘 기록으로 뺀다 (주말엔 진행도가 이미 뺐다)
        todo = _minus(todo, had)
        bot.log.info(f"{name}: 끊기기 전에 깬 판 " + ", ".join(f"{p} {n}판" for p, n in had.items())
                     + (" → 남은 것만" if todo else " → 다 깸"))
        if not todo:
            bot.verified = True
            return f"{target} — 끊기기 전에 다 깸"
    if len(todo) > 1:
        bot.log.info(f"{name}: " + " → ".join(f"{p} {n}판" for p, n in todo))
    want = sum(n for _, n in todo)
    clears = sum(_repeat(bot, cfg, kind, n, p)["clears"] for p, n in todo)
    if clears < want:  # 반복은 판 수를 채워야 끝나므로 여기 오면 이상한 것
        raise CannotProceed(f"{target} {want}판 중 {clears}판만 클리어")
    bot.verified = True  # 판 수를 채움 = 퀘스트 깸 (퀘스트 창을 다시 열지 않는다)
    return f"{target} 클리어 {clears}판"


def run_abyss(bot: Bot, cfg: dict) -> str:
    return run(bot, cfg, "abyss")


def run_raid(bot: Bot, cfg: dict) -> str:
    return run(bot, cfg, "raid")


def choices(cfg: dict) -> dict:
    """주간 숙제 탭 '주간 어비스·레이드' 칸이 고를 수 있는 것 — 이번 주 어비스(방식마다 열린 난이도)·레이드, 기본값([weekend]).
    어비스가 둘 이상이면 맨 끝에 '모든 어비스' — 난이도는 어느 어비스에라도 열린 것 (그 어비스에 없는 난이도면 들어갈 때
    그보다 낮은 것 중 가장 높은 것으로 — entry.pick_level, 2026-12-21)."""
    def with_all(by: dict) -> dict:
        if len(by) < 2:
            return by
        seen = {x for r in by.values() for x in r}
        return {**by, ALL_ABYSS: sorted(seen, key=lambda x: gd.level_rank(x) if gd.level_rank(x) is not None else 99)}

    return {"abyss": {m: with_all(gd.abysses(mode=m)) for m in ("party", "solo")},
            "raids": raid.raids(),
            "labels": {n: gd.abyss_label(n) for n in gd.abysses()},
            "pick": {k: {key: cfg["weekend"][k].get(key) for key in (KINDS[k][1], "difficulty", "mode")} for k in KINDS},
            "runs": {k: int(cfg["weekend"][k].get("runs") or 1) for k in KINDS},
            "notNow": not_now()}
