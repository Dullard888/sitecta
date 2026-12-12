from __future__ import annotations

from PySide6.QtCore import QEasingCurve, Property, QPropertyAnimation, QRectF, QSize, Qt, QTimer, Signal
from PySide6.QtGui import QColor, QFont, QIcon, QPainter, QPen, QPalette, QPixmap
from PySide6.QtWidgets import (
    QFrame, QGraphicsDropShadowEffect, QHBoxLayout, QLabel, QPushButton, QVBoxLayout,
    QWidget, QApplication, QStyle, QSizePolicy,
)

from .theme import COLORS


PLAN_LABELS = {
    "test": "Тестовый",
    "trial": "Пробный",
    "pro": "Профессиональный",
    "business": "Бизнес",
    "enterprise": "Корпоративный",
    "internal": "Внутренний",
}


def plan_label(value: object) -> str:
    raw = str(value or "").strip()
    return PLAN_LABELS.get(raw.lower(), raw or "Не указан")


def fit_window_to_screen(window, width=None, height=None, *, center=False):
    """Keep native windows inside the current monitor's logical work area."""
    app = QApplication.instance()
    if app is None or app.platformName() == 'offscreen':
        if width is not None and height is not None: window.resize(width, height)
        return
    screen = window.screen() or app.primaryScreen()
    area = screen.availableGeometry()
    window.resize(min(width or window.width(), area.width()-32),
                  min(height or window.height(), area.height()-48))
    if center:
        frame = window.frameGeometry(); frame.moveCenter(area.center()); window.move(frame.topLeft())


def _rgb_tuple(hex_color: str) -> tuple[int, int, int]:
    value = str(hex_color or "").strip().lstrip("#")
    if len(value) != 6:
        raise ValueError(f"Expected #RRGGBB color, got {hex_color!r}")
    try:
        return tuple(int(value[i:i+2], 16) for i in (0, 2, 4))
    except ValueError as exc:
        raise ValueError(f"Expected #RRGGBB color, got {hex_color!r}") from exc


def blend_hex(foreground: str, background: str, alpha: int) -> str:
    """Blend two RGB colors in Python and return an opaque #RRGGBB value.

    Some Windows/PySide6 combinations still emit parser warnings for otherwise
    valid rgba() values inside per-widget QSS.  Runtime widget styles therefore
    use only conservative opaque #RRGGBB colors.
    """
    fr, fg, fb = _rgb_tuple(foreground)
    br, bg, bb = _rgb_tuple(background)
    a = max(0, min(255, int(alpha))) / 255.0
    r = round(fr * a + br * (1.0 - a))
    g = round(fg * a + bg * (1.0 - a))
    b = round(fb * a + bb * (1.0 - a))
    return f"#{r:02X}{g:02X}{b:02X}"


class Card(QFrame):
    def __init__(self, parent=None, *, padding: int = 18):
        super().__init__(parent)
        self.setObjectName("card")
        self.layout_ = QVBoxLayout(self)
        self.layout_.setContentsMargins(padding, padding, padding, padding)
        self.layout_.setSpacing(12)


class StatCard(Card):
    def __init__(self, title: str, value: str = "0", subtitle: str = "", parent=None):
        super().__init__(parent, padding=17)
        self.title = QLabel(title)
        self.title.setProperty("muted", True)
        self.value = QLabel(value)
        self.value.setStyleSheet("font-size: 30px; font-weight: 700;")
        self.subtitle = QLabel(subtitle)
        self.subtitle.setProperty("dim", True)
        self.layout_.addWidget(self.title)
        self.layout_.addWidget(self.value)
        self.layout_.addWidget(self.subtitle)
        self.setMinimumHeight(116)

    def set_values(self, value: str, subtitle: str = ""):
        self.value.setText(value)
        self.subtitle.setText(subtitle)


class ScoreBadge(QLabel):
    def __init__(self, score: int = 0, parent=None):
        super().__init__(parent)
        self.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.setFixedSize(44, 28)
        self.set_score(score)

    def set_score(self, score: int):
        score = max(0, min(100, int(score or 0)))
        if score >= 80:
            bg, fg = "#173B2B", "#63D59A"
        elif score >= 65:
            bg, fg = "#2B3820", "#B7D76D"
        elif score >= 50:
            bg, fg = "#3B3218", "#E9C461"
        else:
            bg, fg = "#2A2425", "#B9A7A8"
        self.setText(str(score))
        self.setStyleSheet(
            f"background-color:{bg}; color:{fg}; border:1px solid {blend_hex(fg, bg, 110)}; "
            "border-radius:8px; font-weight:700;"
        )


class StatusChip(QPushButton):
    changed = Signal(str)

    def __init__(self, status: str = "NEW", parent=None):
        super().__init__(parent)
        from app.ui_service import normalize_status
        self.status = normalize_status(status)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setMinimumHeight(30)
        self.setMaximumHeight(30)
        self.clicked.connect(self._show_menu)
        self.refresh()

    def refresh(self):
        from app.ui_service import STATUS_LABELS, STATUS_COLORS, normalize_status
        self.status = normalize_status(self.status)
        color = STATUS_COLORS.get(self.status, "#707782")
        label = STATUS_LABELS.get(self.status, STATUS_LABELS["NEW"])
        self.setText(f"●  {label}"); self.setToolTip('Изменить статус: '+label)
        base = COLORS.get("bg2", "#0E1013")
        normal_bg = blend_hex(color, base, 34)
        hover_bg = blend_hex(color, base, 58)
        # Deliberately conservative QSS: opaque RGB only, no alpha syntax and no
        # shorthand padding.  This is accepted by old and new Qt 6 builds.
        self.setStyleSheet(
            "QPushButton {"
            f"background-color: {normal_bg};"
            f"border: 1px solid {color};"
            f"color: {color};"
            "border-radius: 6px;"
            "padding-left: 11px;"
            "padding-right: 11px;"
            "font-weight: 700;"
            "}"
            "QPushButton:hover {"
            f"background-color: {hover_bg};"
            f"border: 1px solid {color};"
            "}"
            "QPushButton:disabled {"
            f"background-color: {normal_bg};"
            f"border: 1px solid {color};"
            f"color: {color};"
            "}"
        )

    def set_status(self, status: str):
        from app.ui_service import normalize_status
        self.status = normalize_status(status)
        self.refresh()

    def _show_menu(self):
        from PySide6.QtWidgets import QMenu
        from app.ui_service import STATUS_LABELS
        menu = QMenu(self)
        for value, label in STATUS_LABELS.items():
            action = menu.addAction(label)
            action.setData(value)
        chosen = menu.exec(self.mapToGlobal(self.rect().bottomLeft()))
        if chosen:
            value = str(chosen.data())
            self.set_status(value)
            self.changed.emit(value)


def _paint_icon(kind: str, size: int = 20, color: str | None = None) -> QIcon:
    """Small font-independent toolbar icons.

    Windows machines used by testers can have different emoji/symbol fonts.  The
    title bar therefore paints the bell and gear directly instead of relying on
    Unicode glyphs such as 🔔 / ⚙.
    """
    px = QPixmap(QSize(size, size))
    px.fill(Qt.GlobalColor.transparent)
    painter = QPainter(px)
    painter.setRenderHint(QPainter.RenderHint.Antialiasing)
    pen = QPen(QColor(color or COLORS.get("text", "#EAF1FF")), max(1.4, size / 12.0))
    pen.setCapStyle(Qt.PenCapStyle.RoundCap)
    pen.setJoinStyle(Qt.PenJoinStyle.RoundJoin)
    painter.setPen(pen)
    painter.setBrush(Qt.BrushStyle.NoBrush)
    if kind == "bell":
        # Dome + clapper.
        painter.drawArc(QRectF(size * .27, size * .22, size * .46, size * .48), 0, 180 * 16)
        painter.drawLine(int(size*.27), int(size*.46), int(size*.22), int(size*.68))
        painter.drawLine(int(size*.73), int(size*.46), int(size*.78), int(size*.68))
        painter.drawLine(int(size*.22), int(size*.68), int(size*.78), int(size*.68))
        painter.drawArc(QRectF(size*.43, size*.67, size*.14, size*.13), 180*16, 180*16)
        painter.drawLine(int(size*.50), int(size*.17), int(size*.50), int(size*.22))
    else:
        # A clean eight-spoke gear.  The centre remains hollow so the shape is
        # recognizable even at 16–20 px.
        import math
        cx = cy = size / 2
        outer, inner = size * .37, size * .25
        for i in range(8):
            a = math.radians(i * 45)
            painter.drawLine(
                int(cx + math.cos(a) * inner), int(cy + math.sin(a) * inner),
                int(cx + math.cos(a) * outer), int(cy + math.sin(a) * outer),
            )
        painter.drawEllipse(QRectF(size*.27, size*.27, size*.46, size*.46))
        painter.drawEllipse(QRectF(size*.43, size*.43, size*.14, size*.14))
    painter.end()
    return QIcon(px)


def bell_icon(size: int = 20) -> QIcon:
    return _paint_icon("bell", size)


def gear_icon(size: int = 20) -> QIcon:
    return _paint_icon("gear", size)


class ToggleSwitch(QWidget):
    toggled = Signal(bool)

    def __init__(self, checked: bool = False, parent=None):
        super().__init__(parent)
        self._checked = checked
        self._offset = 1.0 if checked else 0.0
        self.setFixedSize(46, 25)
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.anim = QPropertyAnimation(self, b"offset", self)
        self.anim.setDuration(150)
        self.anim.setEasingCurve(QEasingCurve.Type.OutCubic)

    def isChecked(self) -> bool:
        return self._checked

    def setChecked(self, checked: bool, animate: bool = False):
        checked = bool(checked)
        if self._checked == checked and not animate:
            return
        self._checked = checked
        target = 1.0 if checked else 0.0
        if animate:
            self.anim.stop(); self.anim.setStartValue(self._offset); self.anim.setEndValue(target); self.anim.start()
        else:
            self._offset = target; self.update()

    def mousePressEvent(self, event):
        if event.button() == Qt.MouseButton.LeftButton:
            self.setChecked(not self._checked, animate=True)
            self.toggled.emit(self._checked)
        super().mousePressEvent(event)

    def keyPressEvent(self, event):
        if event.key() in (Qt.Key.Key_Space, Qt.Key.Key_Return):
            self.setChecked(not self._checked, animate=True)
            self.toggled.emit(self._checked); event.accept()
        else: super().keyPressEvent(event)

    def getOffset(self) -> float:
        return self._offset

    def setOffset(self, value: float):
        self._offset = float(value); self.update()

    offset = Property(float, getOffset, setOffset)

    def paintEvent(self, event):
        p = QPainter(self); p.setRenderHint(QPainter.RenderHint.Antialiasing)
        bg = QColor(COLORS["red"] if self._checked else "#343941")
        p.setPen(Qt.PenStyle.NoPen); p.setBrush(bg)
        p.drawRoundedRect(QRectF(0, 0, self.width(), self.height()), 12.5, 12.5)
        x = 3 + self._offset * (self.width() - 23)
        p.setBrush(QColor("#FFFFFF")); p.drawEllipse(QRectF(x, 3, 19, 19))


class CheckmarkWidget(QWidget):
    def __init__(self, parent=None):
        super().__init__(parent)
        self._progress = 0.0
        self.setFixedSize(92, 92)
        self.anim = QPropertyAnimation(self, b"progress", self)
        self.anim.setDuration(650)
        self.anim.setEasingCurve(QEasingCurve.Type.OutCubic)

    def start(self):
        self.anim.stop(); self.anim.setStartValue(0.0); self.anim.setEndValue(1.0); self.anim.start()

    def getProgress(self) -> float:
        return self._progress

    def setProgress(self, v: float):
        self._progress = float(v); self.update()

    progress = Property(float, getProgress, setProgress)

    def paintEvent(self, event):
        p = QPainter(self); p.setRenderHint(QPainter.RenderHint.Antialiasing)
        center = self.rect().center(); radius = 39
        ring_color = QColor(COLORS["success"] if self._progress > 0.35 else COLORS["red"])
        pen = QPen(ring_color, 4); p.setPen(pen); p.setBrush(Qt.BrushStyle.NoBrush)
        p.drawEllipse(center, radius, radius)
        if self._progress <= 0.22:
            return
        t = min(1.0, (self._progress - 0.22) / 0.78)
        x, y = center.x(), center.y()
        a = (x - 20, y + 1); b = (x - 5, y + 17); c = (x + 24, y - 18)
        p.setPen(QPen(QColor(COLORS["success"]), 6, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap, Qt.PenJoinStyle.RoundJoin))
        if t < 0.45:
            k = t / 0.45
            p.drawLine(int(a[0]), int(a[1]), int(a[0] + (b[0]-a[0])*k), int(a[1] + (b[1]-a[1])*k))
        else:
            p.drawLine(*map(int, a), *map(int, b))
            k = (t - 0.45) / 0.55
            p.drawLine(int(b[0]), int(b[1]), int(b[0] + (c[0]-b[0])*k), int(b[1] + (c[1]-b[1])*k))


class Toast(QFrame):
    def __init__(self, parent: QWidget, text: str, kind: str = "success", timeout: int = 2800):
        from app.privacy import user_error, redact
        text = user_error(text) if kind == 'error' else redact(text)
        host = parent.window()
        super().__init__(host)
        self.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose, True)
        recorder = parent
        while recorder is not None and not hasattr(recorder, 'record_notification'):
            recorder = recorder.parentWidget()
        if recorder is not None:
            recorder.record_notification(text, kind)
        # IMPORTANT: do not build a per-instance QSS stylesheet here.
        # A few Windows/PySide6 builds parse compound runtime selectors
        # inconsistently and emit `Could not parse stylesheet of object Toast`.
        # The frame itself is styled once in APP_QSS; the dynamic accent dot
        # uses QPalette, so creating a toast cannot trigger the QSS parser.
        self.setObjectName("toast")
        color = {"success": COLORS["success"], "error": COLORS["error"], "warning": COLORS["warning"], "info": COLORS["info"]}.get(kind, COLORS["info"])
        lay = QHBoxLayout(self); lay.setContentsMargins(12, 9, 12, 9)
        dot = QLabel("●")
        dot_palette = dot.palette()
        dot_palette.setColor(QPalette.ColorRole.WindowText, QColor(color))
        dot.setPalette(dot_palette)
        dot_font = dot.font()
        dot_font.setPointSize(11)
        dot.setFont(dot_font)
        label = QLabel(text); label.setWordWrap(True); label.setMaximumWidth(360)
        label.setTextFormat(Qt.TextFormat.PlainText)
        lay.addWidget(dot); lay.addWidget(label)
        self.adjustSize(); self._reposition()
        self.show(); self.raise_()
        QTimer.singleShot(timeout, self.close)

    def _reposition(self):
        p = self.parentWidget()
        if not p: return
        self.adjustSize()
        self.move(max(12, p.width() - self.width() - 22), 70)


class EmptyState(QWidget):
    action = Signal()

    def __init__(self, title: str, text: str, action_text: str = "", parent=None):
        super().__init__(parent)
        lay = QVBoxLayout(self); lay.setAlignment(Qt.AlignmentFlag.AlignCenter); lay.setSpacing(8)
        icon = QLabel("◇"); icon.setAlignment(Qt.AlignmentFlag.AlignCenter); icon.setStyleSheet(f"font-size:42px;color:{COLORS['red']};")
        h = QLabel(title); h.setAlignment(Qt.AlignmentFlag.AlignCenter); h.setStyleSheet("font-size:18px;font-weight:700;")
        t = QLabel(text); t.setAlignment(Qt.AlignmentFlag.AlignCenter); t.setProperty("muted", True); t.setWordWrap(True); t.setMaximumWidth(450)
        lay.addWidget(icon); lay.addWidget(h); lay.addWidget(t)
        if action_text:
            b = QPushButton(action_text); b.setProperty("primary", True); b.clicked.connect(self.action.emit)
            row = QHBoxLayout(); row.addStretch(); row.addWidget(b); row.addStretch(); lay.addLayout(row)


def copy_to_clipboard(text: str):
    QApplication.clipboard().setText(text or "")
