"""'버프' 탭(web/buff.js)이 부르는 파이썬 쪽 (mm.buff.*). Api 가 이 클래스를 섞어 쓴다.

- 오버레이 켜기·자리·줄 설정은 settings.json 'buffOverlay' (Api.cfg_buff_overlay — 그대로 쓴다)
- 캐릭터별로 어떤 버프를 그릴지는 데이터 폴더 buff_prefs.json (mabi.buffs.prefs). 고를 목록은 오버레이가 그 캐릭터에서
  그린 버프 + 스카우터 라이트 기록에 그 캐릭터 이름으로 남은 버프 (처음 열 때 한 번, mabi.buffs.scouter)
- 지금 캐릭터는 패킷 캐릭터 이름을 profile 슬롯에 맞춘 것 (BuffOverlay.current_slot)
아이콘은 꺼내 둔 png 를 data URL 로 보낸다. 아직 안 꺼낸 것은 icon 이 비고 pending 이 참 — 화면이 잠시 뒤 다시 부른다.
"""
from __future__ import annotations

import base64
import logging
import threading

from mabi import profile as prof
from mabi.buffs.table import FOOD_ICON, HIDDEN

log = logging.getLogger("mabi")

ROWS = ("mine", "theirs", "debuffs", "scouter")   # 화면 묶음 순서 (scouter = 기록에만 있고 아직 안 본 것)


class BuffApi:
    """self.bov(BuffOverlay | None), self.paths, self.cfg_buff_overlay 를 쓴다."""

    def _buff_init(self) -> None:
        self._buff_lock = threading.Lock()
        self._buff_urls: dict[str, str] = {}
        self._buff_seeded: set[str] = set()
        self._scouter_ids: dict[str, set[int]] | None = None

    def buff_state(self) -> dict:
        bov = getattr(self, "bov", None)
        cur = bov.current_slot() if bov else None
        chars = []
        for c in prof.chars(self.paths):
            n = dict(slot=int(c["slot"]), name=c.get("name") or "")
            if bov:
                n["seen"] = len(bov.prefs.seen(n["slot"]))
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
        self._buff_seed(bov, slot)
        hide = bov.prefs.hidden(slot)
        food = bool(self.cfg_buff_overlay().get("food"))
        items, pending = [], False
        for name, e in bov.prefs.seen(slot).items():
            if not food and e.get("icon") == FOOD_ICON:   # 음식을 끈 동안은 고를 것도 없다
                continue
            if any(h in name for h in HIDDEN):   # 숨김 이름을 늘리기 전에 본 것 (표시안됨 등)
                continue
            url = self._buff_icon(bov, e.get("icon"))
            pending |= url is None and bool(e.get("icon"))
            row = "debuffs" if e.get("kind") == "Debuff" else (e.get("row") or "scouter")
            items.append({"name": name, "row": row, "skill": bool(e.get("skill")), "icon": url,
                          "hidden": name in hide, "day": e.get("day")})
        items.sort(key=lambda i: (ROWS.index(i["row"]) if i["row"] in ROWS else 9, not i["skill"], i["name"]))
        return {"ok": True, "slot": slot, "items": items, "pending": pending}

    def buff_hide(self, slot, names, hide) -> dict:
        bov = getattr(self, "bov", None)
        if bov is None:
            return {"ok": False, "items": []}
        names = [str(n) for n in (names if isinstance(names, list) else [names])]
        bov.prefs.set_hidden(int(slot), names, bool(hide))
        return self.buff_list(slot)

    def _buff_seed(self, bov, slot: int) -> None:
        """스카우터 기록에 이 캐릭터 이름으로 남은 버프를 고를 목록에 더한다 (슬롯마다 한 번)."""
        with self._buff_lock:
            if str(slot) in self._buff_seeded:
                return
            self._buff_seeded.add(str(slot))
            if self._scouter_ids is None:
                from mabi.buffs import scouter
                self._scouter_ids = scouter.buff_ids_by_name()
        name = next((c.get("name") for c in prof.chars(self.paths) if int(c["slot"]) == slot), None)
        ids = self._scouter_ids.get(name or "", set())
        entries = {}
        for bid in ids:
            e = bov.table.get(bid)
            if e.get("name") and not e.get("hidden") and not e.get("food"):
                entries.setdefault(e["name"], {"icon": e.get("skill_icon") or e.get("icon"), "kind": e.get("kind"),
                                               "skill": bool(e.get("skill_icon"))})
        n = bov.prefs.seed(slot, entries)
        if n:
            log.info("버프 탭: 스카우터 기록에서 슬롯 %s 버프 %d개를 목록에 더함", slot, n)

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
