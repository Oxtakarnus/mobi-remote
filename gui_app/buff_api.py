"""'버프' 탭(web/buff.js)이 부르는 파이썬 쪽 (mm.buff.*). Api 가 이 클래스를 섞어 쓴다.

- 오버레이 켜기·자리·줄 설정은 settings.json 'buffOverlay' (Api.cfg_buff_overlay — 그대로 쓴다)
- 무엇을 그릴지는 오버레이 규칙(buff_overlay.shown)이 정한다. 탭은 그래도 거슬리는 것을 빼는 예외 목록 하나 (사용자 2026-12-27,
  캐릭터 공용): 오버레이가 아이콘으로 그린 적 있는 버프만 보여 주고, 체크를 풀면 뺀다 (mabi.buffs.prefs).
  능력치 합계 줄은 빼기 대상이 아니다.
- 칸마다 직업·효과 설명은 버프 표(스킬 버프의 desc·job)에서.
아이콘은 꺼내 둔 png 를 data URL 로 보낸다. 아직 안 꺼낸 것은 icon 이 비고 pending 이 참 — 화면이 잠시 뒤 다시 부른다.
"""
from __future__ import annotations

import base64
import logging

from mabi.buffs.table import HIDDEN

log = logging.getLogger("mabi")

ROWS = ("mine", "theirs", "debuffs")


class BuffApi:
    """self.bov(BuffOverlay | None), self.cfg_buff_overlay 를 쓴다."""

    def _buff_init(self) -> None:
        self._buff_urls: dict[str, str] = {}

    def buff_state(self) -> dict:
        bov = getattr(self, "bov", None)
        return {"cfg": self.cfg_buff_overlay(), "ok": bov is not None}

    def buff_list(self) -> dict:
        bov = getattr(self, "bov", None)
        if bov is None:
            return {"ok": False, "items": []}
        if not bov.ready():
            return {"ok": True, "loading": True, "items": []}
        hide = bov.prefs.hidden()
        items, pending = [], False
        for name, e in bov.prefs.seen().items():
            t = bov.table.get(e["buff"]) if e.get("buff") is not None else {}
            if t.get("hidden") or any(h in name for h in HIDDEN):   # 숨김 규칙이 늘기 전에 본 것
                continue
            url = self._buff_icon(bov, e.get("icon"))
            pending |= url is None and bool(e.get("icon"))
            row = e.get("row") if e.get("row") in ROWS else "mine"
            items.append({"name": name, "row": row, "job": t.get("job") or "", "desc": t.get("desc") or "",
                          "icon": url, "hidden": name in hide, "day": e.get("day")})
        items.sort(key=lambda i: (ROWS.index(i["row"]), i["name"]))
        return {"ok": True, "items": items, "pending": pending}

    def buff_hide(self, names, hide) -> dict:
        bov = getattr(self, "bov", None)
        if bov is None:
            return {"ok": False}
        names = [str(n) for n in (names if isinstance(names, list) else [names])]
        return {"ok": True, "hidden": bov.prefs.set_hidden(names, bool(hide))}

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
