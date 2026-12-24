"""스카우터 라이트(딜 측정기) 기록에서 캐릭터별로 받은 적 있는 버프 id — 버프 고르기 목록을 처음 채우는 데만 쓴다.

기록: %APPDATA%\\mls\\combat_records.db (SQLite) 표 combat_records 의 character_name · data(JSON).buffStats[].sheetId
(sheetId = 게임 Buff 시트 행 id = 패킷 버프 종류, packets/STATES.md '버프'). 읽기 전용으로 열고, 없거나 못 열면 빈 값.
캐릭터 이름이 들어 있는 남의 프로그램 기록이라 읽은 값은 로컬 고르기 파일에만 쓴다.
"""
from __future__ import annotations

import json
import logging
import os
import sqlite3
from pathlib import Path

log = logging.getLogger("mabi")


def db_path() -> Path:
    return Path(os.environ.get("APPDATA", "")) / "mls" / "combat_records.db"


def buff_ids_by_name(db: Path | None = None) -> dict[str, set[int]]:
    db = db or db_path()
    if not db.exists():
        return {}
    out: dict[str, set[int]] = {}
    try:
        con = sqlite3.connect(f"file:{db.as_posix()}?mode=ro", uri=True, timeout=2)
        try:
            for name, data in con.execute("select character_name, data from combat_records"):
                try:
                    stats = json.loads(data).get("buffStats") or []
                except (TypeError, ValueError):
                    continue
                ids = out.setdefault(name or "", set())
                ids.update(int(b["sheetId"]) for b in stats if isinstance(b, dict) and b.get("sheetId") is not None)
        finally:
            con.close()
    except sqlite3.Error as e:
        log.info("스카우터 기록을 못 읽음 (%s)", e)
        return {}
    out.pop("", None)
    return out
