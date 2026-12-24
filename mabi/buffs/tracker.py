"""내 캐릭터에 걸린 버프 — 패킷 buff.add · buff.refresh · buff.expire 로 따라간다 (packets/STATES.md '버프').

(대상, 버프 개체)로 붙음↔끝남 짝이 맞는다. 끝남은 지속보다 일찍 오는 때가 많아 (조건으로 끝나는 버프) 남은 시간은
지속으로 세되 지우는 것은 끝남 패킷으로 한다. 끝남을 놓쳤을 때를 위해 지속이 STALE 초 넘게 지난 것은 버린다.
내 오브젝트 번호(state.me)는 맵마다 바뀐다 — 바뀌면 처음부터. 켜기 전에 붙은 버프는 갱신이 올 때 나타난다.
패킷 받는 스레드가 feed, 화면 스레드가 snapshot 을 부른다.
"""
from __future__ import annotations

import threading
import time
from dataclasses import dataclass

FOREVER = -1e9   # 지속 칸이 이보다 작으면 영구 (실측 -9.46e10)
STALE = 3.0


@dataclass
class Buff:
    inst: int
    buff: int
    caster: int | None
    dur: float | None    # None = 영구
    stack: int
    at: float            # 마지막으로 붙거나 갱신된 때 (monotonic)
    order: int           # 처음 붙은 차례 (줄 순서가 흔들리지 않게)

    def left(self, now: float) -> float | None:
        return None if self.dur is None else max(0.0, self.dur - (now - self.at))


class BuffTracker:
    def __init__(self):
        self._lock = threading.Lock()
        self.me: int | None = None
        self.live: dict[int, Buff] = {}
        # 남(파티원 등)이 자기 자신에게 건 시간 있는 버프 {(대상, 개체): Buff}. 장판형 버프는 장판 안 사람에게 영구로 붙고
        # 건 사람에게만 장판 유지 시간짜리가 하나 더 붙는다 (신념의 요새: 건 사람 12초 + 안에 선 모두 영구, 12초 뒤 다 같이
        # 끝남, caps/fortress-1224). 영구 쪽에 남은 시간을 빌려 주려고 둔다. 내 것은 live 에 있다.
        self.timers: dict[tuple[int, int], Buff] = {}
        self._n = 0

    def feed(self, key: str, v: dict, me: int | None) -> None:
        if me is None:
            return
        with self._lock:
            if me != self.me:
                self.me, self.live, self.timers = me, {}, {}
            if v.get("inst") is None:
                return
            if v.get("actor") != me:
                self._other(key, v)
                return
            inst = v["inst"]
            if key == "buff.expire":
                self.live.pop(inst, None)
                return
            if v.get("buff") is None:
                return
            dur = v.get("dur")
            dur = None if dur is None or dur < FOREVER else float(dur)
            old = self.live.get(inst)
            if old is None:
                self._n += 1
            self.live[inst] = Buff(inst, v["buff"], v.get("caster"), dur, int(v.get("stack") or 1),
                                   time.monotonic(), old.order if old else self._n)

    def _other(self, key: str, v: dict) -> None:
        k = (v["actor"], v["inst"])
        if key == "buff.expire":
            self.timers.pop(k, None)
            return
        dur = v.get("dur")
        if v.get("buff") is None or v.get("caster") != v["actor"] or dur is None or dur < FOREVER:
            return
        self.timers[k] = Buff(v["inst"], v["buff"], v["actor"], float(dur), int(v.get("stack") or 1), time.monotonic(), 0)

    def snapshot(self, now: float | None = None) -> list[Buff]:
        now = time.monotonic() if now is None else now
        with self._lock:
            for k in [k for k, b in self.live.items() if b.dur is not None and now - b.at > b.dur + STALE]:
                del self.live[k]
            return sorted(self.live.values(), key=lambda b: b.order)

    def caster_timers(self, now: float | None = None) -> list[Buff]:
        """남이 자기에게 건 시간 있는 버프 (끝남을 놓친 것은 지속 + STALE 뒤 버린다)."""
        now = time.monotonic() if now is None else now
        with self._lock:
            for k in [k for k, b in self.timers.items() if now - b.at > b.dur + STALE]:
                del self.timers[k]
            return list(self.timers.values())

    def clear(self) -> None:
        with self._lock:
            self.live, self.timers = {}, {}
