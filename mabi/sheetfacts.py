"""게임 시트에서 뽑는 작은 사실들 — 손으로 적어 두던 목록을 게임이 바뀌어도 맞게 (2026-11-30).

  member_missions  멤버십 전용 미션 제목 (일일·주간). 시트 DailyMission 행: S 제목 · S 종류(CharacterDailyMission·
                   AccountWeeklyMission) · S 설명 · U8 · FI · FI 멤버십(Membership 시트 행 id, 아니면 0) … (2026-11-30 실측 —
                   '밥 먹듯이 던전 탐험'·'든든한 식사'·'에린의 평화 지킴이'·'친절하시네요' 가 모험가 멤버십)
  board_scrolls    임무 게시판('<마을> 게시판' 상점)의 제작 스크롤 {마을: [{name, skill, level}]} — 사려면 생활 스킬 레벨이
                   있어야 한다 ('AboveLivingSkillLevel Blacksmithing 7'). 상점 시트 (2026-11-30 실측, 필드 이름은 게임 메타데이터):
                     NPCShop        S 이름 · FI NPC · VU n + FI×n 탭 · VI 우선순위 · 조건
                     NPCShopProduct FI 탭 · FI Preset · FI 랜덤 그룹 · S 제한 범위 · VU 제한 그룹 · VU 제한 개수 · 구입 조건 · 열림 조건
                     NPCShopProductPreset VU 화폐 · VI 값 · VI · S 보상 종류 · S 심볼 …
                     조건 = VU n × (S 종류 · VU m × S 인자)

결과는 데이터 폴더 cache\\sheetfacts.json 에 두고 시트 목차 stamp 나 FORMAT 이 바뀌면 다시 만든다.
configure 전이거나 시트를 못 읽으면 get 은 None — 쓰는 쪽은 예전 손 목록으로 간다.
"""
from __future__ import annotations

import threading
from pathlib import Path

from . import freedraw as F
from . import gamefiles as gf
from . import gamesheet as G

FORMAT = 2
BOARD_SUFFIX = " 게시판"
SCROLL_PREFIX = "제작 스크롤"
# 상점 조건의 생활 스킬 키 → CLI get_my_info LivingSkills 의 DisplayName (2026-11-30 실측)
LIVING_SKILL_KO = {"Handicraft": "핸디크래프트", "Blacksmithing": "대장 기술", "Carpentry": "목공", "MagicCraft": "매직 크래프트",
                   "HeavyArmoring": "중갑 제작", "LightArmoring": "경갑 제작", "Tailoring": "천옷 제작", "Cooking": "요리",
                   "Alchemy": "연금술", "Pharmacy": "물약 조제"}


def member_missions(sh: G.Sheets) -> list[str]:
    s = sh.sheet("DailyMission")
    out = []
    for i in range(s.count):
        r = s.reader(i)
        title = r.s()
        r.s(), r.s(), r.u8(), r.fi()
        if r.fi():
            out.append(title)
    return out


def _reqs(r: G.Reader) -> list[tuple[str, list[str]]]:
    return [(r.s(), [r.s() for _ in range(r.vu())]) for _ in range(r.vu())]


def _ids(sh: G.Sheets, name: str) -> list[int]:
    """행 번호 → 행 id (preload 가 행마다 FI 하나)."""
    s = sh.sheet(name)
    r = s.preload()
    return [r.fi() for _ in range(s.count)]


def board_scrolls(sh: G.Sheets) -> dict[str, list[dict]]:
    cons = F._consumables(sh)
    shop, pre_s, prod = sh.sheet("NPCShop"), sh.sheet("NPCShopProductPreset"), sh.sheet("NPCShopProduct")
    tabs: dict[int, str] = {}   # 게시판 상점의 탭 id → 마을
    for i in range(shop.count):
        r = shop.reader(i)
        name = r.s()
        r.fi()
        ts = [r.fi() for _ in range(r.vu())]
        if name.endswith(BOARD_SUFFIX):
            tabs.update({t: name[:-len(BOARD_SUFFIX)] for t in ts})
    presets = {}
    for i, pid in enumerate(_ids(sh, "NPCShopProductPreset")):
        r = pre_s.reader(i)
        r.vu(), r.vi(), r.vi()
        kind, ref = r.s(), r.s()
        if kind == "Consumable":
            presets[pid] = cons.get(F.symbol_id(ref), (ref,))[0]
    out: dict[str, list[dict]] = {}
    for i in range(prod.count):
        r = prod.reader(i)
        tab, preset = r.fi(), r.fi()
        if tab not in tabs:
            continue
        r.fi(), r.s(), r.vu(), r.vu()
        name = presets.get(preset) or ""
        if not name.startswith(SCROLL_PREFIX):
            continue
        need = next((ps for t, ps in _reqs(r) if t == "AboveLivingSkillLevel" and len(ps) >= 2), None)
        out.setdefault(tabs[tab], []).append({"name": name, "skill": LIVING_SKILL_KO.get(need[0], need[0]) if need else None,
                                              "level": int(need[1]) if need else 0})
    return out


def build(sh: G.Sheets) -> dict:
    return {"member_missions": member_missions(sh), "board_scrolls": board_scrolls(sh)}


_cache_dir: Path | None = None
_memo: tuple[list, dict | None] | None = None
_lock = threading.Lock()


def configure(cache_dir: Path | None) -> None:
    """둘 곳 (앱 시작 시 한 번). 정하지 않으면 get 은 None — 시험이 게임 파일에 닿지 않는다."""
    global _cache_dir, _memo
    _cache_dir, _memo = (Path(cache_dir) if cache_dir else None), None


def get(key: str):
    """사실 하나 (모르면 None). 게임 시트가 그대로면 한 번 읽은 것."""
    global _memo
    if _cache_dir is None:
        return None
    gdir = gf.game_dir()
    if gdir is None:
        return None
    try:
        cur = G.stamp(gdir)
    except OSError:
        return None
    with _lock:
        if _memo is None or _memo[0] != cur:
            v, _ = G.cached(_cache_dir / "sheetfacts.json", FORMAT, gdir, build, what="시트 사실")
            _memo = (cur, v)
        return (_memo[1] or {}).get(key)
