"""What you see: the floating orb, the cards above it, the ask box and the tray menu (PyQt6)."""

from __future__ import annotations

import math
import time
from typing import Callable

from PyQt6.QtCore import QPoint, QPointF, QRectF, Qt, QTimer, pyqtSignal
from PyQt6.QtGui import (QAction, QActionGroup, QColor, QConicalGradient, QFont, QFontDatabase, QGuiApplication, QIcon,
                         QPainter, QPainterPath, QPen, QRadialGradient)
from PyQt6.QtWidgets import (QFrame, QHBoxLayout, QLabel, QLineEdit, QMenu, QPushButton, QSizePolicy, QSystemTrayIcon,
                             QVBoxLayout, QWidget)

from .config import ROOT


def hex_color(code: int, alpha: float = 1.0) -> QColor:
    return QColor((code >> 16) & 255, (code >> 8) & 255, code & 255, round(alpha * 255))


BG, RAISED, TEXT, BODY, MUTED, DIM = 0x05070B, 0x0F141C, 0xF4F1EA, 0xD5DBE3, 0x94A3B8, 0x5B6779
TEAL, TEAL_SOFT, TEAL_DEEP, AMBER, AMBER_SOFT, ROSE, IRIS = 0x2DD4BF, 0x5EEAD4, 0x0F766E, 0xF59E0B, 0xFBBF24, 0xFB7185, 0xC7D2FE
KIND = {  # tag text and accent per card kind
    "needs": ("NEEDS YOU", AMBER),
    "approve": ("APPROVE?", AMBER),
    "done": ("DONE · REVIEW IT", TEAL),
    "stuck": ("STUCK", ROSE),
    "answer": ("VESPER", IRIS),
    "error": ("VESPER", ROSE),
}
FONT = "Jost"
MONO = "JetBrains Mono"


def load_fonts() -> None:
    global FONT, MONO
    folder = ROOT / "mac" / "Vesper" / "Resources" / "Fonts"
    for f in sorted(folder.glob("*.ttf")):
        QFontDatabase.addApplicationFont(str(f))
    families = set(QFontDatabase.families())
    FONT = "Jost" if "Jost" in families else "Sans Serif"
    MONO = "JetBrains Mono" if "JetBrains Mono" in families else "Monospace"


def font(size: float, weight: QFont.Weight = QFont.Weight.Normal, mono: bool = False) -> QFont:
    f = QFont()
    # Jost and JetBrains Mono have no Hindi letters: Noto Sans Devanagari draws Hindi, instead of whatever Qt finds.
    f.setFamilies([MONO if mono else FONT, "Noto Sans Devanagari"])
    f.setPointSizeF(size)
    f.setWeight(weight)
    return f


FLOATING = Qt.WindowType.FramelessWindowHint | Qt.WindowType.WindowStaysOnTopHint | Qt.WindowType.Tool


def button_css(accent: int, filled: bool = False) -> str:
    c = hex_color(accent)
    if filled:
        return (f"QPushButton{{background:{c.name()};color:#05070b;border:none;border-radius:9px;padding:6px 12px;font-family:'{FONT}';font-size:10.5pt;font-weight:600}}"
                f"QPushButton:hover{{background:{c.lighter(115).name()}}}")
    return (f"QPushButton{{background:rgba(148,163,184,0.08);color:#f4f1ea;border:1px solid rgba(148,163,184,0.25);border-radius:9px;padding:6px 11px;font-family:'{FONT}';font-size:10.5pt}}"
            f"QPushButton:hover{{border-color:{c.name()};color:{c.name()}}}")


# ---------------------------------------------------------------------------------- orb
class Orb(QWidget):
    clicked = pyqtSignal()
    menu_requested = pyqtSignal(QPoint)
    moved = pyqtSignal()

    SIZE = 88

    def __init__(self):
        super().__init__(None, FLOATING)
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)
        self.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating)
        self.setFixedSize(self.SIZE, self.SIZE)
        self.setToolTip("Vesper: click to talk, right-click for more, drag to move")
        self.state = "idle"
        self.level = 0.0
        self.shown_level = 0.0
        self.badge = 0
        self.offline = False
        self.t0 = time.monotonic()
        self.timer = QTimer(self, interval=33, timeout=self.update)
        self._press: QPointF | None = None
        self._dragging = False

    def set_state(self, state: str) -> None:
        self.state = state
        if state == "idle":
            self.timer.stop()
            self.level = self.shown_level = 0.0
        elif not self.timer.isActive():
            self.timer.start()
        self.update()

    def set_level(self, level: float) -> None:
        self.level = level

    def set_badge(self, n: int) -> None:
        self.badge = n
        self.update()

    def set_offline(self, offline: bool) -> None:
        self.offline = offline
        self.setToolTip("Vesper: Agent Player isn't running (./run.sh)" if offline else "Vesper: click to talk, right-click for more, drag to move")
        self.update()

    def paintEvent(self, _):
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        t = time.monotonic() - self.t0
        c = QPointF(self.SIZE / 2, self.SIZE / 2)
        self.shown_level += (self.level - self.shown_level) * 0.35
        r = 26.0
        accent = {"listening": TEAL, "thinking": IRIS, "working": TEAL_SOFT, "waiting": AMBER, "speaking": AMBER,
                  "error": ROSE}.get(self.state, TEAL_DEEP)
        if self.state == "listening":
            r += 7 * self.shown_level
        elif self.state == "waiting":  # an approval waits for you: a slow amber breath
            r += 3 * (0.5 + 0.5 * math.sin(t * 2.5))
        elif self.state == "speaking":
            r += 2.5 * (0.5 + 0.5 * math.sin(t * 6))
        # glow
        glow = QRadialGradient(c, r + 16)
        a = 0.12 if self.state == "idle" else 0.42
        glow.setColorAt(0.55, hex_color(accent, a))
        glow.setColorAt(1.0, hex_color(accent, 0))
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(glow)
        p.drawEllipse(c, r + 16, r + 16)
        # body
        body = QRadialGradient(QPointF(c.x() - r * 0.35, c.y() - r * 0.4), r * 1.5)
        body.setColorAt(0.0, hex_color(TEXT, 0.95 if not self.offline else 0.4))
        body.setColorAt(0.28, hex_color(TEAL_SOFT if not self.offline else DIM))
        body.setColorAt(0.75, hex_color(TEAL_DEEP if not self.offline else 0x1F2937))
        body.setColorAt(1.0, hex_color(BG))
        p.setBrush(body)
        p.drawEllipse(c, r, r)
        # rim: turns while thinking
        spin = {"thinking": 220, "working": 120}.get(self.state)  # working: a steadier turn while it acts on screen
        rim = QConicalGradient(c, (t * spin) % 360 if spin else 90)
        for i, col in enumerate((TEAL, TEXT, TEAL_SOFT, AMBER, TEXT, TEAL)):
            rim.setColorAt(i / 5, hex_color(col, 0.9 if self.state != "idle" else 0.45))
        p.setBrush(Qt.BrushStyle.NoBrush)
        p.setPen(QPen(rim, 2.2))
        p.drawEllipse(c, r, r)
        # badge: how many agents wait for you
        if self.badge:
            b = QRectF(self.SIZE - 30, 6, 22, 22)
            p.setPen(QPen(hex_color(BG), 2))
            p.setBrush(hex_color(AMBER))
            p.drawEllipse(b)
            p.setPen(hex_color(BG))
            p.setFont(font(9, QFont.Weight.Bold))
            p.drawText(b, Qt.AlignmentFlag.AlignCenter, str(min(self.badge, 9)) + ("+" if self.badge > 9 else ""))

    def mousePressEvent(self, e):
        if e.button() == Qt.MouseButton.LeftButton:
            self._press = e.position()
            self._dragging = False
        elif e.button() == Qt.MouseButton.RightButton:
            self.menu_requested.emit(e.globalPosition().toPoint())

    def mouseMoveEvent(self, e):
        if self._press is not None and not self._dragging and (e.position() - self._press).manhattanLength() > 5:
            self._dragging = True
            handle = self.windowHandle()
            if handle is None or not handle.startSystemMove():  # the window manager drags it (works on Wayland too)
                self._dragging = "manual"
        if self._dragging == "manual":
            self.move((e.globalPosition() - self._press).toPoint())

    def mouseReleaseEvent(self, e):
        if e.button() == Qt.MouseButton.LeftButton:
            if not self._dragging:
                self.clicked.emit()
            self._press = None
            self._dragging = False

    def moveEvent(self, e):
        self.moved.emit()


# ---------------------------------------------------------------------------------- cards
class Card(QFrame):
    closed = pyqtSignal(object)

    WIDTH = 384

    def __init__(self, kind: str, project: str = "", key: str | None = None):
        super().__init__()
        self.kind = kind
        self.key = key
        self.accent = KIND.get(kind, KIND["answer"])[1]
        self.setFixedWidth(self.WIDTH)
        self.setSizePolicy(QSizePolicy.Policy.Fixed, QSizePolicy.Policy.Minimum)
        self.box = QVBoxLayout(self)
        self.box.setContentsMargins(18, 12, 14, 14)
        self.box.setSpacing(6)
        head = QHBoxLayout()
        head.setSpacing(8)
        self.tag = QLabel(KIND.get(kind, KIND["answer"])[0])
        self.tag.setFont(font(8.5, QFont.Weight.DemiBold, mono=True))
        self.tag.setStyleSheet(f"color:{hex_color(self.accent).name()};letter-spacing:1px")
        self.where = QLabel(project)
        self.where.setFont(font(9.5))
        self.where.setStyleSheet(f"color:{hex_color(MUTED).name()}")
        close = QPushButton("✕")
        close.setFixedSize(22, 22)
        close.setCursor(Qt.CursorShape.PointingHandCursor)
        close.setStyleSheet("QPushButton{background:transparent;color:#5b6779;border:none;font-size:11pt}QPushButton:hover{color:#f4f1ea}")
        close.clicked.connect(lambda: self.closed.emit(self))
        head.addWidget(self.tag)
        head.addWidget(self.where, 1)
        head.addWidget(close)
        self.box.addLayout(head)
        self.lines: list[QLabel] = []
        self.actions = QVBoxLayout()  # rows of buttons, wrapped to the card's width
        self.actions.setSpacing(6)
        self.actions_box = QWidget()
        self.actions_box.setLayout(self.actions)
        self.actions.setContentsMargins(0, 4, 0, 0)
        self.box.addWidget(self.actions_box)
        self.actions_box.hide()
        self.expires: QTimer | None = None

    def add_line(self, text: str, role: str = "line") -> QLabel:
        label = QLabel(text)
        label.setWordWrap(True)
        label.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        size, color, weight = {"task": (9.5, MUTED, QFont.Weight.Normal), "you": (10, MUTED, QFont.Weight.Normal),
                               "line": (12, TEXT, QFont.Weight.Medium), "note": (10, BODY, QFont.Weight.Normal)}[role]
        label.setFont(font(size, weight))
        label.setStyleSheet(f"color:{hex_color(color).name()}")
        self.box.insertWidget(self.box.count() - 1, label)
        self.lines.append(label)
        return label

    def set_buttons(self, buttons: list[tuple[str, Callable[[], None], bool]]) -> None:
        while self.actions.count():
            row = self.actions.takeAt(0)
            if row.layout():
                while row.layout().count():
                    w = row.layout().takeAt(0).widget()
                    if w:
                        w.deleteLater()
                row.layout().deleteLater()
        room = self.WIDTH - 32
        row, used = None, room + 1
        for text, fn, filled in buttons:
            b = QPushButton(text)
            b.setCursor(Qt.CursorShape.PointingHandCursor)
            b.setStyleSheet(button_css(self.accent, filled))
            b.setSizePolicy(QSizePolicy.Policy.Fixed, QSizePolicy.Policy.Fixed)
            b.clicked.connect(fn)
            w = b.sizeHint().width()
            if used + 6 + w > room:  # start a new row
                if row:
                    row.addStretch(1)
                row = QHBoxLayout()
                row.setSpacing(6)
                self.actions.addLayout(row)
                used = -6
            row.addWidget(b)
            used += 6 + w
        if row:
            row.addStretch(1)
        self.actions_box.setVisible(bool(buttons))

    def expire_in(self, seconds: float) -> None:
        if self.expires:
            self.expires.stop()
        self.expires = QTimer(self, singleShot=True)
        self.expires.timeout.connect(self._expire)
        self.expires.start(int(seconds * 1000))

    def _expire(self):
        if self.underMouse():  # don't pull it away while you're reading or reaching for a button
            return self.expire_in(4)
        self.closed.emit(self)

    def paintEvent(self, _):
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        rect = QRectF(self.rect()).adjusted(0.5, 0.5, -0.5, -0.5)
        path = QPainterPath()
        path.addRoundedRect(rect, 16, 16)
        p.fillPath(path, hex_color(RAISED, 0.96))
        p.setPen(QPen(hex_color(MUTED, 0.22), 1))
        p.drawPath(path)
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(hex_color(self.accent))
        p.drawRoundedRect(QRectF(7, 16, 3, rect.height() - 32), 1.5, 1.5)


class CardStack(QWidget):
    """The cards, stacked above the orb. Up to three show; the rest wait behind “+N more”."""

    VISIBLE = 3

    def __init__(self, orb: Orb):
        super().__init__(None, FLOATING)
        self.orb = orb
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)
        self.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating)
        self.col = QVBoxLayout(self)
        self.col.setContentsMargins(0, 0, 0, 0)
        self.col.setSpacing(8)
        self.more = QPushButton()
        self.more.setCursor(Qt.CursorShape.PointingHandCursor)
        self.more.setStyleSheet(button_css(MUTED))
        self.more.clicked.connect(self._toggle_all)
        self.col.addWidget(self.more, 0, Qt.AlignmentFlag.AlignRight)
        self.cards: list[Card] = []
        self.show_all = False
        self.ask_box: QWidget | None = None  # when it's open, the cards sit above it
        orb.moved.connect(self.place)

    def add(self, card: Card) -> Card:
        if card.key:
            for old in [c for c in self.cards if c.key == card.key]:
                self.remove(old)
        card.closed.connect(self.remove)
        self.cards.insert(0, card)
        self.col.insertWidget(0, card)
        self.refresh()
        return card

    def find(self, key: str) -> Card | None:
        return next((c for c in self.cards if c.key == key), None)

    def remove(self, card: Card) -> None:
        if card in self.cards:
            self.cards.remove(card)
            card.hide()
            card.deleteLater()
        self.refresh()

    def _toggle_all(self):
        self.show_all = not self.show_all
        self.refresh()

    def refresh(self) -> None:
        limit = len(self.cards) if self.show_all else self.VISIBLE
        for i, c in enumerate(self.cards):
            c.setVisible(i < limit)
        hidden = len(self.cards) - limit
        self.more.setText(f"+{hidden} more" if hidden > 0 else "Show fewer")
        self.more.setVisible(hidden > 0 or (self.show_all and len(self.cards) > self.VISIBLE))
        if not self.cards:
            self.show_all = False
            self.hide()
            return
        self.adjustSize()
        self.place()
        self.show()
        self.raise_()
        QTimer.singleShot(0, self.place)  # again once the new card's layout has settled

    def resizeEvent(self, e):
        self.place()

    def place(self) -> None:
        if not self.cards:
            return
        o = self.orb.frameGeometry()
        if self.ask_box is not None and self.ask_box.isVisible():
            o = o.united(self.ask_box.frameGeometry())
        screen = (self.orb.screen() or QGuiApplication.primaryScreen()).availableGeometry()
        x = min(max(screen.left() + 8, self.orb.frameGeometry().right() - self.width() + 1), screen.right() - self.width() - 8)
        y = o.top() - self.height() - 6
        if y < screen.top() + 8:  # no room above: below the orb
            y = min(o.bottom() + 6, screen.bottom() - self.height() - 8)
        self.move(x, y)


# ---------------------------------------------------------------------------------- ask box
class AskBox(QWidget):
    asked = pyqtSignal(str)
    toggled = pyqtSignal()

    def showEvent(self, e):
        self.toggled.emit()

    def hideEvent(self, e):
        self.toggled.emit()

    def __init__(self, orb: Orb):
        super().__init__(None, FLOATING)
        self.orb = orb
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)
        row = QHBoxLayout(self)
        row.setContentsMargins(0, 0, 0, 0)
        self.field = QLineEdit()
        self.field.setPlaceholderText("Ask Vesper… (Enter to send, Esc to close)")
        self.field.setFixedWidth(Card.WIDTH)
        self.field.setFont(font(11.5))
        self.field.setStyleSheet("QLineEdit{background:#0f141c;color:#f4f1ea;border:1px solid rgba(45,212,191,0.55);border-radius:14px;padding:10px 14px}")
        self.field.returnPressed.connect(self._send)
        row.addWidget(self.field)

    def open(self):
        self.adjustSize()
        o = self.orb.frameGeometry()
        screen = (self.orb.screen() or QGuiApplication.primaryScreen()).availableGeometry()
        self.move(min(max(screen.left() + 8, o.right() - self.width() + 1), screen.right() - self.width() - 8),
                  max(screen.top() + 8, o.top() - self.height() - 6))
        self.show()
        self.raise_()
        self.activateWindow()
        self.field.setFocus()

    def _send(self):
        text = self.field.text().strip()
        self.field.clear()
        self.hide()
        if text:
            self.asked.emit(text)

    def keyPressEvent(self, e):
        if e.key() == Qt.Key.Key_Escape:
            self.field.clear()
            self.hide()
        else:
            super().keyPressEvent(e)


# ---------------------------------------------------------------------------------- menu
def build_menu(parent, vesper) -> QMenu:
    """The orb's right-click menu, also the tray menu."""
    m = QMenu(parent)
    m.setStyleSheet("QMenu{background:#0f141c;color:#f4f1ea;border:1px solid rgba(148,163,184,0.25);padding:6px}"
                    "QMenu::item{padding:6px 18px;border-radius:6px}QMenu::item:selected{background:rgba(45,212,191,0.18)}"
                    "QMenu::item:disabled{color:#5b6779}QMenu::separator{height:1px;background:rgba(148,163,184,0.16);margin:5px 8px}")

    def add(text, fn, enabled=True, checked=None):
        a = QAction(text, m)
        a.setEnabled(enabled)
        if checked is not None:
            a.setCheckable(True)
            a.setChecked(checked)
            a.toggled.connect(fn)
        else:
            a.triggered.connect(fn)
        m.addAction(a)
        return a

    hear = vesper.hearing.engine()
    add("Talk" + (f"  ({ {'deepgram': 'Deepgram', 'elevenlabs': 'ElevenLabs'}.get(hear, 'Whisper, offline')})" if hear else "  (needs a speech engine)"),
        vesper.talk, enabled=bool(hear))
    add("Type a question…", vesper.ask_box.open)
    add("What's waiting for me?", vesper.show_waiting)
    watching = m.addMenu("Watching")
    watched = {p["cwd"] for p in vesper.watcher.watched}
    projects = list(vesper.watcher.watched) + [p for p in vesper.recent_projects if p["cwd"] not in watched]
    for p in projects[:15]:
        a = QAction(p.get("name") or p["cwd"], watching, checkable=True)
        a.setChecked(p["cwd"] in watched)
        a.setToolTip(p["cwd"])
        a.toggled.connect(lambda on, p=p: vesper.toggle_watch(p, on))
        watching.addAction(a)
    if not projects:
        watching.addAction(QAction("No recent projects", watching, enabled=False))
    m.addSeparator()
    add("Speak answers", lambda on: vesper.settings.set("speak", on), checked=vesper.settings["speak"])
    add("Keep listening after replies", lambda on: vesper.settings.set("conversation", on), checked=vesper.settings["conversation"])
    add("Announce agents", lambda on: vesper.settings.set("announce", on), checked=vesper.settings["announce"])
    if vesper.keys.get("ELEVENLABS_API_KEY"):
        from .config import VOICES
        voices = m.addMenu("Voice")
        group = QActionGroup(voices)
        for name in VOICES:
            a = QAction(name, voices, checkable=True)
            a.setChecked(name == vesper.settings["voice"])
            a.triggered.connect(lambda _=False, n=name: vesper.settings.set("voice", n))
            group.addAction(a)
            voices.addAction(a)
    m.addSeparator()
    add("Open Agent Player", lambda: vesper.brain.open_page(""))
    add("Take me back", vesper.take_me_back)
    m.addSeparator()
    add("Quit Vesper", vesper.quit)
    return m


def tray_icon(vesper) -> QSystemTrayIcon | None:
    if not QSystemTrayIcon.isSystemTrayAvailable():
        return None  # GNOME shows tray icons only with the AppIndicator extension; the orb's menu has everything
    tray = QSystemTrayIcon(QIcon(str(ROOT / "web" / "brand" / "icon-192.png")))
    tray.setToolTip("Vesper")
    menu = QMenu()

    def refresh():  # rebuilt on every open, like the orb's menu, so Watching and the checkboxes are current
        fresh = build_menu(None, vesper)
        menu.clear()
        menu.setStyleSheet(fresh.styleSheet())
        for action in fresh.actions():
            menu.addAction(action)
        menu.fresh = fresh  # keeps the actions alive

    menu.aboutToShow.connect(refresh)
    refresh()
    tray.setContextMenu(menu)
    tray.menu = menu
    tray.activated.connect(lambda reason: vesper.talk() if reason == QSystemTrayIcon.ActivationReason.Trigger else None)
    tray.show()
    return tray
