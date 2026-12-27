"""게임 시트 → 버프 표 {버프 id: {name, kind, icon, skill_icon, hidden}} (데이터 폴더 buffs.json, 게임 목차가 바뀌면 다시).

Buff 시트 (2026-12-24 실측, 필드 이름은 데이터에 없다 — research/combat/README.md '버프'):
  preload = 행마다 FI 버프 id (패킷 buff.* 의 buff 칸). 첫 한국어 S = 이름. 'Buff'/'Debuff' 글자. 아이콘 'UI/Sprites/BuffIcon/…png'.
  행 안 자리가 행마다 달라 gamesheet.string_fields 로 문자열 칸을 찾는다.
스킬 ↔ 버프: 버프 id 가 스킬 id 와 같으면 그 스킬 (화신·치유), 아니면 같은 이름의 전투 스킬. 그 스킬 아이콘
'Icons/CommonIcon/Skill_Icon_Battle/…asset' 을 skill_icon 으로. 진언 등 이름이 다른 것은 LINK 표로 잇는다.
hidden: 이름에 '비표시'·'표시X'·'비표기' — 게임도 안 보여 주는 내부 버프로 본다 (가정).
stats·stack_fx: 순수 능력치 버프의 [[능력치, 값, 단위]] — 오버레이 합계 줄 (mabi.buffs.stats).
desc·party·job: 스킬 버프의 설명 · 파티 시너지 묶음 · 직업(스킬 아이콘 경로 앞머리로 어림, JOB) — '버프' 탭 고르기 목록 (catalog).
"""
from __future__ import annotations

import collections
import logging
import re
from pathlib import Path

from .. import gamesheet as G

log = logging.getLogger("mabi")

FORMAT = 7
HANGUL = re.compile("[가-힣]")
SKILL_NAME = re.compile(r"[가-힣0-9A-Za-z :·'\-!?+()~.,%/]{1,30}")
KINDS = ("Buff", "Debuff")
BUFF_ICON = "UI/Sprites/BuffIcon/"
SKILL_ICON = "Icons/CommonIcon/Skill_Icon_Battle/"
FOOD_ICON = BUFF_ICON + "Buff_Food.png"   # 음식 버프 206개가 모두 이 그림 (food 표시)
# 게임이 안 띄우는 내부 버프 이름 조각 (시트 실측 2026-12-24: 표시안됨 434 · 표기안됨 32 · 더미_버프(표시X) 35 · 더미 버프 25 · 미표기 10 …)
HIDDEN = ("비표시", "표시X", "비표기", "표시안됨", "표시 안됨", "표기안됨", "미표기", "표시하지", "더미",
          # 개발용 이름 (2026-12-27 시트 실측: 곰_잔존 · 불꽃_체크 · 유성락 판정 대기 · 다발사격스택저장용 · OO 사용가능 …)
          "_", "체크", "판정", "트리거", "카운트", "타이머", "저장용", "사용가능", "제거기", "테스트")
# 이름이 스킬과 다른 버프 → 스킬 이름 (직업마다 실측해 가며 늘린다)
LINK: dict[str, str] = {
    "각성 종료": "밤의 축복",   # 밤의 축복(15초)이 끝나는 순간 붙는 10초짜리 (caps/fortress-1224)
}
# 이름만으로는 다른 스킬에 붙는 버프 id → 스킬 이름. 777034889 "각성" 은 밤의 축복과 설명 글자가 같다
# (S2_Common_Slot02_Awakening) — 이름 "각성" 으로는 법사 각성 아이콘이 붙는다.
LINK_ID: dict[int, str] = {777034889: "밤의 축복"}
# 스킬 아이콘 경로 앞머리 → 직업 (스킬 이름으로 어림, 2026-12-27). 몬스터·이벤트가 같이 쓰는 그림(Ect·MonsterCommon·
# WinterEvent·SwordAttack·ArrowAttack)은 없다 — 그 버프는 고르기 목록에 안 넣는다 (오버레이엔 그대로 그린다).
JOB = {
    "ExpertWarrior": "전사", "GreatSwordWarrior": "대검전사", "SwordMaster": "검술사", "Knight": "기사",
    "ExpertArcher": "궁수", "NoviceArcher": "궁수", "LongBowMan": "장궁병", "Arbalist": "석궁사수",
    "Mage": "마법사", "ExpertMage": "마법사", "HighMage": "마법사", "NoviceMage": "마법사", "FireMage": "화염술사",
    "IceMage": "빙결술사", "LightningMage": "전격술사", "Healer": "힐러", "ExpertHealer": "힐러", "NoviceHealer": "힐러",
    "Priest": "사제", "Monk": "수도사", "DarkShaman": "암흑술사", "ExpertThief": "도적", "HighThief": "도적",
    "NoviceThief": "도적", "DualBlades": "듀얼블레이드", "Fighter": "격투가", "ExpertBard": "음유시인",
    "NoviceBard": "음유시인", "BattleMusician": "악사", "Dancer": "댄서", "S2": "시즌 2", "S3": "시즌 3",
    "Common": "공용", "PlayerCommon": "공용", "JJK": "콜라보",
}


def _noise(rows: list[list[tuple[int, str]]]) -> set[str]:
    """여러 행에 똑같이 걸리는 긴 글자는 우연히 맞은 자리다 (실측: 버섯 설명이 행마다) — 행 1/4 넘게 나오는 값."""
    freq = collections.Counter(v for f in rows for v in {v for _, v in f})
    return {v for v, n in freq.items() if n > len(rows) // 4 and v not in KINDS and v not in ("", "None")}


def _skills(sh: G.Sheets, starts: set[int]) -> tuple[dict[int, str], dict[str, str]]:
    """(스킬 id → 아이콘, 스킬 이름 → 아이콘). 이름은 아이콘 칸 바로 앞쪽 한국어 (research/combat/tools/skills.py)."""
    s = sh.sheet("Skill")
    pre = s.preload()
    ids = [pre.fi() for _ in range(s.count)]
    by_id: dict[int, str] = {}
    by_name: dict[str, list[str]] = collections.defaultdict(list)
    for i, sid in enumerate(ids):
        row = s.row(i)
        f = G.string_fields(row, starts, sh.text)
        at = next((o for o, v in f if v.startswith(SKILL_ICON)), None)
        if at is None:
            continue
        icon = next(v for o, v in f if o == at)
        by_id[sid] = icon
        names = [v for o, v in f if 100 < o < at and SKILL_NAME.fullmatch(v) and HANGUL.search(v)]
        if names:
            by_name[names[-1]].append(icon)
    # 같은 이름에 룬 변형 아이콘이 여럿이면 기본 것(경로가 가장 짧은 것)
    return by_id, {n: min(v, key=len) for n, v in by_name.items()}


def build(sh: G.Sheets) -> dict[str, dict]:
    text = sh.text
    starts = G.text_starts(text)
    skill_by_id, skill_by_name = _skills(sh, starts)
    s = sh.sheet("Buff")
    pre = s.preload()
    ids = [pre.fi() for _ in range(s.count)]
    rows = [G.string_fields(s.row(i), starts, text) for i in range(s.count)]
    noise = _noise(rows)
    out: dict[str, dict] = {}
    for bid, f in zip(ids, rows):
        vals = [v for _, v in f if v not in noise]
        ko = [v for v in vals if HANGUL.search(v)]
        name = ko[0] if ko else None
        e = {"name": name, "kind": next((v for v in vals if v in KINDS), None),
             "icon": next((v for v in vals if v.startswith(BUFF_ICON)), None)}
        base = name.split("(")[0].strip() if name else None
        skill = (skill_by_name.get(LINK_ID[bid]) if bid in LINK_ID else None) or skill_by_id.get(bid) or             (skill_by_name.get(LINK.get(base, base)) if base else None)
        if skill:
            e["skill_icon"] = skill
            job = JOB.get(skill[len(SKILL_ICON):].split("_")[0]) if skill.startswith(SKILL_ICON) else None
            if job:
                e["job"] = job
        if e["icon"] == FOOD_ICON:
            e["food"] = True
        if name and any(h in name for h in HIDDEN):
            e["hidden"] = True
        out[str(bid)] = e
    from . import stats
    n = stats.annotate(sh, starts, out)
    log.info("버프 표: 능력치 버프 %d개", n)
    return out


def catalog(data: dict[str, dict]) -> dict[str, dict]:
    """'버프' 탭 고르기 목록 {이름: {row, job, desc, icon}} — 직업 스킬·시즌 스킬 버프 전부 (본 적 없어도).
    row: 해로움(Debuff 만) · theirs(파티 시너지 묶음) · mine. 같은 이름 id 여럿은 하나로 (고르기가 이름 단위)."""
    out: dict[str, dict] = {}
    for e in data.values():
        name = e.get("name")
        if not name or not e.get("job") or e.get("hidden") or e.get("food"):
            continue
        c = out.setdefault(name, {"job": e["job"], "icon": e["skill_icon"], "kinds": set(), "party": False, "descs": {}})
        kind = e.get("kind")
        c["kinds"].add(kind)
        c["party"] |= bool(e.get("party")) and kind != "Debuff"
        d = e.get("desc") or ""
        if len(d) > len(c["descs"].get(kind, "")):   # 가장 긴 설명 (레벨마다 행이 다르다)
            c["descs"][kind] = d
    for c in out.values():
        kinds, party, descs = c.pop("kinds"), c.pop("party"), c.pop("descs")
        c["row"] = "debuffs" if kinds == {"Debuff"} else "theirs" if party else "mine"
        c["desc"] = descs.get("Debuff" if c["row"] == "debuffs" else "Buff") or next(iter(descs.values()), "")
    return out


class Table:
    def __init__(self, data: dict[str, dict]):
        self.data = data
        self._catalog: dict[str, dict] | None = None
        self._names: dict[str, list[dict]] | None = None

    def catalog(self) -> dict[str, dict]:
        if self._catalog is None:
            self._catalog = catalog(self.data)
        return self._catalog

    def by_name(self, name: str) -> list[dict]:
        if self._names is None:
            names: dict[str, list[dict]] = {}
            for e in self.data.values():
                if e.get("name"):
                    names.setdefault(e["name"], []).append(e)
            self._names = names
        return self._names.get(name, [])

    def get(self, buff: int) -> dict:
        return self.data.get(str(buff)) or {}


def load(cache_dir: Path, game_dir) -> Table | None:
    """캐시에 있으면 그것, 없거나 게임이 바뀌었으면 시트에서 만든다 (처음 한 번은 10초 남짓)."""
    v, made = G.cached(Path(cache_dir) / "buffs.json", FORMAT, game_dir, build, what="버프 표")
    if made:
        log.info("버프 표를 게임 시트에서 새로 만듦 (%d개)", len(v))
    return Table(v) if v else None
