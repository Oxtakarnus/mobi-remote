"""버프 오버레이 — 내 캐릭터에 걸린 버프를 게임 화면 위에 크게 띄운다 (2026-12-24 사용자 구상, WoW 애드온처럼).

게임 기본 표시는 20×26 픽셀 공용 그림이라 무슨 버프인지 알 수 없다. 패킷으로 따라간 버프(mabi.buffs.tracker)를
게임 시트 버프 표(mabi.buffs.table)로 이름·종류·아이콘을 붙여 세 줄로 그린다:
  핵심   스킬에서 나온 버프 (나·파티원 스킬 — 화신·평안·지휘관 …) — 스킬 아이콘 + 남은 초 + 지난 시간 덮개 + 중첩.
         남이 건 것은 왼쪽 위에 점.
  그 밖  룬·오브젝트 등 이로운 것 — 작은 아이콘 + 짧은 이름 (게임 그림만으로는 구분이 안 된다)
  해로움 Debuff — 빨간 테두리
게임 내부 버프(이름에 '비표시' 등)는 그리지 않는다. 영구 버프는 핵심만 그린다 (설정 forever 로 다 그리기).

개발 중이라 캡처에 잡힌다 (사용자 2026-12-24: 밖에서도 보이게). 대신 봇이 화면을 찍는 동안만 숨는다 (screen.add_grab_veil —
작업 큐 오버레이가 캡처 제외가 안 걸린 PC 에서 쓰는 것과 같다). 클릭은 통과하고 포커스를 가져가지 않는다.
설정(settings.json 'buffOverlay'): on · x·y(핵심 줄 가운데, 게임 화면 %) · size(s/m/l) · others · debuffs · forever.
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

from .queue_overlay import _game_rect, to_logical

log = logging.getLogger("mabi")

DEFAULTS = {"on": True, "x": 50, "y": 68, "size": "m", "others": True, "debuffs": True, "forever": False}
CHOICES = {"size": ("s", "m", "l")}
RANGES = {"x": (0, 100), "y": (0, 100)}
FLAGS = ("on", "others", "debuffs", "forever")
ICON = {"s": 36, "m": 46, "l": 58}   # 핵심 아이콘 한 변 (논리 픽셀). 작은 줄은 0.62배
SMALL = 0.62
GAP = 0.14
ENDING = 3.0                          # 이 초 아래면 테두리를 깜빡인다
RED, GOLD, CYAN = QColor(230, 70, 70), QColor(255, 196, 70), QColor(90, 210, 255)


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


def rows(buffs, table, me, now: float, cfg: dict) -> dict[str, list[dict]]:
    """그릴 것 {core, others, debuffs}: 항목 {buff, name, icon, left, dur, stack, theirs}. 이름이 같으면 하나로 —
    남은 시간이 가장 긴 것, 중첩은 큰 쪽 (같은 버프가 여러 개체·여러 id 로 붙는다: 신념의 등불 영구 8개, 기세·벽력타 id 둘).
    영구인 그 밖 버프는 중첩이 쌓이는 것만 (침식 110중첩) — 설정 forever 면 다."""
    best: dict[str, dict] = {}
    for b in buffs:
        e = table.get(b.buff) if table else {}
        if not e.get("name") or e.get("hidden"):
            continue
        left = b.left(now)
        it = {"buff": b.buff, "name": e["name"], "left": left, "dur": b.dur, "stack": b.stack,
              "theirs": b.caster is not None and b.caster != me, "kind": e.get("kind"),
              "icon": e.get("skill_icon") or e.get("icon"), "skill": bool(e.get("skill_icon")), "order": b.order}
        old = best.get(it["name"])
        if old is None:
            best[it["name"]] = it
            continue
        old["stack"] = max(old["stack"], it["stack"])
        if (left if left is not None else math.inf) > (old["left"] if old["left"] is not None else math.inf):
            it["stack"], it["order"] = old["stack"], min(old["order"], it["order"])
            best[it["name"]] = it
    out = {"core": [], "others": [], "debuffs": []}
    for it in sorted(best.values(), key=lambda x: x["order"]):
        if it["kind"] == "Debuff":
            if cfg.get("debuffs", True):
                out["debuffs"].append(it)
        elif it["skill"]:
            out["core"].append(it)
        elif cfg.get("others", True) and (it["left"] is not None or it["stack"] > 1 or cfg.get("forever")):
            out["others"].append(it)
    return out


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
        big = self.size_px
        small = big * SMALL
        y = 0.0
        blink = int(time.monotonic() * 4) % 2 == 0
        for key, s, label in (("core", big, False), ("others", small, True), ("debuffs", small, True)):
            items = self.data.get(key) or []
            if not items:
                continue
            cell = s * (1.9 if label else 1.0)   # 작은 줄은 이름이 들어갈 자리
            gap = s * GAP
            total = len(items) * cell + (len(items) - 1) * gap
            x = (self.width() - total) / 2
            for it in items:
                self._cell(p, QRectF(x + (cell - s) / 2, y, s, s), it, key == "debuffs", blink, label, cell)
                x += cell + gap
            y += s + (s * 0.55 if label else s * 0.12) + gap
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
            p.drawPixmap(r, pm, QRectF(pm.rect()))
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
        color = RED if bad else (GOLD if ending and blink else QColor(255, 255, 255, 70))
        p.setPen(QPen(color, max(1.5, s * (0.07 if bad or ending else 0.03))))
        p.setBrush(Qt.NoBrush)  # 앞 칸의 점 붓이 테두리 안을 칠하지 않게
        p.drawRoundedRect(r, rad, rad)
        txt = seconds(left)
        if txt:
            self._outlined(p, txt, r.adjusted(0, s * 0.5, 0, 0), self._font(s * 0.3), QColor(255, 255, 255),
                           Qt.AlignHCenter | Qt.AlignVCenter)
        if it["stack"] > 1:
            self._outlined(p, str(it["stack"]), r.adjusted(0, 0, -s * 0.05, -s * 0.02), self._font(s * 0.3),
                           GOLD, Qt.AlignRight | Qt.AlignBottom)
        if it["theirs"]:
            p.setPen(Qt.NoPen)
            p.setBrush(CYAN)
            p.drawEllipse(QPointF(r.x() + s * 0.14, r.y() + s * 0.14), s * 0.08, s * 0.08)
        if label:
            f = self._font(max(10.0, s * 0.36))
            name = QFontMetricsF(f).elidedText(it["name"], Qt.ElideRight, cell)
            lr = QRectF(r.center().x() - cell / 2, r.bottom() + 1, cell, s * 0.55)
            self._outlined(p, name, lr, f, RED.lighter(130) if bad else QColor(235, 238, 245), Qt.AlignHCenter | Qt.AlignTop)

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
        pen = QPen(QColor(0, 0, 0, 220), max(2.0, f.pixelSize() / 4.5))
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
            if self.table is None and not self._loading:
                self._loading = True
                threading.Thread(target=self._load, name="buff-table", daemon=True).start()
            m = self._monitor()
            if self.table is not None and m is not None and m.status == "running":
                data = rows(m.buffs.snapshot(), self.table, m.buffs.me, time.monotonic(), self.cfg)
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
        w.size_px = ICON[self.cfg["size"]]
        h = w.size_px * (1 + 2 * SMALL * 1.7) + w.size_px
        cx, cy = lx + lw * self.cfg["x"] / 100, ly + lh * self.cfg["y"] / 100
        w.setGeometry(round(cx - lw / 2), round(cy - w.size_px / 2), round(lw), round(h))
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
        scr.remove_grab_veil(self)
        if self.win:
            self.win.hide()
