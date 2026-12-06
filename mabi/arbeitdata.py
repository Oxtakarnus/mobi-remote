"""아르바이트 표 — 게임 리소스(본 목차) QDBL/QDBLPreloadData.sjon.bin 의 알바(QuestType 'Arbeit') 퀘스트:
화면 제목 · 단계 · 목표 글 · 목표 개수 (2026-11-30 찾음).

목표 글은 '%item,FoodFriedEgg% 보유' 꼴이고 Goal 이 개수다. 물품 심볼은 시트 행으로 이름을 찾는다
(심볼 id = freedraw.symbol_id): item → Consumable, equipment → Equipment (행 첫 칸 이름).
제목·글에 든 그 밖의 심볼(npc·map·moongate 등)은 이름을 모른다 — 제목을 맞출 때는 그 자리를 아무 글자로 본다.
같은 제목이 여럿인 일이 있다 ('국경 수비대 물자 보급' 6가지 — 가져갈 장비가 다르다).

리모콘은 CLI 추적 칸·'필요한 아이템이 없습니다' 창 글자로 모자란 물품을 알아낸다. 지원 직후처럼 추적 칸이 비거나 창의
개수 글자를 못 읽을 때 이 표의 목표 개수로 채운다 (arbeit). 표를 못 읽으면 None — 예전 방식 그대로다.
표는 데이터 폴더 cache\\arbeit.json 에 두고, 리소스 목차 둘(Starter·본)의 stamp 나 FORMAT 이 바뀌면 다시 만든다.
"""
from __future__ import annotations

import difflib
import re
import threading
from pathlib import Path

from . import freedraw as F
from . import gamefiles as gf
from . import gamesheet as G
from . import sjon

FORMAT = 1
PATH = "QDBLPreloadData.sjon.bin"
HAVE = "보유"
GOODS = ("item", "equipment")   # 이름을 아는 물품 심볼

# '%item,FoodFriedEgg%' · '$Item,GrainWheat,이$' · '%npc,Aodhan,에게%' · '$map, Dunbarton, Location_Plaza$'
_TOKEN = re.compile(r"([%$])\s*([A-Za-z]+)\s*,\s*([^,%$]+?)\s*(?:,\s*([^%$]*?)\s*)?\1")
# 심볼 뒤에 붙는 조사 — 앞 글자 받침에 따라 고른다 (앞: 받침 있음, 뒤: 없음)
_JOSA = {"이": ("이", "가"), "가": ("이", "가"), "을": ("을", "를"), "를": ("을", "를"), "은": ("은", "는"),
         "는": ("은", "는"), "과": ("과", "와"), "와": ("과", "와"), "으로": ("으로", "로"), "로": ("으로", "로")}


def nospace(t: str) -> str:
    """띄어쓰기를 뺀 글자 (ocr.nospace 와 같다 — OCR 모듈은 무거워 여기서 부르지 않는다)."""
    return "".join(t.split())


def _josa(word: str, mark: str) -> str:
    pair = _JOSA.get(mark)
    if not pair or not word:
        return mark
    c = ord(word[-1]) - 0xAC00
    if not 0 <= c < 11172:
        return pair[1]
    tail = c % 28
    if pair[0] == "으로" and tail == 8:   # ㄹ 받침은 '로'
        return "로"
    return pair[0] if tail else pair[1]


def render(text: str, names: dict) -> tuple[str, list]:
    """심볼을 이름으로 바꾼 글과 그 안의 물품 [(종류, 이름)]. 이름을 모르는 심볼은 None 자리로 남긴다 (글에는 빈칸)."""
    goods, out, last = [], [], 0
    for m in _TOKEN.finditer(text):
        out.append(text[last:m.start()])
        kind, sym, extra = m.group(2).lower(), m.group(3).strip(), (m.group(4) or "").strip()
        name = names.get((kind, sym)) if kind in GOODS else None
        if name:
            goods.append((kind, name))
            out.append(name + (_josa(name, extra) if extra in _JOSA else ""))
        else:
            out.append("\0")   # 모르는 이름 자리
        last = m.end()
    out.append(text[last:])
    return "".join(out), goods


def _names(sh: G.Sheets) -> dict:
    """(종류, 심볼) 을 이름으로 바꿀 표 — 심볼 id → 이름 (Consumable·Equipment)."""
    cons = {i: n for i, (n, _) in F._consumables(sh).items()}
    eq = sh.sheet("Equipment")
    equip = {}
    for sid, row in F._ids(eq).items():
        try:
            equip[sid] = eq.reader(row).s()
        except (IndexError, G.SheetError):
            pass
    return {"item": cons, "equipment": equip}


class _Names(dict):
    """(종류, 심볼) → 이름. 처음 묻는 심볼만 id 로 찾는다."""

    def __init__(self, by_id):
        super().__init__()
        self.by_id = by_id

    def __missing__(self, key):
        kind, sym = key
        v = self.by_id.get(kind, {}).get(F.symbol_id(sym))
        self[key] = v
        return v

    def get(self, key, default=None):
        v = self[key]
        return default if v is None else v


def build(sh: G.Sheets, raw: bytes) -> dict:
    """{'jobs': [일]}. 일 = {id, key(UniqueName), title(화면 제목 — 모르는 이름 자리는 '\\0'),
    steps: [[{text, goal, have: [종류, 이름] | 없음}]]}. 'have' 는 '… 보유' 목표의 물품."""
    names = _Names(_names(sh))
    quests = (sjon.load(raw) or {}).get("QuestPreloadData") or []
    jobs = []
    for q in quests:
        if not isinstance(q, dict) or q.get("QuestType") != "Arbeit":
            continue
        steps = []
        for st in q.get("Steps") or []:
            objs = []
            for o in st.get("Objectives") or []:
                desc = o.get("Description") or ""
                text, goods = render(desc, names)
                ob = {"text": text, "goal": o.get("Goal") or 0}
                if desc.rstrip().endswith(HAVE) and len(goods) == 1:
                    ob["have"] = list(goods[0])
                objs.append(ob)
            steps.append(objs)
        jobs.append({"id": q.get("Id"), "key": q.get("UniqueName"), "title": render(q.get("DisplayTitle") or "", names)[0],
                     "steps": steps})
    if not jobs:
        raise G.SheetError("QDBLPreloadData 에 아르바이트가 없습니다")
    return {"jobs": jobs}


class Table:
    """아르바이트 표 묻기. 제목은 CLI(정확한 글자)든 카드 OCR(한 글자쯤 틀림)이든 받는다."""

    def __init__(self, value: dict):
        self.jobs = value.get("jobs") or []
        self._pat = []
        for j in self.jobs:
            parts = [re.escape(nospace(p)) for p in j["title"].split("\0")]
            self._pat.append((re.compile(".+".join(parts)), nospace(j["title"].replace("\0", ""))))

    def match(self, title: str) -> list[dict]:
        """title 인 일들. 먼저 글자 그대로(모르는 이름 자리는 아무 글자), 없으면 닮은 제목 (OCR — 한 글자쯤 틀림)."""
        t = nospace(title or "")
        if not t:
            return []
        hit = [j for j, (p, _) in zip(self.jobs, self._pat) if p.fullmatch(t)]
        if hit:
            return hit
        return [j for j, (_, plain) in zip(self.jobs, self._pat) if plain and _close(t, plain)]

    def is_arbeit(self, title: str) -> bool:
        return bool(self.match(title))

    def needs(self, title: str, seen=()) -> dict | None:
        """'보유' 목표 {물품: 개수} (단계마다 같은 목표가 되풀이되면 한 번 — 큰 값). 장비인지는 kinds 로 본다.
        제목이 같은 일이 여럿이면 seen(보인 물품 이름)으로 고르고, 그래도 목표가 다르면 None (모른다)."""
        cands = self.match(title)
        if seen:
            cands = [j for j in cands if set(seen) <= set(_goods(j))] or cands
        outs = []
        for j in cands:
            g = _goods(j)
            if g not in outs:
                outs.append(g)
        return dict(outs[0]) if len(outs) == 1 else None

    def goods(self) -> set[str]:
        """모든 일의 '보유' 목표 물품 이름 — 화면 글자를 물품 이름으로 맞출 때 (arbeit.popup_rows)."""
        return {n for j in self.jobs for _, n, _ in _have(j)}

    def kinds(self, title: str) -> dict[str, str]:
        """물품 이름 → 종류 ('item' · 'equipment') — 제목이 같은 일들 것을 모두."""
        return {n: k for j in self.match(title) for k, n, _ in _have(j)}

    def phases(self, title: str) -> int | None:
        """'보유' 목표의 물품 묶음 수 — 1 이면 모을 것이 한 번에 정해진 일. 제목이 같은 일들이 다르면 None."""
        vals = {len({frozenset(n for k, n, _ in _have(j, s)) for s in range(len(j["steps"]))} - {frozenset()})
                for j in self.match(title)}
        return vals.pop() if len(vals) == 1 else None


def _have(job: dict, step: int | None = None):
    for i, st in enumerate(job["steps"]):
        if step is not None and i != step:
            continue
        for o in st:
            if o.get("have"):
                yield o["have"][0], o["have"][1], o["goal"]


def _goods(job: dict) -> dict:
    out: dict[str, int] = {}
    for _, n, g in _have(job):
        out[n] = max(out.get(n, 0), g)
    return out


def _close(a: str, b: str) -> bool:
    """OCR 제목이 표 제목과 같은 일인가 — 길이가 같고 한 글자만 다르거나 아주 닮음 (arbeit._same 과 같은 기준,
    다만 '한쪽이 다른 쪽에 든다' 는 쓰지 않는다 — 짧은 표 제목이 아무 제목에나 들어맞지 않게)."""
    if len(a) == len(b) >= 4 and sum(x != y for x, y in zip(a, b)) <= 1:
        return True
    return difflib.SequenceMatcher(None, a, b).ratio() >= 0.85


# ---------------------------------------------------------------- 앱이 같이 쓰는 표
_cache_dir: Path | None = None
_memo: tuple[list, Table | None] | None = None
_lock = threading.Lock()


def configure(cache_dir: Path | None) -> None:
    """표를 둘 곳 (앱 시작 시 한 번). 정하지 않으면 table() 은 None — 시험이 게임 파일에 닿지 않는다."""
    global _cache_dir, _memo
    _cache_dir, _memo = (Path(cache_dir) if cache_dir else None), None


def load(cache_dir: Path, game_dir, opener=None, reader=None) -> Table | None:
    """표 (없거나 못 읽으면 None). reader: 게임 폴더 → QDBLPreloadData 원문 (기본 리소스 목차에서 — 시험에서 바꾼다)."""
    def make(sh):
        try:
            return build(sh, (reader or _read)(game_dir))
        except (OSError, KeyError, ValueError, TypeError, AttributeError) as e:   # 파일 없음·sjon 모양이 다름 (패치)
            raise G.SheetError(f"{PATH} 를 못 읽음 ({e})") from e
    v, _ = G.cached(Path(cache_dir) / "arbeit.json", FORMAT, game_dir, make, opener, what="아르바이트 표",
                    stamper=gf.res_stamp)
    return Table(v) if v else None


def _read(game_dir) -> bytes:
    res = gf.Resources(Path(game_dir), want=lambda p: p.endswith(PATH), main=True)
    path = res.find(PATH)
    if path is None:
        raise KeyError(PATH)
    return res.read(path)


def table() -> Table | None:
    """앱이 같이 쓰는 표 — 게임 리소스가 그대로면 한 번 읽은 것. configure 전이거나 게임 폴더·표를 못 읽으면 None."""
    global _memo
    if _cache_dir is None:
        return None
    gdir = gf.game_dir()
    if gdir is None:
        return None
    try:
        cur = gf.res_stamp(gdir)
    except OSError:
        return None
    with _lock:
        if _memo is None or _memo[0] != cur:
            _memo = (cur, load(_cache_dir, gdir))
        return _memo[1]
