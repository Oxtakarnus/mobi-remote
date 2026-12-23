"""판 안의 연출(컷신) 넘기기 — 흩어진 물길의 보스 등장 연출 넘기기(11-19, spear)와 어비스·레이드 '연출은 항상 스킵'
(사용자 11-30) 이 같이 쓴다.

연출은 패킷으로 안다 (cutscene.play → 끝은 cutscene.end·abort). 연출 패킷이 와도 화면에 연출이 뜨기까지 2초 넘게 걸리고
(11-19 13:30 블랙박스 — 1초 뒤엔 아직 평소 화면), 반투명 '장면 넘기기' 그림은 안 맞을 때가 있다 (14:00·14:11).
그래서 버튼이 보이면 그 버튼을, 안 보여도 HUD 가 사라진 지 SPOT_AFTER 초가 지났으면 연출 화면이 뜬 것으로 보고 버튼 자리를
누른다 (사용자 11-19 — 버튼을 찾기보다 그 자리를). 그 자리는 평소 화면에선 미니맵이라 HUD 가 보이는 동안은 누르지 않는다.
press 면 버튼이 끝내 안 보인 연출은 화면 가운데를 길게 누른다 — 나이트메어 드릴 첫 입장처럼 길게 눌러야 넘어가는 연출
(어비스 그 주 첫 입장 연출). 누른 뒤 안 끝나면 다시 (CLICKS 번까지). 넘겼는지는 패킷(연출 끝)으로 본다.
버튼을 못 찾은 연출은 그 연출만 넘어가고, 다음 연출이 오면 또 찾는다.
"""
from __future__ import annotations

import time
from types import SimpleNamespace

from .. import gamedata as gd
from ..bot import Bot

FIND = 10.0   # 연출 하나에 넘기기를 해 보는 상한 — 버튼이 늦게 뜰 때가 있다 (11-19 14:00 5초로는 못 찾음)
TAKES = 2.0   # 누른 뒤 연출이 끝나길(패킷) 기다리는 초 — 안 끝나면 다시 누른다
CLICKS = 3
DELAY = 0.5   # 처음 누를 땐 버튼을 보고(또는 버튼 자리를 누르기로 하고) 이만큼 더 기다린다 — 버튼이 막 뜬 때 누른 것이
# 클릭 효과는 났는데 안 먹었다 (11-19 16:26 '버튼 1.1초' 헛방, 같은 1.1초에 4번은 먹음 — 사용자 0.5초 늦추기)
# HUD 가 사라진 뒤 버튼이 뜨기까지 틈이 있다 (11-19 15:23 화면: 연출이 어둡게 시작해 0.3초 넘게 버튼 없음) — 그 틈에 버튼 자리를
# 누르면 안 먹고 TAKES 를 버린다 (15:07·15:18 첫 누름이 안 먹고 4초대 두 번째에 넘어감 — 이 틈으로 봄). 그래서 이만큼 HUD 가 없는데도
# 버튼이 안 보일 때만 버튼 자리를 누른다
SPOT_AFTER = 1.5
# '장면 넘기기' 자리 (기준 1920x1080, 11-19 13:30 버튼을 찾아 누른 자리). 평소 화면에선 미니맵 위라 HUD 가 사라진 뒤에만 누른다
SKIP_XY = (1805, 44)


class SceneSkip:
    """연출 넘기기 한 벌. due() 면 run().
    boss_only: 보스 등장 연출만 (모닥불 뒤 연출 — PacketState.boss_scene). once_per_map: 한 맵에서 한 번 누르면 그 뒤 연출은 둔다.
    press: 버튼이 안 보이는 연출은 길게 누른다. tag: 못 넘겼을 때 남기는 화면 이름. state: 넘겨 본 것을 둘 곳 (scene_seen 보고 넘긴 연출 · scene_tried 누른 맵) —
    판 진행이 다시 불릴 때마다 새로 만들어도 이어지게 맵 상태(SpearState)에 두는 쪽(spear)이 넘긴다."""

    def __init__(self, bot: Bot, label: str = "연출", boss_only: bool = False, once_per_map: bool = False,
                 press: bool = False, state=None, tag: str = "scene_skip"):
        self.bot, self.label, self.tag = bot, label, tag
        self.boss_only, self.once_per_map, self.press = boss_only, once_per_map, press
        self.state = state if state is not None else SimpleNamespace(scene_seen=0.0, scene_tried=0.0)

    def due(self, s=None) -> bool:
        """연출 중이고 이 연출은 아직 안 봤다 (s: 패킷 상태, 기본 지금)."""
        s = self.bot.packets.state if s is None else s
        if not (s.entered_at and s.cutscene) or self.state.scene_seen == s.changed_at.get("cutscene"):
            return False
        if self.boss_only and not s.boss_scene:
            return False
        return not (self.once_per_map and self.state.scene_tried == s.entered_at)

    def run(self) -> bool:
        """넘겨 본다. 연출이 끝났으면 True (넘겼거나 저절로 끝남)."""
        bot, st = self.bot, self.state
        p = bot.packets
        st.scene_seen = p.state.changed_at.get("cutscene", 0.0)
        start = time.monotonic()
        clicks = 0
        gone_at = None   # HUD 가 사라진 때 (연출 화면이 뜬 때)
        button = False   # 이 연출에서 버튼을 봤나 — 못 봤으면 길게 누르는 연출로 본다 (press)
        tries: list[str] = []  # 누른 것마다 '어떻게 몇 초' — 첫 번째가 안 먹은 까닭을 로그로 가리려고
        while p.state.cutscene and time.monotonic() < start + FIND and clicks < CLICKS:
            frame = bot.frame()
            hit = bot.skip_button(frame)
            if bot.at_main(frame):
                gone_at = None
            elif gone_at is None:
                gone_at = time.monotonic()
            if hit and hit[0] == "scene":
                where, how, button = hit[1], "버튼", True
            elif gone_at is not None and time.monotonic() - gone_at >= SPOT_AFTER:
                where, how = SKIP_XY, "버튼 자리"
                if self.press and clicks and not button:
                    where, how = None, "길게 누름"
            else:
                time.sleep(0.3)
                continue
            if not clicks:
                time.sleep(DELAY)
                if not p.state.cutscene:
                    break
            clicks += 1
            tries.append(f"{how} {time.monotonic() - start:.1f}초")
            st.scene_tried = p.state.entered_at
            if where is None:
                bot.long_press(*gd.point("screen_center"), bot.cfg["timing"]["scene_press"])
            else:
                bot.click(where)
            if bot.wait_packet(lambda s: not s.cutscene, TAKES):
                again = f" · {clicks}번 누름: {' → '.join(tries)}" if clicks > 1 else ""
                bot.log.info(f"{self.label} 넘김 ({tries[-1]} · 끝남 {time.monotonic() - start:.1f}초{again})")
                return True
        if not p.state.cutscene:
            if clicks:
                bot.log.info(f"{self.label} 넘김 ({clicks}번 누름 · 끝난 것은 화면으로)")
            return True
        if clicks:
            bot.log.warning(f"{self.label}: 넘기기를 {clicks}번 눌러도 이어짐 ({' → '.join(tries)}) → 끝나길 기다림 "
                            f"({bot.snapshot(self.tag).name})")
        else:
            bot.log.info(f"{self.label}: 넘기기 버튼을 못 찾음 — 끝나길 기다림 ({bot.snapshot(self.tag).name})")
        return False
