"""흩어진 물길 투창병 속성 패턴 — 내게 대상 표시가 붙으면 같은 속성 주술사 옆으로 WASD 로 간다 (상태는 mabi/spear.py).
비틀린 송곳니의 격류도 여기서 피한다 (SpearDodge.rift — 격류가 가는 쪽 면의 균열을 밟아 격류 뒤로).

이 어비스만의 예외다. 어비스 판 진행(abyss.play)이 기다리는 사이 패킷이 깨우면 부른다.
1. 같은 속성 주술사 옆 (주술사에서 가운데 쪽으로 1.5) 으로 이동. 도착은 1칸 안 — 투창 범위 반지름이 약 2.5 라 주술사가 들어간다.
2. 파훼(그 주술사 보호막 깨짐)를 볼 때까지 제자리를 지킨다 — 가만히 있으면 자동 전투·어그로가 끌고 가므로 짧게 움찔거리고,
   밀려나면 다시 들어간다 (사용자). 못 깨면 10초마다 같은 속성을 다시 던지니 계속 지킨다 (상한 HOLD).
   먼저 떠나지 않는다 — 몬스터 길막·후딜 큰 스킬로 늦게 닿을 수 있다 (2026-11-03 사용자).
3. 깨지면 투창병 근처로 돌아간다 (사용자: 돌아가는 건 파훼했을 때). 돌아오면 Space 로 바로 전투로 (사용자 11-19 — 아무 것도 안 하는 상태의 Space 는 지금 '목표' 진행).
W·D 가 맵에서 어느 쪽인지는 W 를 잠깐 눌러 실제로 간 방향으로 잰다 (SpearDodge.aim — 맵 진입·부활·보스 등장 연출 뒤).
카메라를 돌려 맞추지 않는다 — 자동 카메라일 때만 수동으로 바꾼다.
키를 떼도 위치 읽기가 늦어 약 1.5칸 더 가므로 지금 속도 × LAG 만큼 앞에서 뗀다 (11-02 실측 초당 5.5칸, 수도사 이속 버프 때 ~7.9).
게임 키만 누른다 — 패킷은 보내지 않는다.
"""
import ctypes
import math
import random
import time

from .. import keys
from ..bot import Bot
from ..spear import WAVE_DELAY, WAVE_SECS, SpearState, along, exits, wave_line
from ..tictactoe import O_AT, O_WINDOW
from . import scenes

TOL = 1.0          # 도착 (목표점에서)
NEAR_SPEAR = 4.0   # 투창병 근처
HOLD = 25.0        # 대상 표시 뒤 이만큼 지나도 못 깨면 포기
SPEED = 5.5        # 보통 이동 속도 (칸/초). 이동 중엔 실제 속도로
LAG = 0.22
GO_LIMIT = 8.0     # 한 번 가는 데 상한 (가장 먼 주술사가 약 24칸)
# W·D 가 가는 맵 방향 (W, D) — 재기 전에 쓰는 값. 카메라를 캐릭터 뒤로 맞췄을 때 W = +Y, D = +X (11-02 실측).
# 예전엔 이 값에 맞추려고 카메라를 자동으로 몇 초 돌렸다가 수동으로 고정했는데, 그 몇 초 동안 캐릭터가 보는 쪽으로 굳어
# 보스방 틱택토에서 키 방향이 135~171° 틀어진 채 칸에 못 갔다 (12-09 테스터 제보) → 이제 W 를 눌러 실제 방향을 잰다 (aim)
CALIB = ((0.0, 1.0), (1.0, 0.0))
CAMERA_WAIT = 2.0  # 맵에 들어오고 적어도 이만큼 뒤, 내 캐릭터가 움직이기 시작하면 방향을 잰다 (조작을 받는다)
CAMERA_LATE = 8.0  # 움직임을 못 봐도 들어오고 이만큼 지나면 잰다
CAMERA_MOVED = 1.0  # 맵에 들어와 처음 받은 내 자리에서 이만큼 넘게 가면 움직이기 시작한 것
CAMERA_ICON_MIN = 0.7   # 카메라 아이콘 그림 점수가 이보다 낮으면 모름 (HUD 가 없을 때 등)
CAMERA_ICON_GAP = 0.15  # 수동·자동 두 그림 점수가 이만큼은 벌어져야 한쪽으로 본다 (서로 다른 쪽엔 0.5 안팎)
CAMERA_SWITCH = 0.5     # 자동 → 수동으로 바꾸고 아이콘을 다시 보기까지
AIM_PRESS = 0.7    # 방향 잴 때 W 를 누르는 초 (약 3.9칸)
AIM_SETTLE = 0.45  # 뗀 뒤 자리가 따라오길 기다리는 초 (위치 읽기가 늦다 — LAG 와 같은 까닭)
AIM_TICK = 0.05    # 누르는 동안 패킷 내 자리를 보는 간격
AIM_SKIP = 0.2     # 누르고 이만큼은 앞 움직임(나침반 자동 이동)이 남아 있어 재는 데서 뺀다
AIM_MOVE = 1.0     # (누른 직후를 뺀) 이만큼 넘게 가야 잰 것으로 (막혔거나 밀리는 중이면 다시)
AIM_RETRY = 3.0    # 못 쟀으면 이만큼 뒤 다시
AIM_TRIES = 3      # 연달아 이만큼 못 재면 이 맵(이번 부활)에선 그만 — 앞 값 그대로
AIM_REVIVE = 2.0   # 쓰러졌다 일어나고 이만큼 뒤 다시 잰다
QUEST_AT = (8, 52)  # '퀘스트 +' 머리 그림 왼쪽 위 → 추적 칸 첫 퀘스트 제목 끝쪽 (제목은 오른쪽 맞춤이라 길이와 상관없이 글자 위)
# 보스 등장 연출 넘기기는 tasks/scenes (어비스·레이드 '연출은 항상 스킵' 과 같이 쓴다)
SCENE_SPOT_AFTER, SCENE_SKIP_XY = scenes.SPOT_AFTER, scenes.SKIP_XY
# 격류 피하기 (사용자 11-19: 격류가 가운데를 넘었거나 캐릭터 가까이 왔을 때 가까운 균열로 — 일찍 타면 건너편이 아직 격류)
NEAR_HIT = 6.0    # 격류 앞머리가 이만큼 가까이 오면 균열로 출발 (가운데 전이라도)
NEAR_STEP = 2.5   # 균열 앞에서 기다리는데 격류가 이만큼 붙으면 가운데 전이라도 밟는다 (밀리며 맞느니)
RIFT_STAGE = 5.0  # 가운데 전에 균열에 닿으면 이만큼 안쪽에서 기다린다 (밟히는 범위를 아직 못 재서 넉넉히)
RIFT_TOL = 0.5
RIFT_OFF = 5.0    # 넘어온 균열에서 송곳니 쪽으로 비켜 서는 칸 — 그 위에서 싸우다 밀리면 재사용 대기(5초)가 끝나자마자 다시
                  # 옮겨진다 (11-19 16:14:05 넘어간 쪽에 송곳니가 있어 균열 위에서 싸움 — 사용자)
RIFT_WAIT = 1.5   # 균열 자리에 닿고 넘어가길 기다리는 초 — 안 넘어가면 같은 면 다른 균열로
TURN_SEG = 0.3    # 같은 키를 이만큼 넘게 누른 동안 간 방향을 키 방향과 견준다 (카메라 틀어짐 재기)
TURN_MOVE = 1.0   # 그동안 이만큼 넘게 가야 잰다 (서 있거나 막힌 때는 빼고)
TURN_WARN = 30.0  # 어긋남(가운데 값)이 이보다 크면 카메라가 틀어진 것으로 남긴다 (도)


def camera_mode(bot: Bot, frame=None) -> str | None:
    """오른쪽 위 카메라 아이콘으로 본 지금 카메라 — "manual"(카메라에 손가락) · "auto"(카메라만) · None(모름)."""
    frame = bot.frame() if frame is None else frame
    score = {}
    for mode in ("manual", "auto"):
        name = bot.ui.get(f"camera_{mode}", f"camera_{mode}")
        m = bot.vision.best(frame, name) if bot.vision.has(name) else None
        score[mode] = float(m.score) if m else 0.0
    top = max(score, key=score.get)
    if score[top] < CAMERA_ICON_MIN or score[top] - min(score.values()) < CAMERA_ICON_GAP:
        return None
    return top


class _Trail:
    """이동하며 본 내 자리 — 처음·지금 자리와 간 길. 못 갔을 때 왜인지(둘레를 돎·막힘) 남기려고.
    같은 키를 누른 토막마다 실제로 간 방향이 키 방향에서 몇 도 어긋났는지도 모은다 (turns) — 카메라가 틀어지면
    모든 토막이 비슷한 각도로 어긋난다 (2026-11-26 16:15 물결 격류에서 세 번 연달아 목표에서 멀어짐 — 사용자 '카메라가 뒤틀린 듯')."""

    def __init__(self):
        self.start = self.last = None
        self.path = 0.0
        self.turns: list[float] = []
        self._seg = None  # (누른 키, 시작 시각, 시작 자리)

    def keys(self, held: tuple, p, now: float, want) -> None:
        """누른 키가 바뀌는 순간 — 앞 토막이 TURN_SEG 넘고 TURN_MOVE 넘게 갔으면 키 방향(want(키))과 간 방향의 각도 차를 남긴다."""
        seg = self._seg
        if seg and seg[0] == held:
            return
        if seg and seg[0] and p and now - seg[1] >= TURN_SEG:
            mx, my = p[0] - seg[2][0], p[1] - seg[2][1]
            w = want(seg[0])
            if w and math.hypot(mx, my) >= TURN_MOVE:
                d = math.degrees(math.atan2(my, mx) - math.atan2(w[1], w[0]))
                self.turns.append((d + 180) % 360 - 180)
        self._seg = (held, now, p) if p else None

    def turn(self) -> float | None:
        """잰 어긋남의 가운데 값 (도, + 는 반시계). 못 쟀으면 None."""
        if not self.turns:
            return None
        t = sorted(self.turns)
        return t[len(t) // 2]

    def add(self, p) -> None:
        if self.last is None:
            self.start = p
        else:
            self.path += math.dist(p, self.last)
        self.last = p

    def text(self, target) -> str:
        gain = math.dist(target, self.start) - math.dist(target, self.last)
        return f"남은 {math.dist(target, self.last):.1f}칸 · 간 길 {self.path:.1f}칸 · 가까워진 {gain:.1f}칸"


def _per_map(name: str):
    """이 맵에서 한 번 한 일 (맵 진입 시각) — 판 진행을 다시 부를 때마다 SpearDodge 가 새로 생겨도 이어지게
    맵 상태(SpearState)에 둔다. 클리어 뒤 보상 화면에서 판 진행을 다시 불러 보스방 카메라를 또 돌렸다 (11-03 19:26)."""
    return property(lambda self: getattr(self.bot.packets.spear, name, 0.0),
                    lambda self, v: setattr(self.bot.packets.spear, name, v))


class _MapScene:
    """SceneSkip 이 넘겨 본 것을 맵 상태(SpearState)에 둔다 — SpearDodge 의 scene_seen·scene_tried 그대로."""

    def __init__(self, dodge):
        object.__setattr__(self, "_d", dodge)

    def __getattr__(self, name):
        return getattr(self._d, name)

    def __setattr__(self, name, v):
        setattr(self._d, name, v)


class SpearDodge:
    quest_spear = _per_map("quest_spear")   # 투창 패턴이 끝나 추적 칸을 눌렀나
    quest_fang = _per_map("quest_fang")     # 송곳니가 쓰러져 추적 칸을 눌렀나
    scene_tried = _per_map("scene_tried")   # 보스 등장 연출을 넘겨 봤나 (넘기기를 눌렀다)
    scene_seen = _per_map("scene_seen")     # 넘기기 버튼을 찾아본 연출 (그 연출이 시작된 때)

    scene_off = False  # 판 전체의 연출 넘기기(Repeat.scenes)가 맡으면 True

    def __init__(self, bot: Bot):
        self.bot = bot
        self.scenes = scenes.SceneSkip(bot, "물결: 보스 등장 연출", boss_only=True, once_per_map=True,
                                       state=_MapScene(self), tag="spear_scene")
        self._calib = None  # 시험이 직접 넣는 값 — 없으면 이 맵에서 잰 값(SpearState.calib), 그것도 없으면 CALIB
        self._cli_pos, self._cli_at = None, -1e9  # pos_loose 가 CLI 로 본 내 자리

    @property
    def st(self) -> SpearState:
        return self.bot.packets.spear

    @property
    def calib(self):
        """W·D 가 가는 맵 방향 — 이 맵에서 잰 값 (판 진행을 다시 불러 SpearDodge 가 새로 생겨도 이어진다)."""
        if self._calib:
            return self._calib
        st = getattr(getattr(self.bot, "packets", None), "spear", None)
        return (st.calib if isinstance(st, SpearState) else None) or CALIB

    @calib.setter
    def calib(self, v) -> None:
        self._calib = v

    def wanted(self) -> bool:
        """지금 맡을 일이 있나 — 내가 투창 대상이거나 틱택토 O 담당, 비틀린 송곳니 격류가 나옴."""
        st = getattr(self.bot.packets, "spear", None)
        if not isinstance(st, SpearState) or not st.active:
            return False
        if self.aim_due() or self.scene_due() or self.quest_due():
            return True
        if st.ttt.due() or st.wave_due():
            return True
        if st.finished:
            return False
        return st.due()

    def aim_due(self) -> bool:
        """W 를 눌러 이동 방향을 잴 때 — 이 맵에서 아직 안 쟀거나, 쓰러졌다 일어났거나 (시점이 뒤틀릴 수 있다 — 사용자),
        보스 등장 연출이 끝난 뒤 한 번 (보스방 틱택토가 이 값을 쓴다). 연출·로딩·쓰러짐 중엔 안 잰다.
        맵 진입 패킷은 로딩 화면이 걷히기 전에 와서 바로 누르면 키를 못 받을 때가 있었다 (11-19) — 내 캐릭터가
        움직이기 시작한 뒤(= 조작을 받는다), 못 봐도 CAMERA_LATE 뒤에."""
        s, st = self.bot.packets.state, self.st
        if not s.entered_at or s.loading or s.cutscene:
            return False
        now = time.monotonic()
        if s.dead:
            st.aim_dead = now
            return False
        if st.aim_fails and now - st.aim_fail_at < AIM_RETRY:
            return False
        if not st.aim_at:
            since = now - s.entered_at
            return since > CAMERA_WAIT and (self.moved_since_entry() or since > CAMERA_LATE)
        if st.aim_dead > st.aim_at:
            return now - st.aim_dead > AIM_REVIVE
        return bool(s.boss_scene) and not st.aim_boss

    def moved_since_entry(self) -> bool:
        """맵에 들어와 내 캐릭터가 움직이기 시작했나 — 패킷 내 이동으로, 들어와 처음 받은 자리에서 CAMERA_MOVED 넘게."""
        s = self.bot.packets.state
        p = self.st.pos.get(s.me) if s.me is not None else None
        if not p or p[2] < s.entered_at:
            return False
        start = getattr(self.st, "camera_from", None)
        if not start or start[0] != s.entered_at:
            self.st.camera_from = (s.entered_at, p[0], p[1])
            return False
        return abs(p[0] - start[1]) + abs(p[1] - start[2]) > CAMERA_MOVED

    def aim(self) -> None:
        """자동 카메라면 수동으로 바꾸고 (카메라를 돌려 맞추지는 않는다), W 를 AIM_PRESS 초 눌러 실제로 간 쪽을 W 로,
        그 오른쪽 90° 를 D 로 둔다. 이동 키를 누르면 나침반 자동 이동(목표 진행)이 끊기므로 재고 나면 바로 퀘스트 추적 칸을
        눌러 목표 진행으로 돌아간다 (사용자 12-09). 못 쟀으면 (막힘·밀림) AIM_RETRY 뒤 다시, AIM_TRIES 번 연달아 못 재면 그만."""
        st, s, bot = self.st, self.bot.packets.state, self.bot
        self.manual_camera(keys.of(bot, "camera"))
        # 누르는 동안 패킷 내 자리를 계속 본다 — CLI 자리는 늦게 바뀌어 누르기 전·뗀 뒤를 CLI 로 읽으면 0.1~0.5칸으로
        # 나와 세 번 다 못 쟀다 (12-09 21:10 함께하기). 누른 직후는 앞 움직임이 남아 빼고 (AIM_SKIP), 뗀 뒤 멈춘 자리까지.
        seen: list[tuple[float, float]] = []
        n_press, n_skip = round(AIM_PRESS / AIM_TICK), round(AIM_SKIP / AIM_TICK)

        def look(i: int) -> None:
            q = st.where(s.me, 0.3)
            if q and i >= n_skip and (not seen or q != seen[-1]):
                seen.append(q)
        pre = st.where(s.me, 3.0) or self.my_pos(fresh=True)
        bot.input.hold(("w",))
        for i in range(n_press):
            time.sleep(AIM_TICK)
            look(i)
        bot.input.hold(())
        for _ in range(round(AIM_SETTLE / AIM_TICK)):
            time.sleep(AIM_TICK)
            look(n_press)
        if len(seen) >= 2:
            p0, p1 = seen[0], seen[-1]
        else:  # 패킷 자리가 모자라면 누르기 전 자리 → 지금 자리 (CLI 가 늦으면 못 잰 것으로 나온다)
            p0, p1 = pre, (seen[-1] if seen else self.my_pos(fresh=True))
        now = time.monotonic()
        moved = math.dist(p0, p1) if p0 and p1 else 0.0
        if moved < AIM_MOVE:
            st.aim_fails += 1
            st.aim_fail_at = now
            give_up = st.aim_fails >= AIM_TRIES
            if give_up:
                st.aim_at, st.aim_fails = now, 0
                st.aim_boss = now if s.boss_scene else st.aim_boss
            bot.log.warning(f"방향 재기: W 로 {moved:.1f}칸밖에 못 감 (막힘·밀림) — "
                            + ("그만두고 앞 값 그대로" if give_up else f"{AIM_RETRY:.0f}초 뒤 다시"))
        else:
            ux, uy = (p1[0] - p0[0]) / moved, (p1[1] - p0[1]) / moved
            st.calib = ((ux, uy), (uy, -ux))  # D = W 에서 시계 방향 90°
            st.aim_at, st.aim_fails = now, 0
            st.aim_boss = now if s.boss_scene else st.aim_boss  # 못 쟀으면 보스방에서도 다시 잰다
            off = (math.degrees(math.atan2(uy, ux) - math.atan2(CALIB[0][1], CALIB[0][0])) + 180) % 360 - 180
            bot.log.info(f"방향 재기: W = ({ux:+.2f}, {uy:+.2f}) · 카메라를 캐릭터 뒤로 맞췄을 때보다 {off:+.0f}° · "
                         f"{moved:.1f}칸")
        self.resume("방향 재기")

    def manual_camera(self, key: str) -> None:
        """자동 카메라는 캐릭터가 돌 때마다 같이 돌아 잰 방향이 무너진다 — 오른쪽 위 아이콘이 자동이면 카메라 키(옵션의
        수동 / 자동 카메라 토글, 게임 기본 End)를 한 번 눌러 수동으로 해 둔다 (사용자 11-19·12-09). 아이콘을 모르면 그대로 둔다."""
        if camera_mode(self.bot) != "auto":
            return
        self.bot.log.info(f"카메라: 자동 카메라라 {key.upper()} 를 눌러 수동으로 바꿈")
        self.bot.key(key)
        time.sleep(CAMERA_SWITCH)
        if camera_mode(self.bot) == "auto":
            self.bot.log.warning("카메라: 눌렀는데도 자동 카메라로 보임")

    def scene_due(self) -> bool:
        """보스 등장 연출 중이고 이 맵에서 아직 안 넘겼다. 물결은 어차피 게임을 앞에 두고 돌아 넘겨도 된다 (사용자 11-03)
        — 다른 어비스는 '연출은 항상 스킵' 을 켰을 때만 넘긴다 (Repeat.scenes — 켰으면 그쪽이 맡아 여기선 안 본다)."""
        return not self.scene_off and self.scenes.due()

    def skip_scene(self) -> None:
        """'장면 넘기기' 를 누르고 연출이 끝나는지(패킷 cutscene.end·abort) 본다 (scenes.SceneSkip — 한 맵에 한 번)."""
        self.scenes.run()

    def run(self) -> None:
        st = self.st
        if self.scene_due():
            self._with_focus(self.skip_scene)
            return
        if self.aim_due():  # 패턴 이동보다 먼저 — 그 이동이 이 값을 쓴다. 재고 나면 추적 칸까지 누른다 (aim)
            self._with_focus(self.aim)
            return
        if self.quest_due():
            self.resume("투창 패턴 끝" if self.quest_spear != self.bot.packets.state.entered_at else "송곳니 쓰러짐")
            return
        if st.wave_due():
            w = st.take_wave()
            if w:
                self.rift(w)  # 움직일 때만 게임 창을 앞으로
            self.resume("격류")
            return
        if st.ttt.due():
            job = st.ttt.take(self.my_pos())  # 크게 차이 나지 않으면 가까운 칸
            if job:
                self._with_focus(lambda: self.tictactoe(job))
            return
        job = st.take()
        if job is None:
            self.bot.log.info("투창 대상이지만 속성이나 그 주술사를 모름 (맵에 들어온 뒤 소환을 못 봄) — 움직이지 않음")
        else:
            self._with_focus(lambda: self.dodge(job))
        self.resume("투창")

    # ── 순서 ──
    def dodge(self, job: dict) -> None:
        x, y = job["x"], job["y"]
        target = (x - math.copysign(1.5, x), y)
        t0, so = job["at"], job["shaman"]
        done = lambda: self.st.broken_since(so, t0)
        until = t0 + HOLD
        self.bot.log.info(f"투창 패턴: {job['attr']} 주술사 ({x:.0f}, {y:.0f}) 옆 {target[0]:.1f}, {target[1]:.1f} 로 이동")
        self.go(target, TOL, min(until, time.monotonic() + GO_LIMIT), done)
        # 파훼를 볼 때까지 붙어 있는다 — 길막·후딜 큰 스킬로 늦게 닿을 수 있어 먼저 떠나지 않는다 (사용자)
        self.hold(target, until, done)
        if not done():
            self.bot.log.info(f"투창 패턴: {HOLD:.0f}초 동안 파훼 못 봄 — 투창병 쪽으로")
        if self.ok():
            self.go(self.st.spear_home(), NEAR_SPEAR, time.monotonic() + GO_LIMIT, lambda: False)

    def tictactoe(self, job: dict) -> None:
        """틱택토 O 담당 — 차례 시작 5초 안에 고른 칸 가운데로 가서, 보스가 O 를 새기러 올 때까지 그 칸에서 버틴다
        (밀려나면 다시 들어간다). 보스는 5초 때 담당이 서 있는 자리로 가므로 늦으면 엉뚱한 칸에 O 가 생긴다 (사용자)."""
        ttt = self.st.ttt
        target, t0 = (job["x"], job["y"]), job["at"]
        done = lambda: ttt.resolved
        near = job.get("near")
        at = f"({near[0]:.0f}, {near[1]:.1f})" if near else "모름"
        self.bot.log.info(f"틱택토: O 담당 → 칸 {job['cell']} ({target[0]:.0f}, {target[1]:.1f}) 로 이동 · 판 {ttt.text()}"
                          f" · 내 자리 {at} · 차례 시작 {time.monotonic() - t0:.1f}초 뒤 출발")
        if self.go(target, TOL, t0 + O_AT, done, pattern=False):
            self.bot.log.info(f"틱택토: 칸 도착 (차례 시작 {time.monotonic() - t0:.1f}초)")
        elif not done():
            self.bot.log.warning(f"틱택토: {O_AT:.0f}초 안에 칸에 못 감 — 그래도 버팀")
        self.hold(target, t0 + O_WINDOW[1], done, pattern=False)
        if not done():
            self.bot.log.info("틱택토: 보스가 O 를 새기러 오는 것을 못 봄")

    def rift(self, w: dict) -> None:
        """격류 피하기 (사용자 11-19: 격류가 나오면 시작해 균열을 탔거나 송곳니가 쓰러지면 끝).
        앞머리가 가운데를 넘거나 내 가까이(NEAR_HIT) 올 때까지는 자동 전투 그대로 두고 (게임 창도 앞으로 안 가져온다),
        그때 격류가 가는 쪽 면의 균열 가운데 가까운 것으로 간다. 가운데 전이면 균열 앞(RIFT_STAGE)에서 기다렸다가
        가운데를 넘거나 거기까지 격류가 붙으면(NEAR_STEP) 밟는다 — 일찍 타면 건너편이 아직 격류다.
        그 밖에 쓰러짐·맵 떠남·로딩, 격류가 끝까지 감에도 그만둔다."""
        st, bot = self.st, self.bot
        if not st.rifts():
            bot.log.info("격류: 균열이 안 보임 (패킷) — 움직이지 않음")
            return
        end = w["at"] + WAVE_DELAY + WAVE_SECS + 1.0
        over = lambda: self._rift_over(w, end)
        while not over():
            bot.check_stop()
            if self._rift_time(w, NEAR_HIT):
                break
            time.sleep(0.1)
        if not over():
            self._with_focus(lambda: self._rift_move(w, end, over))
        self._rift_end(w)

    def _rift_over(self, w: dict, end: float) -> bool:
        st = self.st
        return st.warped_at > w["at"] or bool(st.fang_down) or not self.ok(pattern=False) or time.monotonic() > end

    def _rift_time(self, w: dict, near: float | None) -> bool:
        """격류 앞머리가 가운데를 넘었거나 내 near 칸 안으로 왔다 (이미 나를 덮쳐 밀고 있어도). near None 이면 가운데만."""
        start, u, length, front = wave_line(w, time.monotonic())
        if front >= length / 2:
            return True
        p = self.pos_loose() if near is not None else None
        return p is not None and along(p, start, u) - front <= near

    def _rift_move(self, w: dict, end: float, over) -> None:
        st, bot = self.st, self.bot
        start, u, length, front = wave_line(w, time.monotonic())
        me = self.my_pos()
        if not me:
            bot.log.info("격류: 내 자리를 모름 — 움직이지 않음")
            return
        outs = exits(start, u, length, st.rifts()) or exits(start, u, length)  # 패킷으로 본 균열, 없으면 정해 둔 자리
        outs.sort(key=lambda r: math.dist(r, me))
        bot.log.info(f"격류: ({start[0]:.0f}, {start[1]:.0f}) 에서 옴 · {front / length * 100:.0f}% · "
                     f"나와 {along(me, start, u) - front:.1f}칸 → 균열 ({outs[0][0]:.0f}, {outs[0][1]:.0f}) 로 "
                     f"(나온 지 {time.monotonic() - w['at']:.1f}초)")
        if not self._rift_time(w, None):  # 가운데 전 — 격류에 붙어 있어도 일단 앞질러 균열 앞에서 기다린다
            stage = (outs[0][0] - u[0] * RIFT_STAGE, outs[0][1] - u[1] * RIFT_STAGE)
            self.go(stage, TOL, end, lambda: over() or self._rift_time(w, None), pattern=False)
            self.hold(stage, end, lambda: over() or self._rift_time(w, NEAR_STEP), pattern=False)
        for r in outs:
            if over():
                break
            self.go(r, RIFT_TOL, min(end, time.monotonic() + GO_LIMIT), over, pattern=False)
            bot.input.hold(())
            stop = time.monotonic() + RIFT_WAIT
            while time.monotonic() < stop and not over():
                time.sleep(0.05)
            if not over():
                bot.log.info(f"격류: 균열 ({r[0]:.0f}, {r[1]:.0f}) 에 닿았는데 안 넘어감 — 같은 면 다른 균열로")
        if st.warped_at > w["at"] and self.ok(pattern=False):
            self._step_off(u)

    def quest_due(self) -> bool:
        """투창 패턴이 끝났거나(주술사 모두 쓰러짐) 송곳니가 쓰러졌는데 이 맵에서 아직 추적 칸을 안 눌렀다."""
        s = self.bot.packets.state
        if not s.entered_at or s.loading or s.dead or s.cutscene or not self.st.active:
            return False
        return ((self.st.finished and self.quest_spear != s.entered_at)
                or (self.st.fang_down and self.quest_fang != s.entered_at))

    def resume(self, why: str) -> None:
        """오른쪽 퀘스트 추적 칸의 첫 퀘스트('흩어진 물길 클리어')를 눌러 목표 진행으로 돌아간다 (사용자 11-19).
        투창·격류 처리가 끝나면 — 해냈든 그만뒀든 —, 그리고 투창 패턴이 끝나거나 송곳니가 쓰러지면 누른다.
        Space(메인 버튼)는 이때 아무 일도 안 했고 (11-19 17:00), 게임 조작키에도 추적 퀘스트를 진행하는 키는 없다
        (ControlKey 목록 — 추적 칸 위아래 고르기뿐). 쓰러졌거나 맵을 떠났으면 안 누른다. 사용자가 멈춰 예외로 빠져나갈 때도 안 누른다."""
        st, s, bot = self.st, self.bot.packets.state, self.bot
        if st.finished:
            self.quest_spear = s.entered_at
        if st.fang_down:
            self.quest_fang = s.entered_at
        if not self.ok(pattern=False):
            return
        m = bot.vision.find(bot.frame(), bot.ui.get("quest_tracker", "quest_tracker"))
        if m is None:
            bot.log.info(f"물길: {why} 뒤 — 퀘스트 추적 칸이 안 보여 못 누름")
            return
        bot.log.info(f"물길: {why} 뒤 — 퀘스트 추적 칸을 눌러 목표 진행")
        bot.click_xy(m.x + QUEST_AT[0], m.y + QUEST_AT[1])

    def _step_off(self, u) -> None:
        """넘어온 균열에서 비켜 선다. 송곳니 쪽으로 RIFT_OFF 칸 (사용자 11-19) — 자동 전투가 균열 위가 아니라 그 앞에서 이어진다.
        송곳니가 가장자리 쪽이거나 자리를 모르면 격류가 간 쪽(안쪽)으로. 격류 앞머리는 가운데 너머라 이 근처는 비어 있다."""
        time.sleep(0.3)  # 옮겨진 자리가 오길 (순간이동 패킷·CLI)
        p = self.my_pos(fresh=True)
        if not p:
            return
        d, boss = u, self.st.where(self.st.fang, 30.0)  # 송곳니는 서 있으면 자리를 안 보낸다 (녹화: 최대 9초 틈)
        if boss and math.dist(boss, p) > 1.0:
            n = math.dist(boss, p)
            b = ((boss[0] - p[0]) / n, (boss[1] - p[1]) / n)
            if b[0] * u[0] + b[1] * u[1] > 0.3:  # 안쪽으로 가는 쪽일 때만
                d = b
        self.go((p[0] + d[0] * RIFT_OFF, p[1] + d[1] * RIFT_OFF), TOL, time.monotonic() + 3.0, lambda: False,
                pattern=False)

    def _rift_end(self, w: dict) -> None:
        st = self.st
        _, _, length, front = wave_line(w, time.monotonic())
        at = f"격류 {front / length * 100:.0f}% · 나온 지 {time.monotonic() - w['at']:.1f}초"
        if st.warped_at > w["at"]:
            self.bot.log.info(f"격류: 균열로 넘어감 ({at})")
        elif st.fang_down:
            self.bot.log.info(f"격류: 송곳니가 쓰러짐 — 그만둠 ({at})")
        elif not self.ok(pattern=False):
            self.bot.log.info(f"격류: 쓰러졌거나 맵을 떠남 — 그만둠 ({at})")
        else:
            self.bot.log.warning(f"격류: 균열로 못 넘어감 ({at})")

    def ok(self, pattern: bool = True) -> bool:
        """계속해도 되나 — 맵을 떠났거나 쓰러졌거나 (투창이면) 패턴이 끝났으면 그만둔다."""
        p = self.bot.packets
        return self.st.active and not (pattern and self.st.finished) and not p.state.loading and not p.state.dead

    def _with_focus(self, fn) -> None:
        """게임 창을 앞으로 (키를 누른 채 있어야 해서 뒤에서는 못 한다). 뒤에서 돌던 중이면 끝나고 원래 창을 돌려준다."""
        bot = self.bot
        prev = ctypes.windll.user32.GetForegroundWindow()
        behind = bot.background and not bot.window.is_foreground()
        bot.ensure_focus()
        if not bot.window.is_foreground() and not bot.input.dry_run:
            bot.log.warning("투창 패턴: 게임 창을 앞으로 가져오지 못해 움직이지 못함")
            return
        try:
            fn()
        finally:
            bot.input.hold(())
            if behind:
                bot.window.give_back(prev)

    # ── 자리 ──
    def my_pos(self, fresh: bool = False) -> tuple[float, float] | None:
        """내 자리 — 패킷(내 이동 메시지)이 0.25초 안이면 그것, 아니면 CLI."""
        if not fresh:
            p = self.st.where(self.bot.packets.state.me, 0.25)
            if p:
                return p
        env = self.bot.environment(max_age=0.0) or {}
        w = env.get("WorldPosition") or {}
        return (w["X"], w["Y"]) if "X" in w else None

    def pos_loose(self) -> tuple[float, float] | None:
        """기다리는 동안 내 자리 — 서 있으면 이동 패킷이 안 오므로 3초 안 패킷 자리, 없으면 CLI 를 0.5초에 한 번만."""
        p = self.st.where(self.bot.packets.state.me, 3.0)
        if p:
            return p
        now = time.monotonic()
        if now - self._cli_at > 0.5:
            self._cli_pos, self._cli_at = self.my_pos(fresh=True), now
        return self._cli_pos

    # ── 움직이기 ──
    def keys_toward(self, dx: float, dy: float) -> list[str]:
        """월드 방향 (dx, dy) 로 가는 키 — W·D 성분으로 나눠 큰 쪽, 둘 다 크면 대각선."""
        (wx, wy), (ex, ey) = self.calib
        det = wx * ey - wy * ex
        a, b = (dx * ey - dy * ex) / det, (wx * dy - wy * dx) / det
        m = max(abs(a), abs(b)) or 1
        ks = []
        if abs(a) > 0.4 * m:
            ks.append("w" if a > 0 else "s")
        if abs(b) > 0.4 * m:
            ks.append("d" if b > 0 else "a")
        return ks

    def key_dir(self, held) -> tuple[float, float] | None:
        """누른 키들이 가는 맵 방향 (calib 기준) — 키가 없거나 서로 지우면 None."""
        (wx, wy), (ex, ey) = self.calib
        v = {"w": (wx, wy), "s": (-wx, -wy), "d": (ex, ey), "a": (-ex, -ey)}
        x = sum(v[k][0] for k in held if k in v)
        y = sum(v[k][1] for k in held if k in v)
        return (x, y) if math.hypot(x, y) > 1e-6 else None

    def _report_turn(self, trail: _Trail, target) -> None:
        """이번 이동에서 잰 어긋남이 크면 남긴다 — 언제부터 틀어졌는지 앞뒤 로그(궁극기·쓰러짐·연출 …)와 견주려고.
        화면도 찍는다 (카메라가 어디를 보는지)."""
        d = trail.turn()
        if d is None or abs(d) <= TURN_WARN:
            return
        mode = camera_mode(self.bot)
        shot = self.bot.snapshot("spear_turn").name
        self.bot.log.warning(f"이동: 키 방향과 실제 간 방향이 약 {d:+.0f}° 어긋남 — 카메라가 틀어진 듯 "
                             f"(잰 {len(trail.turns)}번 · 카메라 {mode or '모름'} · 목표 ({target[0]:.1f}, {target[1]:.1f})) → {shot}")

    def go(self, target, tol: float, until: float, done, pattern: bool = True) -> bool:
        ok = self._go(target, tol, until, done, pattern, trail := _Trail())
        self._report_turn(trail, target)
        return ok

    def _go(self, target, tol: float, until: float, done, pattern: bool, trail: _Trail) -> bool:
        """target 까지 키를 누른 채 다시 보며 간다. 속도 × LAG 앞에서 떼고, 멈춘 자리가 모자라거나 지나쳤으면 짧게 다시.
        시간 안에 못 가면 간 길과 가까워진 만큼을 남긴다 — 많이 갔는데 안 가까워졌으면 키 방향이 틀어져 목표 둘레를 돈 것,
        조금밖에 못 갔으면 막힌 것 (11-24 테스터 제보 '뺑뺑이' — 전엔 투창 이동은 못 가도 아무것도 안 남았다)."""
        inp, fine, hist = self.bot.input, False, []
        t0 = time.monotonic()
        while time.monotonic() < until and not done() and self.ok(pattern):
            self.bot.check_stop()
            p = self.my_pos()
            if not p:
                time.sleep(0.05)
                continue
            trail.add(p)
            dx, dy = target[0] - p[0], target[1] - p[1]
            dist, now = math.hypot(dx, dy), time.monotonic()
            hist = [h for h in hist if now - h[0] < 0.6] + [(now, p)]
            speed = SPEED
            if inp.held and len(hist) >= 3 and now - hist[0][0] > 0.3:
                speed = math.dist(p, hist[0][1]) / (now - hist[0][0]) or SPEED
            lead = 0.0 if fine else min(2.5, max(0.6, speed * LAG))
            if dist <= tol + lead:
                trail.keys((), p, now, self.key_dir)
                inp.hold(())
                time.sleep(0.45)
                p = self.my_pos(fresh=True) or p
                trail.add(p)
                dist = math.dist(target, p)
                if dist <= tol + (0.3 if fine else 0):
                    return True
                fine, hist = True, []
                continue
            ks = tuple(self.keys_toward(dx, dy))
            trail.keys(ks, p, now, self.key_dir)
            inp.hold(ks)
            time.sleep(0.05)
        inp.hold(())
        trail.keys((), self.my_pos(), time.monotonic(), self.key_dir)
        if trail.start and time.monotonic() >= until and not done() and self.ok(pattern):
            self.bot.log.info(f"이동: ({target[0]:.1f}, {target[1]:.1f}) 에 {time.monotonic() - t0:.1f}초 안에 못 감 — "
                              f"{trail.text(target)}")
        return False

    def hold(self, target, until: float, done, pattern: bool = True) -> None:
        """파훼까지 제자리 — 벗어나면 다시 들어가고, 아니면 0.3초마다 짧게 움찔 (반대 키로 되돌림)."""
        inp, back = self.bot.input, {"w": "s", "s": "w", "a": "d", "d": "a"}
        pair = None
        while time.monotonic() < until and not done() and self.ok(pattern):
            self.bot.check_stop()
            p = self.my_pos()
            if p and math.dist(target, p) > TOL + 0.4:
                self.go(target, TOL, until, done, pattern)
                continue
            if pair:  # 앞에서 움찔한 반대쪽으로 되돌린다
                k, pair = pair, None
            else:
                k = random.choice("wsad")
                pair = back[k]
            inp.hold((k,))
            time.sleep(0.06)
            inp.hold(())
            time.sleep(0.25)
