"""버프마다 오르내리는 능력치 — 버프 오버레이 합계 줄용 (2026-12-24, research/combat/tools/buff_stats.py 에서 옮김).

시트 구조 (2026-12-24 실측, research/combat/README.md '버프 능력치' 절):
  Buff 행        = S 묶음 · S 이름 · S 설명 · S 표시 이름 · S 짧은 설명 … S 중첩 정책 · VU 0 · VI 최대 중첩 · U8 · F64 지속
                   · VU · F64 · [VU 개수 + FI MagicEffect id ×개수] …
  MagicEffect 행 = S ×22 · VU · VU · F64 · S 효과 종류 · [VU 개수 + S 인자 ×개수] · S · S 이름 · VU
  행 id          = md5(개발명) 앞 4바이트 (little endian). 설명 자리표 '$#MagicEffect@개발명(X)!액션 인자{k}[%]$' 는
                   md5(X) 행의 인자 k (ModifyParameter 류는 인자[0] 이 능력치 이름이라 k+1). [%] = ×100, [u%] = 절댓값 ×100.
능력치 이름은 설명의 'OO 증가/감소' 앞 글자를 다듬은 것. 값은 버프 행 ModifyParameter 효과 값이 먼저, 없으면 설명 숫자.
중첩 정책 EffectStacking = 효과 × 중첩 수, StackingOnly = 횟수만 센다 (설명 '중첩마다 N%' 와 맞춰 본 것).
'순수 능력치 버프'(합계 줄로 합칠 것)는 설명이 모두 능력치 줄이고 값이 다 풀린 것. 조건이 붙거나 능력치 꼴이 아닌 마디가
하나라도 있으면 특수 효과로 보고 아이콘으로 둔다.
"""
from __future__ import annotations

import hashlib
import math
import re
import struct

from .. import gamesheet as G

# ── 시트 읽기 ─────────────────────────────────────────────────────────────


def dev_id(name: str) -> int:
    """개발명 → 시트 행 id (Buff·MagicEffect 공통)."""
    return int.from_bytes(hashlib.md5(name.encode()).digest()[:4], "little")


def magic_effects(sh: G.Sheets) -> dict[int, dict]:
    m = sh.sheet("MagicEffect")
    pre = m.preload()
    ids = [pre.fi() for _ in range(m.count)]
    out = {}
    for i, mid in enumerate(ids):
        r = m.reader(i)
        for _ in range(22):
            r.s()
        r.vu(); r.vu(); r.o += 8
        kind = r.s()
        out[mid] = {"type": kind, "args": r.many(r.s)}
    return out


def _nice(d: float) -> bool:
    return math.isfinite(d) and (d == 0 or 1e-4 <= abs(d) < 1e7)


def stack_policy(row: bytes, fields: list[tuple[int, str]]) -> tuple[str, int] | None:
    """(중첩 정책 글자, 최대 중첩). 정책 S 뒤 'VU 0 · VI · U8 · F64 · VU · F64 · VU 개수' 꼴이 맞는 첫 자리."""
    for o, v in fields:
        if not (v.isascii() and v.isalpha()):
            continue
        r = G.Reader(row, o)
        try:
            r.vu()
            if r.vu() != 0:
                continue
            mx = r.vi()
            if r.u8() > 1:
                continue
            d1 = struct.unpack_from("<d", row, r.o)[0]; r.o += 8
            r.vu()
            d2 = struct.unpack_from("<d", row, r.o)[0]; r.o += 8
            n = r.vu()
        except (IndexError, struct.error):
            continue
        if _nice(d1) and _nice(d2) and n < 64 and r.o + 4 * n <= len(row) and 0 < mx < 100000:
            return v, mx
    return None


def effect_list(row: bytes, me: dict) -> list[int]:
    """행 안 '개수 + FI ×개수' 중 모두 MagicEffect id 인 가장 긴 목록."""
    best: list[int] = []
    for o in range(len(row) - 4):
        n = row[o]
        if not 0 < n < 64 or o + 1 + 4 * n > len(row) or n <= len(best):
            continue
        vals = struct.unpack_from(f"<{n}I", row, o + 1)
        if all(v in me for v in vals):
            best = list(vals)
    return best


# ── 설명 자리표 풀기 ─────────────────────────────────────────────────────

PLACE = re.compile(r"\$#(\w+)@개발명\(([^)]*)\)!([^$]*?)\$")
ARG = re.compile(r"액션 인자\{(\d+)\}(?:\[(u?%)\])?")


def _num(s) -> float | None:
    try:
        return float(s)
    except (TypeError, ValueError):
        return None


def resolve(desc: str, me: dict) -> str:
    """자리표를 숫자로 바꾼 설명. 못 푼 자리는 '?'."""
    def sub(m):
        sheet, dev, rest = m.groups()
        a = ARG.match(rest)
        eff = me.get(dev_id(dev)) if sheet == "MagicEffect" and a else None
        if not eff:
            return "?"
        k, args = int(a.group(1)), eff["args"]
        if eff["type"].startswith("ModifyParameter"):
            k += 1
        v = _num(args[k]) if k < len(args) else None
        if v is None:
            return "?"
        unit = a.group(2)
        v = abs(v) * 100 if unit == "u%" else v * 100 if unit == "%" else v
        return f"{round(v, 4):g}" + ("%" if unit else "")
    return PLACE.sub(sub, desc)


# ── 설명 → 능력치 줄 ──────────────────────────────────────────────────────

# ModifyParameter 인자[0] → 능력치 이름 (설명과 같이 나온 짝을 세어 정함)
PARAM_KO = {
    "AttackPowerMultiplier": "공격력", "AttackPower": "공격력", "DamageMultiplier": "대미지",
    "RunSpeedMultiplier": "이동 속도", "RunSpeed": "이동 속도", "SynergyRunSpeedReduction": "이동 속도",
    "PercentDamageReduction": "받는 대미지", "SynergyPercentDamageReduction": "받는 대미지",
    "TakenDamageAmplification": "받는 대미지", "SynergyTakenDamageAmplification": "받는 대미지",
    "DefencePowerMultiplier": "방어력", "DefencePower": "방어력", "CriticalRate": "치명타 확률", "Critical": "치명타",
    "PowerfulHitDamageAmplification": "강타 대미지", "RapidHitDamageAmplification": "연타 대미지",
    "MultiHitDamageAmplification": "광역 대미지", "SkillActionSpeed": "스킬 사용 속도", "DefaultAttackSpeed": "공격 속도",
    "CastingSpeed": "캐스팅 속도", "SynergyAttackDamageAmplification": "대미지", "SynergyAttackDamageReduction": "대미지",
    "CriticalDamageAmplification": "치명타 대미지", "MultiplicativeDamageAmplification": "최종 대미지",
    "CooldownReduceRate": "재사용 대기 시간", "CooldownRecoveryRate": "재사용 대기 시간 회복 속도",
    "ReceivedHealAmplification": "받는 회복량", "HealAmplification": "회복량", "SkillDamageAmplification": "스킬 대미지",
    "TakenBreakDamageAmplificationRate": "받는 브레이크 대미지", "SkillPower": "스킬 위력",
    "SkillDoubleHitRate": "추가타 확률", "DefaultAttackDoubleHitRate": "추가타 확률", "DoubleHit": "추가타",
    "VitalSpotEvasion": "급소 회피", "VitalSpotEvasionChance": "급소 회피 확률", "HealthMax": "최대 체력",
    "HealthMaxMultiplier": "최대 체력", "ExtraHealthMax": "추가 체력", "DamageAmplificationOnBreak": "무방비 대미지",
    "BreakDamageAmplification": "브레이크 대미지", "BreakDamage": "브레이크", "DamageReduction": "피해 감소",
    "Haste": "빠른 공격", "SkillSpeed": "빠른 스킬", "ComboPowerUp": "콤보 강화", "RapidHitPowerUp": "연타 강화",
    "PowerfulHitPowerUp": "강타 강화", "MultiHitPowerUp": "광역 강화", "UltimatePower": "궁극기", "Recovery": "회복력",
    "STR": "힘", "DEX": "솜씨", "INT": "지력", "LUCK": "행운", "WILL": "의지",
    "UltimateDamageAmplification": "궁극기 대미지", "DefaultAttackDamageAmplification": "기본 공격 대미지",
    "ComboAttackDamageAmplification": "콤보 대미지",
}
PREFIX = re.compile(r"^(?:\[시너지\]\s*|시너지\s+|캐릭터\s+|전체\s+|파티\s+|자신의\s+|모든 아군의\s+|중첩\s*(?:마다|당)\s+)+")
SYN = [(re.compile(p), s) for p, s in (
    (r"피해량$", "대미지"), (r"피해$", "대미지"), (r"이동속도", "이동 속도"), (r"대기시간", "대기 시간"),
    (r"받는 치유량", "받는 회복량"), (r"방어도", "방어력"), (r"^주는 대미지$", "대미지"), (r"^적에게 주는 대미지$", "대미지"),
    (r"^입히는 대미지$", "대미지"), (r"멀티 히트", "광역"), (r"^스킬 재사용", "재사용"), (r"^체력$", "최대 체력"),
    (r"^이속$", "이동 속도"), (r"^이동$", "이동 속도"), (r"^기본 공격 속도$", "공격 속도"), (r"^스킬 캐스팅 속도$", "캐스팅 속도"),
    (r"^스킬 속도$", "스킬 사용 속도"), (r"^스킬 발동 속도$", "스킬 사용 속도"), (r"^액션 속도$", "스킬 사용 속도"),
    (r"^궁극기 피해$", "궁극기 대미지"), (r"공격속도", "공격 속도"),
)]
# 능력치로 인정하는 이름 끝. 그 밖('즉시 질풍태세 부여' 등)은 능력치 꼴이어도 특수 효과로 본다
STAT_END = re.compile(r"(?:력|속도|대미지|확률|회피|체력|강화|위력|회복량|시간|획득량|능력치|치명타|추가타|브레이크|궁극기|"
                      r"힘|솜씨|지력|행운|의지|무게|피해 감소)$")
TAIL_WORDS = frozenset({"속도", "대미지", "확률", "강화", "회피", "위력"})
OBJ_IN = re.compile(r"[가-힣](?:을|를|에|와|과|고) ")
TAIL = re.compile(r"(?<=[가-힣])(?:이|가|을|를|은|는)$")
DIRW = {"증가": "+", "상승": "+", "증폭": "+", "강화": "+", "감소": "-", "하락": "-"}
VAL = r"(?P<sign>[+-])?\s*(?P<val>\d+(?:\.\d+)?|\?)\s*(?P<unit>%p|%)?"
SEG_A = re.compile(r"^(?P<stat>[가-힣A-Za-z ]+?)\s*:?\s*(?:" + VAL + r")?\s*(?:만큼\s*)?"
                   r"(?P<dir>증가|감소|상승|하락|증폭)?(?:한다|합니다|됩니다|하며|하고|함|됨)?\s*[.!]?$")
SEG_B = re.compile(r"^(?P<stat>[가-힣A-Za-z ]+?)\s*(?P<dir>증가|감소)\s*:\s*" + VAL + r"$")
LABEL = re.compile(r"^[가-힣A-Za-z ]{1,10}:\s*")
COND = re.compile(r"^(?P<cond>.*?(?:시|때|경우|동안|이면|후|중|마다|으로|로|따라)[,]?)\s+(?P<rest>[^ ].*)$")
COND_IN = re.compile(r"(?:^|\s)\S*(?:시|때|경우|따라)\s")
STACK_PRE = re.compile(r"^중첩\s*(?:마다|당)\s+")
NOISE_TAIL = re.compile(r"\s*\*\s*\d+$|\s*\((?:중첩당|최대 \d+중첩)[^)]*\)$")
MORE = re.compile(r"\s*추가\s*(?=증가|감소|상승|하락)")
TAG = re.compile(r"<[^>]+>")


def norm_stat(s: str) -> str:
    s = PREFIX.sub("", s.strip())
    s = TAIL.sub("", s).strip()
    s = re.sub(r"\s+", " ", s)
    for p, rep in SYN:
        s = p.sub(rep, s)
    return s.strip()


def is_stat(s: str) -> bool:
    return (bool(s) and len(s) <= 16 and s.count(" ") <= 3 and bool(STAT_END.search(s))
            and not COND_IN.search(s + " ") and not OBJ_IN.search(s))


def _names(stat: str) -> list[str] | None:
    """'캐스팅 및 차지 속도' → ['캐스팅 속도', '차지 속도']."""
    parts = [p.strip() for p in re.split(r"\s+및\s+|\s*·\s*", stat) if p.strip()]
    last = parts[-1].split(" ")[-1]
    out = []
    for i, p in enumerate(parts):
        n = norm_stat(p)
        if i < len(parts) - 1 and not is_stat(n) and " " in parts[-1]:
            n = norm_stat(p + " " + last)
        if not is_stat(n):
            return None
        out.append(n)
    return out


def _parse_seg(seg: str):
    """한 마디 → [(stat, dir, value, unit)] 또는 None (능력치 꼴이 아님)."""
    seg = NOISE_TAIL.sub("", seg.strip())
    seg = MORE.sub(" ", seg)   # '치명타 확률 추가 증가' (금 간 봉인 둘째 id) — '추가타' 는 안 건드린다
    m = SEG_B.match(seg) or SEG_A.match(seg)
    if not m:
        return None
    d, v = m.group("dir"), m.group("val")
    if not d and v is None:
        return None
    names = _names(m.group("stat"))
    if not names:
        return None
    sign = m.group("sign")
    dr = DIRW[d] if d else ("-" if sign == "-" else "+" if sign == "+" else None)   # None = 뒤 마디의 증감을 받는다
    val = None if v in (None, "?") else float(v)
    unit = "%" if m.group("unit") else ""
    return [(s, dr, val, unit) for s in names]


def parse_desc(text: str):
    """설명 → (줄 목록 [(stat, dir, value, unit)], special)."""
    text = TAG.sub("", text).replace("\xa0", " ")
    segs = [s.strip() for s in re.split(r"[\n,/]|(?<=[다요])\.\s*|\.\s+", text) if s.strip()]
    lines, special, pending = [], False, []
    for seg in segs:
        seg = STACK_PRE.sub("", LABEL.sub("", seg))
        got = _parse_seg(seg)
        if got is None:
            c = COND.match(seg)
            if c:
                got = _parse_seg(c.group("rest"))
                if got is not None:
                    special = True   # 조건이 붙은 능력치
        if got is None:
            # '공격력, 방어도, 이동 속도 증가' 처럼 뒤 마디의 증감을 받는 맨 이름
            c = COND.match(seg)
            if c and re.fullmatch(r"[가-힣 ]{1,16}", c.group("rest")):
                seg = c.group("rest")
                special = True
            if re.fullmatch(r"[가-힣 ]{1,16}", seg):
                pending.append(seg)
            else:
                special = True
            continue
        last = got[-1][0].split(" ")[-1]
        for p in reversed(pending):
            # 맨 이름에 뒤 꼬리 말을 붙이는 건 '공격, 이동 속도' 꼴만 ('슈퍼아머' + '공격력' 은 능력치가 아니다)
            names = _names(p) or (_names(p + " " + last) if last in TAIL_WORDS else None)
            if names:
                for n in reversed(names):
                    got.insert(0, (n,) + got[0][1:])
            else:
                special = True
        pending = []
        lines.extend(got)
    if pending:
        special = True
    # '공격 속도 35%, 이동 속도 80%, 캐스팅 속도 35% 감소' — 증감이 없는 줄은 뒤에서 처음 나오는 증감을 받는다
    nxt = "+"
    for i in range(len(lines) - 1, -1, -1):
        if lines[i][1] is None:
            lines[i] = (lines[i][0], nxt) + lines[i][2:]
        else:
            nxt = lines[i][1]
    return lines, special


# ── 효과 값과 맞추기 ──────────────────────────────────────────────────────

MP = ("ModifyParameter", "ModifyParameterForFood", "ModifyParameterForPowerPotion")
# 값이 늘 정수인 고정값 능력치 (시트 실측). 나머지는 비율이라 ×100 %
FLAT = {"AttackPower", "DefencePower", "Critical", "DoubleHit", "VitalSpotEvasion", "HealthMax", "ExtraHealthMax",
        "BreakDamage", "DamageReduction", "Haste", "SkillSpeed", "ComboPowerUp", "RapidHitPowerUp", "PowerfulHitPowerUp",
        "MultiHitPowerUp", "UltimatePower", "Recovery", "SkillPower", "STR", "DEX", "INT", "LUCK", "WILL", "RunSpeed"}


def _mp_list(effects: list[int], me: dict) -> list[dict]:
    """버프 행 효과 중 능력치 바꾸기. 같은 param 이 여럿이면 더한다 (슬로우 -0.5 + -0.3 = 설명 '80% 감소')."""
    acc: dict[str, float] = {}
    for mid in effects:
        e = me[mid]
        if e["type"] in MP and len(e["args"]) >= 2:
            p = e["args"][0].strip()
            v = _num(e["args"][1])
            if v is not None and p in PARAM_KO:
                acc[p] = acc.get(p, 0.0) + v
    return [{"param": p, "value": v, "stat": PARAM_KO[p]} for p, v in acc.items()]


def _me_value(p: dict) -> tuple[float, str]:
    v = abs(p["value"])
    return (v, "") if p["param"] in FLAT else (round(v * 100, 4), "%")


def stat_lines(desc: str, effects: list[int], me: dict) -> tuple[list[dict], bool]:
    """(능력치 줄 [{stat, dir, value, unit}], special). value 는 못 풀면 None."""
    lines, special = parse_desc(resolve(desc, me))
    mps = _mp_list(effects, me)
    used: set[int] = set()
    stats = []
    for stat, dr, val, unit in lines:
        e = {"stat": stat, "dir": dr, "value": val, "unit": unit}
        # 같은 능력치의 효과 값을 먼저 쓴다 (설명 숫자가 옛 값인 경우가 있다). 고정값·비율이 둘 다면 설명 단위에 맞는 쪽
        cand = [i for i, p in enumerate(mps) if i not in used and p["stat"] == stat]
        cand.sort(key=lambda i: (mps[i]["param"] in FLAT) == (unit == "%"))
        if cand:
            used.add(cand[0])
            e["value"], e["unit"] = _me_value(mps[cand[0]])
        stats.append(e)
    empty = [e for e in stats if e["value"] is None]
    left = [p for i, p in enumerate(mps) if i not in used]
    if len(empty) == 1 and len(left) == 1:   # 빈 값 하나 + 안 쓴 효과 하나면 짝지음
        empty[0]["value"], empty[0]["unit"] = _me_value(left[0])
    if not lines and mps and not desc.strip("- "):
        # 설명이 비어 있으면 효과 목록 그대로 (게임이 설명을 안 보여 주는 버프)
        stats = [{"stat": p["stat"], "dir": "-" if p["value"] < 0 else "+",
                  **dict(zip(("value", "unit"), _me_value(p)))} for p in mps]
    elif not lines and desc.strip():
        special = True
    return stats, special


def pure(stats: list[dict], special: bool) -> list[list] | None:
    """합계 줄로 합칠 수 있으면 [[능력치, 부호 붙은 값, 단위]], 아니면 None."""
    if special or not stats or any(s["value"] is None for s in stats):
        return None
    return [[s["stat"], -s["value"] if s["dir"] == "-" else s["value"], s["unit"]] for s in stats]


def clean_text(s: str) -> str:
    return TAG.sub("", s).replace(" ", " ").strip()


def annotate(sh: G.Sheets, starts: set[int], out: dict[str, dict]) -> int:
    """버프 표 out 에 붙인다: 순수 능력치 버프는 stats(·EffectStacking 이면 stack_fx), 스킬 버프는 desc(자리표 푼 설명),
    묶음이 'Synergy'(파티 시너지 — 남이 주는 버프·적에게 거는 약화)면 party. 순수 능력치 버프 수."""
    me = magic_effects(sh)
    b = sh.sheet("Buff")
    pre = b.preload()
    ids = [pre.fi() for _ in range(b.count)]
    n = 0
    for i, bid in enumerate(ids):
        e = out.get(str(bid))
        if e is None:
            continue
        r = b.reader(i)
        group, _name, desc = r.s(), r.s(), r.s()
        if group == "Synergy":
            e["party"] = True
        if e.get("skill_icon"):
            e["desc"] = clean_text(resolve(desc, me))
        row = b.row(i)
        st = pure(*stat_lines(desc, effect_list(row, me), me))
        if st is None:
            continue
        e["stats"] = st
        pol = stack_policy(row, G.string_fields(row, starts, sh.text))
        if pol and pol[0] == "EffectStacking" and pol[1] > 1:
            e["stack_fx"] = True
        n += 1
    return n


# ── 오버레이 합계 ─────────────────────────────────────────────────────────


# 값이 내려가야 좋은 계열 (합계 줄 색)
LOWER_BETTER = frozenset({"받는 대미지", "받는 브레이크 대미지", "재사용 대기 시간"})


def good(stat: str, v: float) -> bool:
    return (v < 0) if stat in LOWER_BETTER else (v > 0)


def total(items) -> list[tuple[str, list[tuple[float, str]]]]:
    """[(stats, 중첩, stack_fx)] → 계열별 합 [(능력치, [(값, 단위) — % 먼저])] (처음 나온 차례, 0 은 뺀다).
    계열끼리 더하는지 곱하는지는 확인 못 했다 — 화면 표시용 단순 합."""
    acc: dict[str, dict[str, float]] = {}
    for stats, stack, fx in items:
        k = max(1, stack) if fx else 1
        for stat, v, unit in stats:
            u = acc.setdefault(stat, {})
            u[unit] = u.get(unit, 0.0) + v * k
    out = []
    for stat, units in acc.items():
        parts = [(round(units[u], 2), u) for u in ("%", "") if u in units and abs(units[u]) >= 0.005]
        if parts:
            out.append((stat, parts))
    return out
