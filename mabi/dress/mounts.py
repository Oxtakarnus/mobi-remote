"""드레스룸 탈것 — 캐릭터를 탈것에 태운 모습 (게임 시트 + 모델 정의 + 동작 상태 시트).

  Ridable 시트            행 머리: 이름 · 설명 · 희귀도 · 아이콘(.asset) · 모델 키 (그 뒤 탑승 상태 이름들)
  모델 정의 (ResourcesPackage StageObjectModels/MountParts/<모델 키>.StageObjectModel.sjon.bin, modular.Library.som)
      AssetPathToLoad (prefab) · MountPartInfo.AvatarPath (fbx) · AnimationGroup (탈것 동작 세트) ·
      RiderSeatBoneNames (사람이 앉는 뼈 — 다 '_Seat1') · RiderAnimationConditions (사람 동작 갈래 'Additional:WolfRiding' 등) ·
      MountPartReinsAttachments (고삐 뼈 ↔ 사람 손 소켓)
  AnimationStateSet       탈것: (<AnimationGroup>, 'Any', PeaceStand) — 사람을 태운 대기 동작 ('Additional:NoRiding' 은 빈 등)
                          사람: (Player<체형 폴더>, <갈래>, PeaceStand) — 남자는 여자 동작(HF)을 같이 쓴다

자리 맞추기 (2026-12-29 늑대 실측): 사람 탑승 동작의 _COM 은 사람 뿌리에서 6.7cm 위·똑바로 선 방향이다 → 사람 뿌리를
앉는 뼈 자리에 두고 방향은 똑바로 둔다. 앉는 뼈 방향은 탈것마다 기본 자세와 동작 사이가 크게 달라
(곰은 90도 남짓) 따라가면 사람이 눕는다 (web/dressroom/mount.js). 두 대기 동작은 짝이라 같은 시간으로 튼다.
같은 시트에 NPC 표본(Sample_…)·이름 없는 시험 행·모델 키가 겹치는 행이 있다 — 표본·이름 없는 것은 빼고 겹치면 앞 것.

표 (mounts.json, 시트·목차가 그대로면 다시 쓴다):
  {"list": [{"id": 모델 키, "name", "rarity", "kind", "desc", "icon", "prefab", "fbx", "seat", "reins": [[탈것 뼈, 사람 뼈]],
             "clip": 탈것 대기 줄기, "rider": {체형 폴더: 사람 탑승 줄기}}],
   "clips": {줄기: 자산 경로}}
줄기는 동작 탭과 같은 'clip:<줄기>' 모델로 꺼낸다 (service).
"""
from __future__ import annotations

import logging
from pathlib import Path

from .. import gamefiles as gf
from .. import gamesheet as G
from . import catalog as C
from . import motions as MO

log = logging.getLogger("mabi")

FORMAT = 1
PRE = "Assets/PatchableAssets/"
STATE = "PeaceStand"
# 탈것 동작 세트 → (갈래 id, 이름) — 이 순서로 하위 탭
KINDS = {"Horse": ("horse", "말"), "Deer_Default": ("deer", "사슴"), "DireWolf_Default": ("wolf", "늑대"),
         "MountBear_Default": ("bear", "곰"), "Donkey_Default": ("donkey", "당나귀")}
RARITY = ("Common", "Uncommon", "Rare", "Elite", "Epic", "Legendary")


def sheet_rows(sh: G.Sheets) -> list[dict]:
    """Ridable → [{name, desc, rarity, icon, model}] (행 머리 다섯 칸)."""
    s = sh.sheet("Ridable")
    out = []
    for i in range(s.count):
        r = s.reader(i)
        out.append({"name": r.s(), "desc": r.s(), "rarity": r.s(), "icon": r.s(), "model": r.s()})
    return out


def _stem(path: str) -> str:
    return path.rsplit("/", 1)[-1][:-4]


def build(rows: list[dict], som, states, paths) -> dict:
    """시트 행·모델 정의(som(모델 키) → dict | None)·동작 상태 행(motions.state_rows)·자산 경로 → 표.
    게임 목차에 prefab·fbx·동작이 다 있는 것만 둔다."""
    st = {(a, b, c): p for a, b, c, p in states}
    clips: dict[str, str] = {}
    lst, seen = [], set()
    for row in rows:
        mid = row["model"]
        if not mid or mid in seen or mid.startswith("Sample_") or not row["name"] or row["name"] == mid:
            continue
        d = som(mid)
        m = (d or {}).get("MountPartInfo") or {}
        kind = KINDS.get(m.get("AnimationGroup"))
        seats, cond = m.get("RiderSeatBoneNames") or [], m.get("RiderAnimationConditions") or []
        if not kind or not seats or not cond or not d.get("AssetPathToLoad") or not m.get("AvatarPath"):
            continue
        prefab, fbx = PRE + d["AssetPathToLoad"], PRE + m["AvatarPath"]
        pet = st.get((m["AnimationGroup"], "Any", STATE))
        rider = {f: st.get((MO.ACTORS[f], cond[0], STATE)) for f in C.FOLDERS}
        need = [prefab, fbx, pet and PRE + pet, *(p and PRE + p for p in rider.values())]
        if not all(p and p in paths for p in need):
            continue
        seen.add(mid)
        for p in (pet, *rider.values()):
            clips[_stem(p)] = PRE + p
        lst.append({"id": mid, "name": row["name"], "rarity": row["rarity"], "kind": kind[0], "desc": row["desc"],
                    "icon": row["icon"], "prefab": prefab, "fbx": fbx, "seat": seats[0],
                    "reins": [[a["MountPartBone"], a["RiderBone"]] for a in m.get("MountPartReinsAttachments") or []
                              if a.get("MountPartBone") and a.get("RiderBone")],
                    "clip": _stem(pet), "rider": {f: _stem(p) for f, p in rider.items()}})
    order = {k[0]: i for i, k in enumerate(KINDS.values())}
    rank = {r: i for i, r in enumerate(RARITY)}
    lst.sort(key=lambda e: (order[e["kind"]], rank.get(e["rarity"], len(RARITY))))   # 같은 등급 안은 시트 순서
    return {"list": lst, "clips": clips}


def load(cache_dir: Path, game_dir, paths, pack_stamp, som, opener=None) -> dict | None:
    """mounts.json — 시트·목차가 그대로면 저장한 것. 못 만들면 None (탈것 탭 없이 뜬다)."""
    def stamper(gd):
        return G.stamp(gd) + list(pack_stamp) + gf.res_stamp(Path(gd))

    def make(sh):
        return build(sheet_rows(sh), som, MO.state_rows(sh), paths)
    t, _fresh = G.cached(Path(cache_dir) / "mounts.json", FORMAT, game_dir, make, opener,
                         what="드레스룸 탈것 표", key="mounts", stamper=stamper)
    return t


def public(t: dict) -> dict:
    """화면에 줄 것 — 갈래·목록 (자산 경로는 뺀다)."""
    hide = ("icon", "prefab", "fbx")
    return {"kinds": [{"id": k, "name": n} for k, n in KINDS.values()],
            "list": [{k: v for k, v in e.items() if k not in hide} for e in t["list"]]}
