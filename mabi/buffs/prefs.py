"""캐릭터별 버프 고르기 — 데이터 폴더 buff_prefs.json (로컬 전용, 저장소·배포본에 안 넣는다).

{"slots": {"<슬롯>": {"hide": [이름, …], "seen": {이름: {"icon", "kind", "skill", "row", "day", "src"}}}}}

- 이름으로 고른다. 오버레이가 같은 이름을 한 칸으로 합치고, 같은 버프가 id 여럿으로 온다 (기세·벽력타 id 둘).
- seen 은 고를 목록이다. 오버레이가 그린 것(src "seen")과 스카우터 기록에서 가져온 것(src "scouter", row 없음)을 모은다.
- row 는 그 버프가 마지막으로 들어간 줄 (mine·theirs·debuffs). 화면이 줄별로 묶는 데만 쓴다.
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
KEEP = ("icon", "kind", "skill", "row")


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
        self.doc = {"slots": doc.get("slots") if isinstance(doc.get("slots"), dict) else {}}

    def _slot(self, slot) -> dict:
        s = self.doc["slots"].setdefault(str(slot), {})
        s.setdefault("hide", [])
        s.setdefault("seen", {})
        return s

    def hidden(self, slot) -> frozenset[str]:
        with self._lock:
            s = self.doc["slots"].get(str(slot))
            return frozenset(s.get("hide", ())) if s else frozenset()

    def set_hidden(self, slot, names, hide: bool) -> list[str]:
        with self._lock:
            s = self._slot(slot)
            cur = set(s["hide"])
            cur = cur | set(names) if hide else cur - set(names)
            s["hide"] = sorted(cur)
            self._save()
            return list(s["hide"])

    def see(self, slot, data: dict[str, list[dict]]) -> None:
        """오버레이가 그린 줄들 {row: [항목]} 을 본 목록에 더한다. 새 이름·줄 바뀜만 저장 거리."""
        today = date.today().isoformat()
        with self._lock:
            seen = self._slot(slot)["seen"]
            for row, items in data.items():
                for it in items:
                    name = it.get("name")
                    if not name:
                        continue
                    new = {"icon": it.get("icon"), "kind": it.get("kind"), "skill": bool(it.get("skill")), "row": row}
                    old = seen.get(name)
                    if old is None or any(old.get(k) != new[k] for k in KEEP) or old.get("day") != today:
                        seen[name] = {**new, "day": today, "src": "seen"}
                        self._dirty = True
            if self._dirty and time.monotonic() - self._saved > SAVE_EVERY:
                self._save()

    def seed(self, slot, entries: dict[str, dict]) -> int:
        """스카우터 기록 등에서 가져온 {이름: {icon, kind, skill}} 중 아직 없는 것만 더한다. 더한 수."""
        with self._lock:
            seen = self._slot(slot)["seen"]
            n = 0
            for name, e in entries.items():
                if name not in seen:
                    seen[name] = {"icon": e.get("icon"), "kind": e.get("kind"), "skill": bool(e.get("skill")),
                                  "row": None, "day": None, "src": "scouter"}
                    n += 1
            if n:
                self._save()
            return n

    def seen(self, slot) -> dict[str, dict]:
        with self._lock:
            s = self.doc["slots"].get(str(slot))
            return {k: dict(v) for k, v in (s or {}).get("seen", {}).items()}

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
