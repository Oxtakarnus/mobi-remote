"""버프 오버레이에서 뺄 버프 — 데이터 폴더 buff_prefs.json (로컬 전용, 저장소·배포본에 안 넣는다).

{"hide": [이름, …], "seen": {이름: {"icon", "kind", "row", "buff", "day"}}}

- 무엇을 그릴지는 규칙(gui_app.buff_overlay.shown)이 정한다. 여기는 그래도 거슬리는 것을 이름으로 빼는 예외 목록 하나.
  캐릭터 공용이다 (사용자 2026-12-27 — 무기만 바꾸면 직업이 바뀌어 캐릭터별 목록은 관리가 안 된다).
- seen 은 오버레이가 아이콘으로 그린 적 있는 것 — '버프' 탭이 고를 목록으로 보여 준다.
- 예전 꼴(slots 별 hide·seen, 2026-12-24~27)은 읽을 때 합친다. 스카우터 기록으로 채운 것(src "scouter")은 버린다.
오버레이(화면 스레드)와 리모콘 API(작업 스레드)가 같이 부른다.
"""
from __future__ import annotations

import json
import logging
import threading
import time
from datetime import date
from pathlib import Path

log = logging.getLogger("mabi")

FILE = "buff_prefs.json"
SAVE_EVERY = 10.0   # 본 목록이 바뀌어도 이 초에 한 번만 쓴다
KEEP = ("icon", "kind", "row", "buff")


def _migrate(doc: dict) -> dict:
    hide = set(doc.get("hide") or [])
    seen = dict(doc["seen"]) if isinstance(doc.get("seen"), dict) else {}
    slots = doc.get("slots") if isinstance(doc.get("slots"), dict) else {}
    for s in slots.values():
        if not isinstance(s, dict):
            continue
        hide |= set(s.get("hide") or [])
        for k, v in (s.get("seen") or {}).items():
            if not isinstance(v, dict) or v.get("src") == "scouter":
                continue
            if k not in seen or (v.get("day") or "") > (seen[k].get("day") or ""):
                seen[k] = v
    return {"hide": sorted(hide), "seen": seen}


class BuffPrefs:
    def __init__(self, data_dir: Path):
        self.path = Path(data_dir) / FILE
        self._lock = threading.Lock()
        self._dirty = False
        self._saved = 0.0
        try:
            doc = json.loads(self.path.read_text(encoding="utf-8"))
        except FileNotFoundError:
            doc = {}
        except Exception as e:  # noqa: BLE001 — 깨진 파일이면 새로 시작 (고른 것만 잃는다)
            log.warning("버프 고르기 파일을 못 읽음 (%s) — 새로 시작", e)
            doc = {}
        self.doc = _migrate(doc if isinstance(doc, dict) else {})

    def hidden(self) -> frozenset[str]:
        with self._lock:
            return frozenset(self.doc["hide"])

    def set_hidden(self, names, hide: bool) -> list[str]:
        with self._lock:
            cur = set(self.doc["hide"])
            cur = cur | set(names) if hide else cur - set(names)
            self.doc["hide"] = sorted(cur)
            self._save()
            return list(self.doc["hide"])

    def see(self, data: dict[str, list[dict]]) -> None:
        """오버레이가 그린 아이콘 줄들 {row: [항목]} 을 본 목록에 더한다. 새 이름·줄 바뀜·날 바뀜만 저장 거리."""
        today = date.today().isoformat()
        with self._lock:
            seen = self.doc["seen"]
            for row, items in data.items():
                for it in items:
                    name = it.get("name")
                    if not name:
                        continue
                    new = {"icon": it.get("icon"), "kind": it.get("kind"), "row": row, "buff": it.get("buff")}
                    old = seen.get(name)
                    if old is None or any(old.get(k) != new[k] for k in KEEP) or old.get("day") != today:
                        seen[name] = {**new, "day": today}
                        self._dirty = True
            if self._dirty and time.monotonic() - self._saved > SAVE_EVERY:
                self._save()

    def seen(self) -> dict[str, dict]:
        with self._lock:
            return {k: dict(v) for k, v in self.doc["seen"].items()}

    def flush(self) -> None:
        with self._lock:
            if self._dirty:
                self._save()

    def _save(self) -> None:
        try:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            tmp = self.path.with_suffix(".tmp")
            tmp.write_text(json.dumps(self.doc, ensure_ascii=False, indent=1), encoding="utf-8")
            tmp.replace(self.path)
            self._dirty, self._saved = False, time.monotonic()
        except OSError as e:
            log.warning("버프 고르기 파일을 못 씀 (%s)", e)
