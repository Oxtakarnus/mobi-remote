"""메인 퀘스트 진행 (기타 숙제): 시즌3 '용의 피' 스토리 퀘스트를 공개된 끝까지 따라간다.

2026-12-17 만렙 캐릭터로 처음부터 끝(26개, 약 2시간)까지 직접 돌려 본 흐름이다.
  가만히 선 메인 화면 → 퀘스트 창(J) > 메인 탭 > 스토리 퀘스트 카드의 '진행하기'
  → 게임이 알아서 이동·말 걸기·제작대 열기·사냥터/던전 입구 열기 → 이동이 시작되면 빠른 이동(T)
  → 뜨는 화면을 넘긴다 → 목표가 바뀌면 다시 처음으로.
사용자 규칙: 대화·연출·살펴보기·퍼즐은 다 넘긴다, 던전·사냥터는 더블 루팅을 끄고 들어간다, 이동은 빠른 이동.

화면 처리는 두 겹이다.
  점검자 (mabi.monitor — 다른 숙제와 같은 처리): 대사 넘기기, NPC 메뉴·이야기 선택지(Ctx quest), 장면 넘기기, 퀘스트 클리어
    '확인', 화면 터치, 쓰러짐 부활, 제작 창(물품 카드 → 제작하러 가기 → 제작하기), 접속 직후 창.
  이 숙제만의 화면 (Walk.SCREENS — 점검자보다 먼저 본다): '이야기 넘기기' 와 그 확인 창, 살펴보기·퍼즐 건너뛰기, 퍼즐 성공,
    전리품 창의 말풍선 버튼, 더블 루팅을 끄는 입장 창, 대련·구역 입장 창, 제작 완료 뒤 남은 제작대.
처음엔 대화·메뉴·확인까지 따로 만들었다가, 끼어들기와 서로 눌러 대고('대화 종료') 점검자가 이미 푼 것(신호 없는 한마디 대사)에
다시 걸렸다 (2026-12-17).

스토리 퀘스트는 설정 [mainquest] quests 의 제목으로만 알아본다. 이 제목의 카드일 때만 '진행하기' 를 누른다 — 스토리가
끝나면 메인 탭 첫 카드가 주간 목표로 바뀌는데, 그것을 눌러 은동전·공물을 써 버린 일이 있다 (2026-12-17 조사 도구).
있고 없고는 퀘스트 창 메인 탭이 기준이다 (시작 전 퀘스트는 CLI 목록에 없다).
"""
import difflib
import re
import time

from .. import gamedata as gd, monitor
from ..bot import Bot
from ..exceptions import CannotProceed, NotSeen, StepTimeout
from ..ocr import find_texts, nospace
from . import questwin

_TAG = re.compile(r"<[^>]+>")


def _clean(s) -> str:
    return _TAG.sub("", s or "")


def quests(bot: Bot):
    """CLI 메인 칸의 퀘스트 [(제목, 남은 목표 글)] — CLI 가 답하지 않았거나 목록이 통째로 비었으면 None.
    못 넘기는 영상 중에는 목록이 빈 채로 온다 — 그걸 '퀘스트 없음' 으로 읽지 않는다."""
    qs = bot.state.query("get_quests", timeout=10)
    if not isinstance(qs, list) or not qs:
        return None
    out = []
    for q in qs:
        if q.get("Source") != "main":
            continue
        left = [o for o in q.get("Objectives") or [] if not o.get("IsCompleted")]
        out.append((_clean(q.get("QuestTitle")), " / ".join(_clean(o.get("Description")) for o in left)))
    return out


def story(bot: Bot, c: dict):
    """지금 스토리 퀘스트 (차례 1부터, 제목, 목표 글). 메인 칸에 목록의 퀘스트가 없으면 False, 모르면 None."""
    qs = quests(bot)
    if qs is None:
        return None
    names = [nospace(t) for t in c["quests"]]
    for title, goal in qs:
        if nospace(title) in names:
            return names.index(nospace(title)) + 1, title, goal
    return False


def same(a: str, b: str) -> bool:
    """OCR 로 읽은 제목 a 가 퀘스트 제목 b 인가 (띄어쓰기 빼고, 한두 글자 틀린 것까지)."""
    a, b = nospace(a), nospace(b)
    return bool(a) and difflib.SequenceMatcher(None, a, b).ratio() >= 0.75


class Walk:
    """한 캐릭터의 메인 퀘스트 따라가기. tick() 을 끝(요약 글)이 나올 때까지 돈다.
    이 숙제만의 화면(SCREENS — 순서가 곧 우선순위)을 먼저 보고, 나머지는 점검자에 맡긴다."""

    def __init__(self, bot: Bot, c: dict):
        self.bot, self.c = bot, c
        self.mon = monitor.of(bot)
        # quest: NPC 메뉴·이야기 선택지는 기본 선택지(Space) · job: 제작 창 · revive: 쓰러지면 여기서 부활 ·
        # keep_dungeon_window: 던전 창('○○ 진입')은 이 숙제가 들어간다
        self.ctx = monitor.Ctx("mainquest", "메인 퀘스트", job=True, revive=True, quest=True,
                               keep_dungeon_window=True, choose_region="mq_npc_menu")
        self.now = None           # 지금 스토리 퀘스트 (차례, 제목, 목표)
        self.cleared = 0          # 이번에 넘긴 퀘스트 수
        self.clicks = 0           # 같은 목표에서 진행하기를 누른 횟수
        self.want_fast = False    # 진행하기 뒤 이동이 시작되면 빠른 이동
        self.crafted = False      # 제작 완료를 확인함 — 제작대가 남아 있으면 닫는다
        self.idle_since = self.unknown_since = None
        self.missing = 0          # 퀘스트 창 메인 탭에 스토리 카드가 연달아 안 보인 횟수
        self.started = False      # 이번에 스토리 퀘스트를 하나라도 진행함
        self.pressed = 0          # 글자 없는 화면에서 길게 누른 횟수
        self.last_do, self.repeat = None, 0
        self.moved = time.monotonic()  # 마지막으로 무언가 한(바뀐) 때
        self.frame = None

    # ---- 화면 읽기
    def texts(self, key: str) -> list:
        return [(nospace(t), x, y) for t, x, y in find_texts(self.frame, gd.region(key))]

    def has(self, key: str, word: str, part: bool = False) -> bool:
        return any(word in t if part else t == word for t, _, _ in self.texts(key))

    def spot(self, key: str, word: str):
        return next(((x, y) for t, x, y in self.texts(key) if t == word), None)

    def did(self, what: str, quiet: bool = False) -> None:
        """한 일을 적는다. 같은 일만 되풀이하면 멈춘다 (흐려진 글자를 계속 누르던 일 — 퍼즐 성공 화면)."""
        self.repeat = self.repeat + 1 if what == self.last_do else 0
        self.last_do, self.moved = what, time.monotonic()
        self.idle_since = self.unknown_since = None
        if not quiet:
            self.bot.log.info(f"메인 퀘스트: {what}")
        if self.repeat >= self.c["repeat"]:
            raise StepTimeout(f"메인 퀘스트: '{what}' 만 {self.repeat}번 되풀이 → {self.bot.snapshot('mainquest').name}")

    # ---- 이 숙제만의 화면 (했으면 True)
    def puzzle_done(self) -> bool:
        if not self.has("mq_puzzle_head", gd.text("mq_puzzle_done")):
            return False
        self.did("퍼즐 성공 확인")
        self.bot.key("space")
        self.bot.sleep(2)
        return True

    def craft_done(self) -> bool:
        """제작 완료 확인, 그 뒤 남은 제작대 닫기. 제작 창 자체(물품 카드 → 제작하러 가기 → 제작하기)는 점검자가 한다 —
        완료 뒤 남은 제작대를 점검자에 두면 물품 카드를 또 눌러 한 번 더 만든다."""
        if self.has("mq_craft_done", gd.text("mq_craft_done")):
            self.did("제작 완료 확인")
            self.crafted = True
            self.bot.key("space")
            self.bot.sleep(2)
            return True
        if self.crafted and self.has("mq_craft_title", gd.text("mq_craft_title"), part=True):
            self.did("제작대 닫기")
            self.crafted = False
            self.bot.key("esc")
            self.bot.sleep(1.5)
            return True
        return False

    def loot(self) -> bool:
        """전리품 창 — 사냥터: 나가기·머무르기·새 임무 선택, 던전: 나가기·다시 하기·다음 구역으로.
        게임이 갈 버튼 위에 말풍선('○○을 진행해 봐요')을 달아 준다 → 풍선에 가장 가까운 버튼. 풍선이 없으면 나가기."""
        foot = self.texts("mq_foot")
        names = {t for t, _, _ in foot}
        if gd.text("mq_leave") not in names or not names & set(gd.words("mq_loot_others")):
            return False
        buttons = [b for b in foot if b[0] == gd.text("mq_leave") or b[0] in gd.words("mq_loot_others")]
        tip = next((x for t, x, _ in self.texts("mq_tip") if any(w in t for w in gd.words("mq_tip"))), None)
        pick = min(buttons, key=lambda b: abs(b[1] - tip)) if tip is not None else next(b for b in buttons if b[0] == gd.text("mq_leave"))
        self.did(f"전리품 창 '{pick[0]}'" + ("" if tip is not None else " (말풍선 없음)"))
        self.bot.click(pick[1:])
        self.bot.sleep(3)
        return True

    def enter(self) -> bool:
        """사냥터·던전 입장 창 → 더블 루팅이 켜져 있으면 끄고 입장(Space). 던전 층 지도는 버튼이 '○○ 진입' 이다.
        더블 루팅 칸은 은동전 숙제와 같은 자리(double_loot)다 — 거기선 켜고('도전'), 여기선 끈다('선택됨')."""
        if not any(t == gd.text("mq_enter") or t.endswith(gd.text("mq_enter_floor")) for t, _, _ in self.texts("mq_enter_button")):
            return False
        card = self.texts("double_loot")
        if any(gd.text("double_loot_label") in t for t, _, _ in card):
            on = next(((x, y) for t, x, y in card if t == gd.text("double_loot_selected")), None)
            if on:
                self.did("더블 루팅 끄기")
                self.bot.click(on)
                self.bot.sleep(1.5)
                return True
            if not any(t == nospace(gd.text("double_loot_on")) for t, _, _ in card):
                raise NotSeen(f"메인 퀘스트: 입장 창의 더블 루팅 버튼을 못 찾음 → {self.bot.snapshot('mainquest').name}")
            silver = self.bot.read_counter("silver")
            if silver is not None and silver < self.c["silver_cost"]:
                raise CannotProceed(f"메인 퀘스트: 은동전이 모자라 입장하지 못함 ({silver}개, 한 판 {self.c['silver_cost']}개)")
        self.did("입장")
        self.bot.key("space")
        self.bot.sleep(3)
        return True

    def popup(self) -> bool:
        """가운데·아래 확인 창. 오른쪽 위 넘기기 글자보다 먼저 본다 (그것만 누르면 확인 창이 뜬 채 제자리걸음).
        - '살펴보기' 창의 건너뛰기, '이야기 넘기기' 확인 창의 넘기기
        - 대련·승부·구역 입장 창: 왼쪽 '조금 더 준비하기' 의 오른쪽 버튼 (도전하기·들어가기·이동하기 — 글자가 제각각)
        - 빠른 이동 확인 ('○○ 입구로 이동하시겠습니까?') → 확인, 퍼즐 건너뛰기 확인 → 건너뛰기"""
        hit = next(((t, x, y) for t, x, y in self.texts("mq_popup") if t in gd.words("mq_skip_buttons")), None)
        if hit is None:
            low = self.texts("mq_dialog")
            wait = next(((x, y) for t, x, y in low if t == gd.text("mq_prepare")), None)
            if wait:
                hit = next(((t, x, y) for t, x, y in low if x > wait[0] + 120 and abs(y - wait[1]) < 30
                            and t.lower() not in ("space", "esc")), None)
            for ask, word in (("mq_ask_travel", "confirm"), ("mq_ask_puzzle", "mq_skip_puzzle")):
                if any(gd.text(ask) in t for t, _, _ in low):
                    hit = next(((t, x, y) for t, x, y in low if t == gd.text(word)), None)
        if hit is None:
            return False
        self.did(f"확인 창 '{hit[0]}'")
        self.bot.click(hit[1:])
        self.bot.sleep(1.5)
        return True

    def skip(self, words: str = "mq_story_skip") -> bool:
        """오른쪽 위 넘기기 글자. 먼저는 '이야기 넘기기'·'건너뛰기' 만 (이야기를 대사 한 줄씩 넘기지 않고 통째로 — 사용자 규칙).
        '대화 넘기기'·'장면 넘기기' 는 점검자 몫이고, 점검자가 모르는 화면일 때만 넘기기 글자 아무거나(mq_skip_words)."""
        hit = next(((t, x, y) for t, x, y in self.texts("mq_skip") if any(w in t for w in gd.words(words))), None)
        if hit is None:
            return False
        self.did(f"'{hit[0]}'")
        self.bot.click(hit[1:])
        self.bot.sleep(1)
        return True

    SCREENS = (puzzle_done, craft_done, loot, enter, popup, skip)

    # ---- 진행하기
    def cards(self) -> list:
        """퀘스트 창(J) > 메인 탭의 글자 [(글자, x, y)]. 탭 그림을 누른 것이 창이 열리는 동안 먹히지 않을 때가 있어
        (2026-12-17 '전체' 탭에 머묾) 탭 글자를 한 번 더 누른다 — 이미 메인 탭이면 그대로다."""
        bot = self.bot
        opened = questwin.open_tab(bot, "main")
        tab = next(((x, y) for t, x, y in find_texts(bot.frame(), gd.region("mq_questwin_tabs")) if nospace(t) == gd.text("mq_main_tab")), None)
        if tab is None and not opened:
            raise NotSeen(f"메인 퀘스트: 퀘스트 창의 메인 탭을 못 찾음 → {bot.snapshot('mainquest').name}")
        if tab:
            bot.click(tab)
            bot.sleep(1, 1.5)
        return [(nospace(t), x, y) for t, x, y in find_texts(bot.frame(), gd.region("questwin_list"))]

    def story_card(self, cards: list):
        """메인 탭 글자에서 스토리 퀘스트 카드 → (차례, 제목, 진행하기 자리 또는 None). 그런 카드가 없으면 None.
        아직 시작하지 않은 퀘스트는 추적 칸에 없어 CLI 목록에 오지 않는다 — 있고 없고는 이 화면이 기준이다.
        주간 목표 같은 다른 카드는 설정의 제목과 달라 걸리지 않는다."""
        titles = self.c["quests"]
        want = [self.now[1]] if self.now else []
        for title in want + [t for t in titles if t not in want]:
            head = next((y for t, _, y in cards if same(t, title)), None)
            if head is None:
                continue
            go = next(((x, y) for t, x, y in sorted(cards, key=lambda b: b[2])
                       if gd.text("questwin_go") in t and 0 < y - head < self.c["card_height"]
                       and questwin.questwin_text_ok(y)), None)
            return titles.index(title) + 1, title, go
        return None

    def proceed(self) -> bool:
        """퀘스트 창(J) > 메인 탭 > 스토리 퀘스트 카드의 '진행하기'. 스토리 카드가 없으면 False (누르지 않는다)."""
        bot = self.bot
        if self.clicks >= self.c["stuck"]:
            where = f"'{self.now[1]}' ({self.now[2]})" if self.now else "첫 퀘스트"
            raise StepTimeout(f"메인 퀘스트: {where} 에서 진행하기를 {self.clicks}번 눌러도 그대로 → {bot.snapshot('mainquest').name}")
        self.crafted = False
        card = self.story_card(self.cards())
        if card is None:
            bot.to_main()
            self.did("메인 탭에 스토리 퀘스트 카드 없음", quiet=True)
            return False
        n, title, go = card
        if go is None:
            bot.log.warning(f"메인 퀘스트: 메인 탭 '{title}' 카드의 진행하기를 못 찾음 → {bot.snapshot('mainquest').name}")
            bot.to_main()
            self.clicks += 1
            return True
        if self.now is None or self.now[1] != title:  # CLI 목록에 없던 퀘스트 (아직 시작 전) — 화면에서 알았다
            self.now = (n, title, "")
            bot.step("mq_quest", f"{n}/{len(self.c['quests'])} {title}: (퀘스트 창에서 시작)")
        self.clicks += 1
        self.missing = 0
        self.did(f"{n}/{len(self.c['quests'])} {title} — {self.now[2] or '목표 모름'} → 진행하기")
        bot.click(go)
        self.want_fast = True
        self.started = True
        bot.sleep(2)
        return True

    # ---- 한 박자
    def tick(self):
        """한 번 보고 한 가지만 한다. 끝났으면 요약 글, 아니면 None."""
        bot, c = self.bot, self.c
        act = bot.activity()
        if act is None:  # CLI 가 답하지 않음 — 가만히 있는 것으로 읽어 진행하기를 누르지 않는다
            self.quiet_check("CLI 답 없음")
            bot.sleep(2)
            return None
        self.frame = bot.frame()
        s = story(bot, c)
        if s and s != self.now:
            if self.now and s[1] != self.now[1]:
                self.cleared += 1
            self.now, self.clicks, self.moved = s, 0, time.monotonic()
            self.started, self.missing = True, 0
            self.ctx.what = s[1]
            bot.step("mq_quest", f"{s[0]}/{len(c['quests'])} {s[1]}: {s[2] or '(목표 없음)'}")
        for screen in self.SCREENS:
            if screen(self):
                return None
        d = monitor.detect
        seen = self.mon.check(self.ctx, ocr=True, guard=False)
        if seen.finish:
            raise CannotProceed(f"메인 퀘스트: {seen.finish.why or seen.finish.result}")
        if seen.done:
            self.idle_since = self.unknown_since = None
            if seen.done not in monitor.WAITS:  # 기다림(로딩·못 넘기는 연출)은 나아간 것으로 세지 않는다
                self.moved = time.monotonic()
            return None
        if seen.what != d.MAIN:  # 점검자가 모르거나 손대지 않는 화면
            self.idle_since = None
            self.frame = seen.frame if seen.frame is not None else self.frame
            if self.skip("mq_skip_words"):
                return None
            return self.unknown(seen.what)
        self.unknown_since, self.pressed = None, 0
        if not seen.idle:  # 이동·자동 진행·전투
            self.idle_since = None
            if bot.in_combat(act):
                self.moved = time.monotonic()  # 전투는 오래 걸린다
            else:
                self.quiet_check("이동·자동 진행")
            if self.want_fast and bot.auto_traveling(act):
                self.want_fast = False
                self.did("빠른 이동" if bot.fast_travel() else "빠른 이동 안 됨 — 걸어감")
            bot.sleep(1.5)
            return None
        self.quiet_check("메인 화면")
        self.idle_since = self.idle_since or time.monotonic()
        # CLI 목록에 스토리 퀘스트가 있으면 곧바로, 없으면(시작 전이거나 다 깼거나) 조금 두고 본 뒤 퀘스트 창으로 확인한다
        wait = c["idle_click"] if s else c["end_wait"]
        if time.monotonic() - self.idle_since < wait:
            bot.sleep(1)
            return None
        self.idle_since = None
        if self.proceed():
            return None
        self.missing += 1
        if self.missing < c["end_checks"]:  # 글자를 한 번 못 읽은 것으로 끝내지 않는다
            return None
        return (f"메인 퀘스트 완료 — {self.cleared + 1}개 진행, 남은 스토리 퀘스트 없음" if self.started
                else "할 메인 퀘스트 없음 (메인 탭에 스토리 퀘스트 카드가 없음)")

    def unknown(self, what: str = ""):
        """메인 화면이 아닌데 점검자도 이 숙제도 모르는 화면 — 열린 지도, 글자 없는 전환 장면·못 넘기는 영상."""
        bot, c = self.bot, self.c
        if self.has("mq_map_tabs", gd.text("arbeit_tab")):
            # 넘기기 글자를 누르는 순간 대화가 끝나면 그 자리의 미니맵이 눌려 지도가 열린다
            self.did("열린 지도 닫기")
            bot.click(gd.point("mq_map_close"))
            bot.sleep(1.5)
            return None
        self.unknown_since = self.unknown_since or time.monotonic()
        gone = time.monotonic() - self.unknown_since
        if gone > c["unknown"]:
            raise NotSeen(f"메인 퀘스트: 모르는 화면({what})이 {c['unknown']:.0f}초째 → {bot.snapshot('mainquest').name}")
        self.moved = time.monotonic()  # 영상은 몇 분 간다 — '오래 그대로' 로 세지 않고 위 상한으로만
        if gone > c["press_after"] and int(gone - c["press_after"]) // c["press_every"] >= self.pressed:
            # 버튼 없는 영상(자막만): 화면을 길게 누르면 넘어가는 것이 있다 (드릴 입장 컷신). 안 넘어가면 끝날 때까지 기다린다
            self.pressed += 1
            bot.log.info(f"메인 퀘스트: 버튼 없는 화면 {gone:.0f}초 → 길게 눌러 봄 ({self.pressed}번째)")
            bot.long_press(*gd.point("screen_center"), bot.cfg["drill"]["scene_press"])
        bot.sleep(1)
        return None

    def quiet_check(self, where: str) -> None:
        if time.monotonic() - self.moved > self.c["quiet"]:
            raise StepTimeout(f"메인 퀘스트: {self.c['quiet']:.0f}초 동안 그대로 ({where}) → {self.bot.snapshot('mainquest').name}")


def run(bot: Bot, cfg: dict) -> str:
    c = cfg["mainquest"]
    if not bot.state.available():
        raise RuntimeError("메인 퀘스트 진행은 CLI(커넥터)가 필요함 — 지금 퀘스트와 대화·연출 상태를 CLI 로 본다")
    walk = Walk(bot, c)
    # NPC 대화는 이 숙제 몫이다 (점검자에 Ctx quest 로 맡긴다) — 끼어들기(monitor.interrupts)가 먼저 잡으면 NPC 메뉴에서
    # 퀘스트 항목 대신 '대화 종료' 를 눌러 제자리걸음한다 (2026-12-17 '눈보라 치는 계곡' 에서 두 캐릭터가 멈춤)
    with bot.npc_talk():
        while True:
            done = walk.tick()
            if done:
                bot.verified = True
                return done


def verify(bot: Bot, cfg: dict) -> bool:
    """CLI 목록에도, 퀘스트 창 메인 탭에도 스토리 퀘스트가 없으면 끝난 것 (시작 전 퀘스트는 CLI 목록에 없다)."""
    if story(bot, cfg["mainquest"]):
        return False
    walk = Walk(bot, cfg["mainquest"])
    try:
        return walk.story_card(walk.cards()) is None
    finally:
        bot.to_main()
