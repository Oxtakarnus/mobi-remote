"""버프 오버레이 — 내 캐릭터에 걸린 버프를 게임 화면 위에 크게 띄운다 (2026-12-24 사용자 구상, WoW 애드온처럼).

게임 기본 표시는 20×26 픽셀 공용 그림이라 무슨 버프인지 알 수 없다. 패킷으로 따라간 버프(mabi.buffs.tracker)를
게임 시트 버프 표(mabi.buffs.table)로 이름·종류·아이콘을 붙여 건 쪽으로 세 줄을 그린다 (rows):
  내 것    내 스킬·룬 효과 — 큰 아이콘
  남의 것  파티원 스킬 등 — 조금 작게
  해로움   Debuff — 작게, 빨간 테두리
칸마다 아이콘 + 남은 초 + 지난 시간 덮개 + 중첩(오른쪽 아래). 스킬에서 나온 버프는 스킬 아이콘, 아니면 게임 버프 그림에
이름을 붙인다 (그림만으로는 구분이 안 된다). 게임 내부 버프(이름에 '비표시' 등)는 그리지 않는다.

개발 중이라 캡처에 잡힌다 (사용자 2026-12-24: 밖에서도 보이게). 대신 봇이 화면을 찍는 동안만 숨는다 (screen.add_grab_veil —
작업 큐 오버레이가 캡처 제외가 안 걸린 PC 에서 쓰는 것과 같다). 클릭은 통과하고 포커스를 가져가지 않는다.
자리: 게임 퀵슬롯(가운데 아래) 바로 위 (사용자 2026-12-24). 줄은 아래에서 위로 — 내 것이 퀵슬롯 바로 위, 그 위에 남의 것·해로움.
설정(settings.json 'buffOverlay'): on · x(가운데)·y(아래 끝, 게임 화면 %) · size(s/m/l) · mine · theirs · debuffs · per(한 줄 칸 수).
무엇을 아이콘으로 그릴지는 규칙(shown — 내게 걸린 해로운 것, 지속 시간 있는 스킬 버프 …)으로 정하고, 그래도 거슬리는
것만 '버프' 탭에서 이름으로 뺀다 (buffs.prefs, 캐릭터 공용 — 사용자 2026-12-27). 음식 버프는 아이콘으로 안 그리고
능력치만 합계 줄에 더한다 (사용자 2026-12-27: 표시를 고를 거리도 아니다).
아이콘은 원래 비율 그대로 칸 안에 맞춘다 (게임 버프 그림은 세로로 길다).
한 줄이 per 칸을 넘으면 그 위로 줄을 더 쌓는다 (layout).
능력치만 오르내리는 버프(룬·조건 버프 등, 표의 stats)는 아이콘 대신 맨 아래 합계 줄 하나로 — '공격력 +25% · 치명타 확률 +5%'
(사용자 2026-12-24: 시간·중첩 없이 계열별 합만). 스킬·시즌 스킬 버프와 장판, 특수 효과가 섞인 버프는 켜지고 꺼지는 때를 봐야
해서 지금처럼 아이콘 (summarize).
"""
import ctypes
import logging
import math
import threading
import time

from PySide6.QtCore import QObject, QPointF, QRectF, Qt, QTimer, Signal, Slot
from PySide6.QtGui import QColor, QFont, QFontMetricsF, QPainter, QPainterPath, QPen, QPixmap
from PySide6.QtWidgets import QWidget

from mabi import screen as scr
from mabi.buffs import stats as bstats
from mabi.buffs.prefs import BuffPrefs

from .queue_overlay import _game_rect, to_logical

log = logging.getLogger("mabi")

# 기본은 꺼짐 — 버프 탭에서 켠다 (게임 위에 뜨는 창이라 받는 사람이 고르게)
DEFAULTS = {"on": False, "x": 50, "y": 87, "size": "m", "mine": True, "theirs": True, "debuffs": True, "per": 12}
CHOICES = {"size": ("s", "m", "l")}
RANGES = {"x": (0, 100), "y": (0, 100), "per": (3, 40)}
FLAGS = ("on", "mine", "theirs", "debuffs")
ICON = {"s": 36, "m": 46, "l": 58}   # 내 버프 아이콘 한 변 (논리 픽셀). 남의 것은 THEIRS 배, 해로움은 SMALL 배
THEIRS = 0.8
SMALL = 0.62
GAP = 0.14
ENDING = 3.0                          # 이 초 아래면 테두리를 깜빡인다
FIELD_MIN = 5.0                       # 장판 유지 시간으로 빌려 올 건 사람 버프의 최소 지속 (신념의 등불 2초 맥박은 빼려고)
RED, GOLD, CYAN = QColor(230, 70, 70), QColor(255, 196, 70), QColor(90, 210, 255)
UP, DOWN = QColor(130, 235, 140), QColor(255, 120, 110)   # 합계 줄: 좋아짐 · 나빠짐
SUM_K = 0.36                          # 합계 줄 글자 크기 (아이콘 한 변 배)
FIELD_IN, FIELD_TIME = QColor(110, 220, 120), QColor(185, 135, 255)   # 장판 안(효과 받는 중) · 장판 유지 시간
FIELD_TIME_IDS = frozenset({513696161})   # 확인한 장판 유지 시간 버프 (신념의 요새 건 사람 12초, caps/fortress-1224)


def clean(v) -> dict:
    v = v if isinstance(v, dict) else {}
    out = dict(DEFAULTS)
    for k in FLAGS:
        if isinstance(v.get(k), bool):
            out[k] = v[k]
    for k, opts in CHOICES.items():
        if v.get(k) in opts:
            out[k] = v[k]
    for k, (lo, hi) in RANGES.items():
        if isinstance(v.get(k), (int, float)) and not isinstance(v.get(k), bool):
            out[k] = int(min(hi, max(lo, v[k])))
    return out


def field_timers(buffs, timers, table, me, now: float) -> dict[tuple, tuple[float, float, int]]:
    """{(건 사람, 이름): (남은 시간, 지속, 버프 id)} — 장판 유지 시간. 건 사람이 자기에게 건 같은 이름의 시간 있는 버프
    (FIELD_MIN 초 이상). 내가 건 것은 buffs(내 것)에, 남이 건 것은 timers 에 있다."""
    out: dict[tuple, tuple[float, float, int]] = {}
    for b in [b for b in buffs if b.caster == me] + list(timers or ()):
        name = (table.get(b.buff) or {}).get("name") if table else None
        if not name or b.dur is None or b.dur < FIELD_MIN:
            continue
        k, left = (b.caster, name), b.left(now)
        if k not in out or left > out[k][0]:
            out[k] = (left, b.dur, b.buff)
    return out


def shown(e: dict, left, stack: int, typ) -> bool:
    """아이콘으로 그리나 (사용자 2026-12-27 — 하나하나 고르지 않고 규칙으로):
      내게 걸린 해로운 것은 늘 · 장판은 늘
      스킬·시즌 스킬 버프는 지속 시간이 있으면 (켜진 때·꺼질 때를 본다). 영구인데 능력치뿐이면 패시브 — 합계 줄로만
      그 밖(룬·장비·던전 효과)은 능력치뿐이면 합계 줄로만. 아니면 지속 시간이 있거나 중첩이 쌓일 때 (침식)
    영구 특수 효과인데 중첩도 없으면(궁극기 면역 등) 안 그린다."""
    if e.get("kind") == "Debuff" or typ:
        return True
    if e.get("skill_icon"):
        return left is not None or not e.get("stats")
    return not e.get("stats") and (left is not None or stack > 1)


def rows(buffs, table, me, now: float, cfg: dict, timers=(), field_ids: set | None = None) -> dict[str, list]:
    """그릴 것 {mine, theirs, debuffs, _stats}: 아이콘 항목 {buff, name, icon, skill, left, dur, stack, theirs, type}.
      mine    내가 건 이로운 버프 · theirs 남이 건 이로운 버프 · debuffs 내게 걸린 해로운 것 (누가 걸었든)
      _stats  능력치 줄 [(stats, 중첩, stack_fx)] — 걸린 능력치 버프 전부 (아이콘으로도 그리는 것 포함, summarize 가 합계로)
    무엇을 아이콘으로 그릴지는 shown. 장판형은 두 칸 (사용자 2026-12-24, 테두리 색): type "in" = 장판 안(효과 받는 중,
    영구, 숫자 없음) · "time" = 장판 유지 시간(건 사람의 시간 버프). 남이 건 장판은 내가 안에 있을 때만 유지 시간 칸을
    만든다. 유지 시간 버프 id 는 field_ids 에 모은다.
    아이콘은 같은 칸·같은 type 에서 이름이 같으면 하나로 — 남은 시간이 가장 긴 것, 중첩은 큰 쪽 (신념의 등불 영구 8개,
    기세·벽력타 id 둘). 능력치는 id 마다 하나 (한 룬이 같은 이름 다른 id 로 여러 효과 — 다 더한다)."""
    field_ids = set(FIELD_TIME_IDS) if field_ids is None else field_ids
    fields = field_timers(buffs, timers, table, me, now)
    items: list[dict] = []
    stat_of: dict[int, tuple] = {}
    for b in buffs:
        e = table.get(b.buff) if table else {}
        if not e.get("name") or e.get("hidden"):
            continue
        if e.get("stats"):
            old = stat_of.get(b.buff)
            if old is None or b.stack > old[1]:
                stat_of[b.buff] = (e["stats"], b.stack, bool(e.get("stack_fx")))
        if e.get("food"):   # 음식은 능력치 합계로만
            continue
        left, f, typ = b.left(now), fields.get((b.caster, e["name"])), None
        if left is None and f:
            typ = "in"
            field_ids.add(f[2])
            if b.caster != me:
                items.append(_item(table.get(f[2]) or e, f[2], f[0], f[1], 1, b.caster, me, b.order, "time"))
        elif left is not None and b.buff in field_ids:
            typ = "time"
        if shown(e, left, b.stack, typ):
            items.append(_item(e, b.buff, left, b.dur, b.stack, b.caster, me, b.order, typ))
    best: dict[tuple, dict] = {}
    for it in items:
        row = "debuffs" if it["kind"] == "Debuff" else "theirs" if it["theirs"] else "mine"
        k = (row, it["name"], it["type"])
        old = best.get(k)
        if old is None:
            best[k] = it
            continue
        old["stack"] = max(old["stack"], it["stack"])
        left = it["left"]
        if (left if left is not None else math.inf) > (old["left"] if old["left"] is not None else math.inf):
            it["stack"], it["order"] = old["stack"], min(old["order"], it["order"])
            best[k] = it
    out: dict[str, list] = {"mine": [], "theirs": [], "debuffs": []}
    for (row, _, _), it in sorted(best.items(), key=lambda x: (not x[1]["skill"], x[1]["order"], x[1]["type"] or "")):
        if cfg.get(row, True):   # 스킬 버프가 앞, 장판은 효과(in) 다음 유지 시간(time)
            out[row].append(it)
    out["_stats"] = list(stat_of.values())
    return out


SIZES = (("mine", 1.0), ("theirs", THEIRS), ("debuffs", SMALL))


def layout(data: dict[str, list[dict]], big: float, per: int) -> tuple[list[tuple[str, float, list[dict]]], float]:
    """그릴 줄 [(줄 이름, 칸 크기, 항목)] — 아래에서 위 차례. 한 줄이 per 칸을 넘으면 그 위로 이어 쌓는다. 그리고 전체 높이."""
    lines, h = [], 0.0
    f = big * SUM_K
    for chunk in wrap_summary(data.get("summary") or [], f, per * big * (1 + GAP)):   # 합계 줄이 맨 아래 (퀵슬롯 바로 위)
        lines.append(("summary", f, chunk))
        h += summary_height(f)
    for key, k in SIZES:
        items = data.get(key) or []
        s = big * k
        for i in range(0, len(items), max(1, per)):
            chunk = items[i:i + per]
            lines.append((key, s, chunk))
            h += line_height(s, chunk)
    return lines, h


def chip_width(text: str, f: float) -> float:
    """합계 알약 폭 어림 (한글은 글자 크기만큼, 숫자·기호는 0.6배) — 줄 나누기용. 그리기는 실제 글자 폭으로 한다."""
    return sum(f if ord(c) > 0x2000 else f * 0.6 for c in text) + f * 1.1 + f * 0.4


def wrap_summary(items: list, f: float, width: float) -> list[list]:
    """합계 알약을 폭 width 안에 들게 줄로 나눈다 (아이콘 줄 per 칸 폭과 같게)."""
    out, cur, w = [], [], 0.0
    for it in items:
        cw = chip_width(stat_text(*it), f)
        if cur and w + cw > width:
            out.append(cur)
            cur, w = [], 0.0
        cur.append(it)
        w += cw
    return out + ([cur] if cur else [])


def summary_height(f: float) -> float:
    return f * 2.0


def line_height(s: float, items: list[dict]) -> float:
    return s + (20 if any(not it["skill"] for it in items) else 0) + s * GAP + s * 0.12   # 이름이 붙는 칸이 있으면 글자 몫


def _item(e: dict, buff: int, left, dur, stack: int, caster, me, order: int, typ) -> dict:
    return {"buff": buff, "name": e.get("name"), "left": left, "dur": dur, "stack": stack,
            "theirs": caster is not None and caster != me, "kind": e.get("kind"),
            "icon": e.get("skill_icon") or e.get("icon"), "skill": bool(e.get("skill_icon")), "order": order, "type": typ}


def summarize(data: dict[str, list]) -> dict[str, list]:
    """rows 의 _stats 를 'summary' [(능력치, [(합, 단위)])] 로 바꾼다. 합계는 숨김과 상관없이 걸린 것 전부."""
    out = {k: v for k, v in data.items() if k != "_stats"}
    out["summary"] = bstats.total(data.get("_stats") or ())
    return out


def stat_text(stat: str, parts: list[tuple[float, str]]) -> str:
    return stat + " " + " ".join(f"{v:+g}{u}" for v, u in parts)


def fit(r: QRectF, w: float, h: float) -> QRectF:
    """r 안에 w×h 비율 그대로 가운데 맞춘 칸."""
    if w <= 0 or h <= 0:
        return QRectF(r)
    k = min(r.width() / w, r.height() / h)
    return QRectF(r.center().x() - w * k / 2, r.center().y() - h * k / 2, w * k, h * k)


def seconds(left: float | None) -> str:
    if left is None:
        return ""
    if left >= 60:
        return f"{int(left // 60)}분"
    return f"{left:.1f}" if left < 10 else f"{int(left)}"


class BuffWindow(QWidget):
    def __init__(self, service: "BuffOverlay"):
        super().__init__(None, Qt.FramelessWindowHint | Qt.WindowStaysOnTopHint | Qt.Tool
                         | Qt.WindowTransparentForInput | Qt.WindowDoesNotAcceptFocus)
        self.setAttribute(Qt.WA_TranslucentBackground)
        self.setAttribute(Qt.WA_ShowWithoutActivating)
        self.svc = service
        self.data: dict[str, list[dict]] = {}
        self.size_px = ICON["m"]
        self.per = DEFAULTS["per"]
        self.font = QFont("Malgun Gothic")

    def _font(self, px: float) -> QFont:
        f = QFont(self.font)
        f.setPixelSize(max(8, round(px)))
        f.setWeight(QFont.Bold)
        return f

    def paintEvent(self, e):  # noqa: N802
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        p.setRenderHint(QPainter.SmoothPixmapTransform)
        y = float(self.height())  # 아래에서 위로 쌓는다
        blink = int(time.monotonic() * 4) % 2 == 0
        for key, s, items in layout(self.data, self.size_px, self.per)[0]:
            if key == "summary":
                self._summary(p, y - summary_height(s), s, items)
                y -= summary_height(s)
                continue
            gap = s * GAP
            top = y - line_height(s, items) + gap + s * 0.12
            widths = [max(s, 74.0) if not it["skill"] else s for it in items]   # 이름이 붙는 칸은 넓게
            x = (self.width() - sum(widths) - gap * (len(items) - 1)) / 2
            for it, cell in zip(items, widths):
                self._cell(p, QRectF(x + (cell - s) / 2, top, s, s), it, key == "debuffs", blink, not it["skill"], cell)
                x += cell + gap
            y -= line_height(s, items)
        p.end()

    def _cell(self, p: QPainter, r: QRectF, it: dict, bad: bool, blink: bool, label: bool, cell: float) -> None:
        s = r.width()
        rad = s * 0.18
        clip = QPainterPath()
        clip.addRoundedRect(r, rad, rad)
        pm = self.svc.pixmap(it["icon"])
        p.save()
        p.setClipPath(clip)
        p.fillRect(r, QColor(20, 22, 28, 220))
        if pm is not None:
            p.drawPixmap(fit(r, pm.width(), pm.height()), pm, QRectF(pm.rect()))
        else:
            self._outlined(p, it["name"][:2], r, self._font(s * 0.34), QColor(240, 240, 240), Qt.AlignCenter)
        left, dur = it["left"], it["dur"]
        if left is not None and dur:
            spent = 1 - min(1.0, left / dur)
            if spent > 0:
                pie = QPainterPath()
                c = r.center()
                pie.moveTo(c)
                pie.arcTo(r.adjusted(-s, -s, s, s), 90, -360 * spent)
                pie.closeSubpath()
                p.fillPath(pie, QColor(0, 0, 0, 150))
        p.restore()
        ending = left is not None and left < ENDING
        field = {"in": FIELD_IN, "time": FIELD_TIME}.get(it.get("type"))
        color = RED if bad else (GOLD if ending and blink else field or QColor(255, 255, 255, 70))
        p.setPen(QPen(color, max(1.5, s * (0.07 if bad or ending else 0.06 if field else 0.03))))
        p.setBrush(Qt.NoBrush)  # 앞 칸의 점 붓이 테두리 안을 칠하지 않게
        p.drawRoundedRect(r, rad, rad)
        txt = seconds(left)
        if txt:  # 남은 시간은 가운데 크게, 아이콘이 비치게 반투명
            self._outlined(p, txt, r, self._font(s * 0.42), QColor(255, 255, 255, 190), Qt.AlignCenter)
            if it["stack"] > 1:  # 시간도 있으면 중첩은 오른쪽 위에 작게
                self._outlined(p, str(it["stack"]), r.adjusted(0, s * 0.03, -s * 0.06, 0), self._font(max(9.0, s * 0.26)),
                               GOLD, Qt.AlignRight | Qt.AlignTop)
        elif it["stack"] > 1:  # 시간 없이 중첩만 (침식) — 중첩을 가운데 크게 (사용자 2026-12-24)
            self._outlined(p, str(it["stack"]), r, self._font(s * (0.42 if it["stack"] < 100 else 0.34)),
                           QColor(GOLD.red(), GOLD.green(), GOLD.blue(), 210), Qt.AlignCenter)
        if it["theirs"] and bad:  # 해로움 줄은 누가 걸었는지 점으로 (남의 것 줄은 줄이 따로라 필요 없다)
            p.setPen(Qt.NoPen)
            p.setBrush(CYAN)
            p.drawEllipse(QPointF(r.x() + s * 0.14, r.y() + s * 0.14), s * 0.08, s * 0.08)
        if label:
            f = self._font(min(13.0, max(10.0, s * 0.3)))
            name = QFontMetricsF(f).elidedText(it["name"], Qt.ElideRight, cell)
            lr = QRectF(r.center().x() - cell / 2, r.bottom() + 1, cell, 16)
            self._outlined(p, name, lr, f, RED.lighter(130) if bad else QColor(235, 238, 245), Qt.AlignHCenter | Qt.AlignTop)

    def _summary(self, p: QPainter, top: float, f: float, items: list[tuple]) -> None:
        """합계 줄 한 줄 — 계열마다 어두운 알약 안에 '공격력 +25%', 좋아지면 초록 나빠지면 빨강."""
        font = self._font(f)
        fm = QFontMetricsF(font)
        pad, gap, h = f * 0.55, f * 0.4, f * 1.5
        texts = [stat_text(*it) for it in items]   # 같은 계열은 한 알약 ('공격력 +10% +500')
        widths = [fm.horizontalAdvance(t) + pad * 2 for t in texts]
        x = (self.width() - sum(widths) - gap * (len(items) - 1)) / 2
        y = top + (summary_height(f) - h) / 2
        for (stat, parts), t, w in zip(items, texts, widths):
            r = QRectF(x, y, w, h)
            p.setPen(Qt.NoPen)
            p.setBrush(QColor(15, 17, 22, 170))
            p.drawRoundedRect(r, h / 2, h / 2)
            self._outlined(p, t, r, font, UP if bstats.good(stat, parts[0][0]) else DOWN, Qt.AlignCenter)
            x += w + gap

    @staticmethod
    def _outlined(p: QPainter, text: str, r: QRectF, f: QFont, color: QColor, align) -> None:
        fm = QFontMetricsF(f)
        w = fm.horizontalAdvance(text)
        x = r.x() + (r.width() - w) / 2 if align & Qt.AlignHCenter or align == Qt.AlignCenter else \
            (r.right() - w if align & Qt.AlignRight else r.x())
        if align & Qt.AlignBottom:
            y = r.bottom() - fm.descent()
        elif align & Qt.AlignTop:
            y = r.y() + fm.ascent()
        else:
            y = r.y() + (r.height() + fm.ascent() - fm.descent()) / 2
        path = QPainterPath()
        path.addText(QPointF(x, y), f, text)
        pen = QPen(QColor(0, 0, 0, min(220, color.alpha())), max(2.0, f.pixelSize() / 4.5))  # 글자가 반투명이면 테두리도
        pen.setJoinStyle(Qt.RoundJoin)
        p.strokePath(path, pen)
        p.fillPath(path, color)


class BuffOverlay(QObject):
    """화면 스레드에 산다. 표·아이콘은 뒤 스레드에서 준비한다."""
    _cfg = Signal(object)
    _veil = Signal(bool, object)

    def __init__(self, title: str, cfg: dict, paths, watch: bool = True):
        """watch: 패킷 감시를 써도 되나 (config [game] packet_watch) — 끈 PC 에선 감시를 켜지 않고 아무것도 안 그린다."""
        super().__init__()
        self.title = title
        self.watch = watch
        self.cfg = clean(cfg)
        self.paths = paths
        self.field_ids: set[int] = set(FIELD_TIME_IDS)   # 장판 유지 시간 버프 id (보면서 늘어난다)
        self.prefs = BuffPrefs(paths.data)   # 뺄 버프·본 버프 (리모콘 '버프' 탭이 고른다, 캐릭터 공용)
        self.win: BuffWindow | None = None
        self.table = None
        self.icons = None
        self._pix: dict[str, QPixmap | None] = {}
        self._loading = False
        self._cfg.connect(self._on_cfg)
        self._veil.connect(self._on_veil)
        self.timer = QTimer(self)
        self.timer.timeout.connect(self.refresh)
        self.timer.start(100)   # 남은 초·덮개가 부드럽게
        scr.add_grab_veil(self)  # 캡처에 잡히는 창이라 봇이 찍는 동안은 숨긴다

    def configure(self, cfg: dict) -> None:
        self._cfg.emit(cfg)

    @Slot(object)
    def _on_cfg(self, cfg):
        self.cfg = clean(cfg)
        self.refresh()

    def _load(self) -> None:
        """버프 표·아이콘 준비 (처음 한 번, 표가 없으면 시트에서 10초 남짓)."""
        try:
            from mabi.buffs import icons, table
            from mabi.gamefiles import game_dir
            gd = game_dir()
            if gd is None:
                log.warning("버프 오버레이: 게임 폴더를 못 찾음")
                return
            self.icons = icons.Icons(self.paths.data / "buff_icons", gd)
            self.table = table.load(self.paths.data, gd)
        except Exception as e:  # noqa: BLE001 — 오버레이가 리모콘을 멈추게 하지 않는다
            log.warning("버프 오버레이: 버프 표를 못 만듦 (%s)", e)

    def ready(self) -> bool:
        """버프 표가 준비됐나. 아니면 준비를 시작한다 (오버레이를 꺼 둔 채 '버프' 탭만 열 때)."""
        if self.table is None and not self._loading:
            self._loading = True
            threading.Thread(target=self._load, name="buff-table", daemon=True).start()
        return self.table is not None

    def pixmap(self, icon: str | None) -> QPixmap | None:
        if not icon or self.icons is None:
            return None
        if self._pix.get(icon) is not None:
            return self._pix[icon]
        f = self.icons.path(icon)
        pm = QPixmap(str(f)) if f else None
        if pm is not None and not pm.isNull():
            self._pix[icon] = pm
            return pm
        return None

    def _monitor(self):
        """봇과 같은 공유 감시. 아직 안 켜졌으면 켠다 (받기만 — 사람이 직접 플레이할 때도 버프를 보려고)."""
        from mabi import packet_monitor
        m = packet_monitor.current()
        if m is None and self.watch:
            m = packet_monitor.shared(self.paths.logs)
        return m

    def refresh(self) -> None:
        data = {}
        if self.cfg["on"]:
            self.ready()
            m = self._monitor()
            if self.table is not None and m is not None and m.status == "running":
                now = time.monotonic()
                data = summarize(rows(m.buffs.snapshot(now), self.table, m.buffs.me, now, self.cfg,
                                      m.buffs.caster_timers(now), self.field_ids))
                icons = {k: v for k, v in data.items() if k != "summary"}   # 합계 줄은 숨기기 대상이 아니다
                self.prefs.see(icons)
                hide = self.prefs.hidden()
                if hide:
                    data = {**{k: [i for i in v if i["name"] not in hide] for k, v in icons.items()},
                            "summary": data["summary"]}
        rect = _game_rect(self.title) if any(data.values()) else None
        if not rect:
            if self.win and self.win.isVisible():
                self.win.hide()
            return
        if self.win is None:
            self.win = BuffWindow(self)
        w = self.win
        w.data = data
        _, lx, ly, r = to_logical(rect)
        lw, lh = rect[2] / r, rect[3] / r
        w.size_px, w.per = ICON[self.cfg["size"]], self.cfg["per"]
        h = layout(data, w.size_px, w.per)[1] + w.size_px * 0.2
        cx, cy = lx + lw * self.cfg["x"] / 100, ly + lh * self.cfg["y"] / 100
        w.setGeometry(round(cx - lw / 2), round(cy - h), round(lw), round(h))  # y 는 아래 끝
        if not w.isVisible():
            w.show()
        w.update()

    # ---- 찍는 동안 가리기 (screen.Screen.grab 이 작업 스레드에서 부른다 — queue_overlay.OverlayService 와 같다)
    def before(self) -> bool:
        w = self.win
        if w is None or not w.isVisible():
            return False
        if threading.current_thread() is threading.main_thread():
            self._on_veil(True, None)
            return True
        done = threading.Event()
        self._veil.emit(True, done)
        done.wait(0.3)
        return True

    def after(self) -> None:
        self._veil.emit(False, None)

    @Slot(bool, object)
    def _on_veil(self, on: bool, done) -> None:
        w = self.win
        if w is not None and w.isVisible():
            ctypes.windll.user32.ShowWindow(int(w.winId()), 0 if on else 8)  # SW_HIDE / SW_SHOWNA
        if done is not None:
            done.set()

    def close(self) -> None:
        self.timer.stop()
        self.prefs.flush()
        scr.remove_grab_veil(self)
        if self.win:
            self.win.hide()
