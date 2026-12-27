"""'버프' 탭(web/buff.js)이 부르는 파이썬 쪽 (mm.buff.*). Api 가 이 클래스를 섞어 쓴다.

- 오버레이 켜기·자리·줄 설정은 settings.json 'buffOverlay' (Api.cfg_buff_overlay — 그대로 쓴다)
- 고를 목록은 우리 버프 표에서 만든다 (사용자 2026-12-27):
  · 직업 스킬·시즌 스킬 버프 전부 — 본 적 없어도, 직업 상관없이 (무기만 바꾸면 그 직업이다). 표 catalog
  · 스킬도 순수 능력치도 아닌 특수 버프(룬 발동·던전 효과 등)는 오버레이가 그린 적 있는 것만 — job '기타'
  · 순수 능력치 버프(합계 줄로 가는 것)와 음식은 고를 거리가 아니라 뺀다
  묶음은 내 것(mine) · 남의 것(theirs, 파티 시너지) · 해로운 것(debuffs)
- 캐릭터별로 숨긴 이름은 데이터 폴더 buff_prefs.json (mabi.buffs.prefs)
- 지금 캐릭터는 패킷 캐릭터 이름을 profile 슬롯에 맞춘 것 (BuffOverlay.current_slot)
아이콘은 꺼내 둔 png 를 data URL 로 보낸다. 아직 안 꺼낸 것은 icon 이 비고 pending 이 참 — 화면이 잠시 뒤 다시 부른다.
"""
from __future__ import annotations

import base64
import logging

from mabi import profile as prof
from mabi.buffs.table import FOOD_ICON, HIDDEN

log = logging.getLogger("mabi")

ROWS = ("mine", "theirs", "debuffs")
OTHER = "기타"


class BuffApi:
    """self.bov(BuffOverlay | None), self.paths, self.cfg_buff_overlay 를 쓴다."""

    def _buff_init(self) -> None:
        self._buff_urls: dict[str, str] = {}

    def buff_state(self) -> dict:
        bov = getattr(self, "bov", None)
        cur = bov.current_slot() if bov else None
        chars = []
        for c in prof.chars(self.paths):
            n = dict(slot=int(c["slot"]), name=c.get("name") or "")
            if bov:
                n["hidden"] = len(bov.prefs.hidden(n["slot"]))
            chars.append(n)
        return {"cfg": self.cfg_buff_overlay(), "current": cur, "chars": chars, "ok": bov is not None}

    def buff_list(self, slot) -> dict:
        bov = getattr(self, "bov", None)
        if bov is None:
            return {"ok": False, "items": []}
        if not bov.ready():
            return {"ok": True, "loading": True, "items": []}
        slot = int(slot)
        hide = bov.prefs.hidden(slot)
        items, pending = [], False
        for name, c in self._buff_catalog(bov, slot).items():
            url = self._buff_icon(bov, c.get("icon"))
            pending |= url is None and bool(c.get("icon"))
            items.append({"name": name, "row": c["row"], "job": c["job"], "desc": c.get("desc") or "", "icon": url,
                          "hidden": name in hide})
        items.sort(key=lambda i: (ROWS.index(i["row"]), i["job"] == OTHER, i["job"], i["name"]))
        return {"ok": True, "slot": slot, "items": items, "pending": pending}

    def buff_hide(self, slot, names, hide) -> dict:
        bov = getattr(self, "bov", None)
        if bov is None:
            return {"ok": False}
        names = [str(n) for n in (names if isinstance(names, list) else [names])]
        return {"ok": True, "hidden": bov.prefs.set_hidden(int(slot), names, bool(hide))}

    def _buff_catalog(self, bov, slot: int) -> dict[str, dict]:
        """표의 스킬 버프 + 이 캐릭터에서 본 특수 버프 (같은 이름이면 표 쪽)."""
        out = dict(bov.table.catalog())
        for name, e in bov.prefs.seen(slot).items():
            if name in out or e.get("icon") == FOOD_ICON or any(h in name for h in HIDDEN):
                continue
            rows = bov.table.by_name(name)
            if not rows or all(r.get("stats") and not r.get("skill_icon") for r in rows) \
                    or all(r.get("food") or r.get("hidden") for r in rows):
                continue   # 합계 줄로만 가는 버프 (옛 기록에 남은 것)
            row = "debuffs" if e.get("kind") == "Debuff" else e.get("row") if e.get("row") in ROWS else "mine"
            out[name] = {"row": row, "job": OTHER, "desc": "", "icon": e.get("icon")}
        return out

    def _buff_icon(self, bov, icon: str | None) -> str | None:
        if not icon or bov.icons is None:
            return None
        url = self._buff_urls.get(icon)
        if url:
            return url
        f = bov.icons.path(icon)
        if f is None:
            return None
        try:
            url = "data:image/png;base64," + base64.b64encode(f.read_bytes()).decode()
        except OSError:
            return None
        self._buff_urls[icon] = url
        return url
