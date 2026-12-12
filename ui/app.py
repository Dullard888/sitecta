from __future__ import annotations

import asyncio
import json
import os
import re
import sys
from pathlib import Path

from PySide6.QtCore import QEvent, QPoint, Qt, QTimer, Signal
from PySide6.QtGui import QAction, QColor, QIcon, QKeySequence, QPainter, QPen, QPixmap, QShortcut
from PySide6.QtWidgets import (
    QApplication, QDialog, QFrame, QGraphicsOpacityEffect, QHBoxLayout, QLabel, QLineEdit,
    QMainWindow, QMenu, QMessageBox, QPushButton, QStackedWidget, QSystemTrayIcon, QVBoxLayout,
    QWidget, QStyle, QScrollArea,
)

from app.config import settings
from app.license_client import (
    activate_license, current_lease_payload, lease_is_usable, require_license, LicenseError,
)
from app.ui_service import run_summary, pending_reminders

from .components import CheckmarkWidget, Toast, plan_label, bell_icon, gear_icon, ScoreBadge, fit_window_to_screen
from .theme import APP_QSS, COLORS
from .workers import run_async
from .scan_controller import ScanController
from .product_screens import OutreachScreen, IntegrationsScreen
from .screens import (
    DashboardScreen, CampaignsScreen, LeadsScreen, CRMScreen, DemosScreen, AnalyticsScreen, LogsScreen, ExportScreen,
    SettingsScreen, LicenseScreen, DiagnosticsScreen, CampaignWizard, SearchDialog, LeadDialog,
)

UI_STATE = settings.data_dir / "ui_state.json"
BOOT_LOG = settings.data_dir / "ui_boot.log"
SAFE_UI = os.getenv("SITECTA_SAFE_UI", "").strip().lower() in {"1", "true", "yes", "on"}

def _boot_log(message: str) -> None:
    try:
        BOOT_LOG.parent.mkdir(parents=True, exist_ok=True)
        with BOOT_LOG.open("a", encoding="utf-8") as fh:
            fh.write(message.rstrip() + "\n")
            fh.flush()
    except Exception:
        pass



def load_ui_state() -> dict:
    try:
        return json.loads(UI_STATE.read_text(encoding="utf-8"))
    except Exception:
        return {}


def save_ui_state(data: dict):
    UI_STATE.parent.mkdir(parents=True, exist_ok=True)
    UI_STATE.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")


class Logo(QWidget):
    """Conservative raster-free mark used by the development UI.

    This intentionally keeps the same tiny Qt paint path that was already
    stable in 3.0.6.  The branded .ico is reserved for the compiled EXE /
    installer and is not decoded by Qt at Python runtime.
    """
    def __init__(self, size=34, parent=None):
        super().__init__(parent)
        self.setFixedSize(size, size)
        self._size = size

    def paintEvent(self, event):
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        p.translate(self.width() / 2, self.height() / 2)
        p.rotate(45)
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(QColor(COLORS["red"]))
        size = self._size * 0.42
        p.drawRoundedRect(int(-size / 2), int(-size / 2), int(size), int(size), 3, 3)
        p.setBrush(QColor(COLORS["bg"]))
        p.drawRoundedRect(int(-size / 4), int(-size / 4), int(size / 2), int(size / 2), 2, 2)


class FramelessMixin:
    def _init_frameless(self):
        self._drag_pos = None
        if SAFE_UI:
            return
        self.setWindowFlags(self.windowFlags() | Qt.WindowType.FramelessWindowHint)
    def mousePressEvent(self,e):
        if e.button()==Qt.MouseButton.LeftButton and e.position().y()<58: self._drag_pos=e.globalPosition().toPoint()-self.frameGeometry().topLeft()
        super().mousePressEvent(e)
    def mouseMoveEvent(self,e):
        if self._drag_pos is not None and e.buttons() & Qt.MouseButton.LeftButton: self.move(e.globalPosition().toPoint()-self._drag_pos)
        super().mouseMoveEvent(e)
    def mouseReleaseEvent(self,e): self._drag_pos=None; super().mouseReleaseEvent(e)


class SplashWindow(QWidget, FramelessMixin):
    def __init__(self):
        super().__init__(); self._init_frameless();
        if not SAFE_UI:
            self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)
        self.resize(520,330)
        outer=QVBoxLayout(self); outer.setContentsMargins(0,0,0,0); card=QFrame(); card.setObjectName("card"); card.setStyleSheet(f"QFrame#card{{background:{COLORS['bg2']};border:1px solid {COLORS['border']};border-radius:16px;}}"); lay=QVBoxLayout(card); lay.setContentsMargins(40,38,40,34); lay.setAlignment(Qt.AlignmentFlag.AlignCenter); logo=Logo(70); lay.addWidget(logo,0,Qt.AlignmentFlag.AlignHCenter); title=QLabel("SITECTA"); title.setAlignment(Qt.AlignmentFlag.AlignCenter); title.setStyleSheet("font-size:32px;font-weight:800;letter-spacing:3px;"); lay.addWidget(title); tag=QLabel("Поиск возможностей для корпоративных продаж"); tag.setAlignment(Qt.AlignmentFlag.AlignCenter); tag.setProperty("muted",True); lay.addWidget(tag); lay.addSpacing(28); self.status=QLabel("●  Проверка лицензии..."); self.status.setAlignment(Qt.AlignmentFlag.AlignCenter); self.status.setStyleSheet(f"color:{COLORS['muted']};"); lay.addWidget(self.status); outer.addWidget(card)

    def set_status(self,text): self.status.setText("●  "+text)


class ActivationWindow(QDialog, FramelessMixin):
    activated = Signal(dict)

    def __init__(self,parent=None,expired_reason=""):
        super().__init__(parent); self._init_frameless(); self.setModal(True); self.resize(720,520); self.setWindowTitle("Активация Sitecta"); self._success=False
        root=QVBoxLayout(self); root.setContentsMargins(0,0,0,0); card=QFrame(); card.setObjectName("card"); card.setStyleSheet(f"QFrame#card{{background:{COLORS['bg2']};border:1px solid {COLORS['border']};border-radius:18px;}}"); root.addWidget(card); lay=QVBoxLayout(card); lay.setContentsMargins(42,30,42,32); lay.setSpacing(14)
        titlebar=QHBoxLayout(); logo=Logo(34); titlebar.addWidget(logo); brand=QLabel("SITECTA"); brand.setStyleSheet("font-size:16px;font-weight:800;letter-spacing:2px;"); titlebar.addWidget(brand); titlebar.addStretch(); close=QPushButton("×"); close.setProperty("ghost",True); close.setFixedWidth(38); close.clicked.connect(self.reject); titlebar.addWidget(close); lay.addLayout(titlebar)
        lay.addStretch(); self.content=QWidget(); c=QVBoxLayout(self.content); c.setAlignment(Qt.AlignmentFlag.AlignCenter); c.setSpacing(12); h=QLabel("Активация Sitecta"); h.setAlignment(Qt.AlignmentFlag.AlignCenter); h.setStyleSheet("font-size:28px;font-weight:750;"); c.addWidget(h); sub=QLabel(expired_reason or "Введите лицензионный ключ для этого устройства"); sub.setAlignment(Qt.AlignmentFlag.AlignCenter); sub.setWordWrap(True); sub.setProperty("muted",True); c.addWidget(sub)
        c.addSpacing(12); field_row=QHBoxLayout(); self.key=QLineEdit(); self.key.setPlaceholderText("ST-XXXX-XXXX-XXXX-XXXX-XXXX-XXXX-XXXX-XXXX"); self.key.setMinimumHeight(48); self.key.setContextMenuPolicy(Qt.ContextMenuPolicy.DefaultContextMenu); field_row.addWidget(self.key,1); paste=QPushButton("Вставить"); paste.clicked.connect(self.paste_key); field_row.addWidget(paste); clear=QPushButton("Очистить"); clear.setProperty("ghost",True); clear.clicked.connect(self.key.clear); field_row.addWidget(clear); c.addLayout(field_row)
        self.error=QLabel(""); self.error.setStyleSheet(f"color:{COLORS['error']};"); self.error.setAlignment(Qt.AlignmentFlag.AlignCenter); c.addWidget(self.error)
        self.key.setEchoMode(QLineEdit.EchoMode.Password)
        self.activate_btn=QPushButton("Активировать"); self.activate_btn.setProperty("primary",True); self.activate_btn.setMinimumSize(240,48); self.activate_btn.clicked.connect(self.activate); c.addWidget(self.activate_btn,0,Qt.AlignmentFlag.AlignHCenter)
        self.stage=QLabel(""); self.stage.setAlignment(Qt.AlignmentFlag.AlignCenter); self.stage.setProperty("muted",True); c.addWidget(self.stage); lay.addWidget(self.content); lay.addStretch()
        self.key.returnPressed.connect(self.activate); self._paste_shortcut = QShortcut(QKeySequence.StandardKey.Paste, self); self._paste_shortcut.activated.connect(self.paste_key)

    def paste_key(self):
        text=QApplication.clipboard().text(); self.key.setText(self.normalize_key(text)); self.key.setFocus()
    @staticmethod
    def normalize_key(text):
        raw=re.sub(r"[^A-Za-z0-9]","",str(text or "")).upper()
        prefix="ST"
        if raw.startswith("ST"):
            raw=raw[2:]
        elif raw.startswith("LF"):
            # 3.0.x keys remain valid after the rebrand. Keep the original prefix
            # so their server-side SHA-256 hash does not change.
            prefix="LF"
            raw=raw[2:]
        groups=[raw[i:i+4] for i in range(0,len(raw),4) if raw[i:i+4]]
        return prefix+"-"+"-".join(groups) if raw else ""
    def _normalize_live(self,text):
        if self.key.hasSelectedText(): return
        n=self.normalize_key(text)
        if n!=text and len(text)>2:
            pos=len(n); self.key.blockSignals(True); self.key.setText(n); self.key.setCursorPosition(pos); self.key.blockSignals(False)
    def activate(self):
        key=self.normalize_key(self.key.text().strip())
        self.key.setText(key)
        if not key: self.error.setText("●  Введите или вставьте лицензионный ключ"); return
        self.error.clear(); self.activate_btn.setEnabled(False); self.activate_btn.setText("АКТИВИРУЮ..."); self.stage.setText("Связываемся с сервером и привязываем устройство...")
        run_async(activate_license,key,on_result=self._success_activation,on_error=self._activation_error)
    def _activation_error(self,msg):
        self.activate_btn.setEnabled(True); self.activate_btn.setText("АКТИВИРОВАТЬ"); self.stage.clear(); self.error.setText("●  "+msg)
    def _success_activation(self,payload):
        self._success=True
        while self.content.layout().count():
            item=self.content.layout().takeAt(0); w=item.widget();
            if w: w.deleteLater()
        c=self.content.layout(); check=CheckmarkWidget(); c.addWidget(check,0,Qt.AlignmentFlag.AlignHCenter); h=QLabel("Лицензия активирована"); h.setAlignment(Qt.AlignmentFlag.AlignCenter); h.setStyleSheet("font-size:25px;font-weight:750;"); c.addWidget(h); plan=QLabel(f"Тариф «{plan_label(payload.get('plan'))}»\nДействует до {payload.get('subscription_expires_at','—')}"); plan.setAlignment(Qt.AlignmentFlag.AlignCenter); plan.setProperty("muted",True); c.addWidget(plan); b=QPushButton("Продолжить"); b.setProperty("primary",True); b.clicked.connect(lambda:(self.activated.emit(payload),self.accept())); c.addWidget(b,0,Qt.AlignmentFlag.AlignHCenter); check.start(); QTimer.singleShot(1200,lambda: (self.activated.emit(payload),self.accept()) if self.isVisible() else None)


class OnboardingDialog(QDialog):
    def __init__(self,parent=None):
        super().__init__(parent); self.resize(620,430); self.setModal(True); self.setWindowTitle("Добро пожаловать"); root=QVBoxLayout(self); root.setContentsMargins(28,26,28,24); self.stack=QStackedWidget(); root.addWidget(self.stack,1)
        self.stack.addWidget(self._page("Куда сохранять результаты?","При создании кампании выберите отдельную папку. Sitecta положит туда выгрузки, демо, логи и скриншоты — база лидов при этом останется внутри приложения."))
        self.stack.addWidget(self._page("Выберите скорость работы","По умолчанию используется профиль «Обычный». Его можно изменить в настройках сканирования."))
        self.stack.addWidget(self._page("Всё готово","Создайте первую кампанию или сначала откройте «Все успешные» и посмотрите, как Sitecta оценивает сайты."))
        row=QHBoxLayout(); self.skip=QPushButton("Пропустить"); self.skip.setProperty("ghost",True); self.skip.clicked.connect(self.accept); row.addWidget(self.skip); row.addStretch(); self.next=QPushButton("Далее"); self.next.setProperty("primary",True); self.next.clicked.connect(self.advance); row.addWidget(self.next); root.addLayout(row)
    def _page(self,title,text): w=QWidget(); l=QVBoxLayout(w); l.setAlignment(Qt.AlignmentFlag.AlignCenter); h=QLabel(title); h.setAlignment(Qt.AlignmentFlag.AlignCenter); h.setStyleSheet("font-size:26px;font-weight:750;"); t=QLabel(text); t.setWordWrap(True); t.setMaximumWidth(440); t.setAlignment(Qt.AlignmentFlag.AlignCenter); t.setProperty("muted",True); l.addWidget(h); l.addWidget(t); return w
    def advance(self):
        i=self.stack.currentIndex();
        if i>=self.stack.count()-1:self.accept();return
        self.stack.setCurrentIndex(i+1); self.next.setText("Готово" if i+1==self.stack.count()-1 else "Далее")


class ScanResultDialog(QDialog):
    open_last = Signal()
    open_hot = Signal()
    open_campaign = Signal(int, str)
    def __init__(self,result,parent=None):
        super().__init__(parent); self.setModal(True); self.resize(560,390)
        root=QVBoxLayout(self); root.setContentsMargins(28,26,28,24)
        run_id=result.get("run_id"); campaign_id=result.get("campaign_id"); s=run_summary(int(run_id)) if run_id else {}
        h=QLabel("Скан остановлен" if result.get("cancelled") else "Скан завершён"); h.setStyleSheet("font-size:26px;font-weight:750;"); root.addWidget(h)
        sub=QLabel(f"Проход #{run_id or '—'} · проверено {int(result.get('done') or 0):,} сайтов"); sub.setProperty("muted",True); root.addWidget(sub)
        card=QFrame(); card.setObjectName("card"); lay=QHBoxLayout(card); lay.setContentsMargins(16,16,16,16)
        if campaign_id is not None:
            matched=int(result.get("campaign_matched_count") or 0); rejected=int(result.get("campaign_rejected_count") or 0); evaluated=int(result.get("campaign_evaluated_count") or 0)
            vals=[("Подошли",matched,COLORS['success']),("Отбракованы",rejected,COLORS['warning']),("Ошибки",result.get("failed",0),COLORS['error'])]
        else:
            vals=[("Успешные",s.get("successful_count",result.get("ok",0)),COLORS['success']),("Горячие",s.get("hot_count",result.get("strong",0)),COLORS['warning']),("Ошибки",result.get("failed",0),COLORS['error'])]
        for label,val,color in vals:
            box=QVBoxLayout(); a=QLabel(label); a.setProperty("muted",True); b=QLabel(str(int(val or 0))); b.setStyleSheet(f"font-size:24px;font-weight:750;color:{color};"); box.addWidget(a); box.addWidget(b); lay.addLayout(box)
        root.addWidget(card)
        row=QHBoxLayout()
        if campaign_id is not None:
            note=QLabel("В результаты кампании попадают только сайты, прошедшие её нишу, географию и фильтры качества. Для доверия можно отдельно открыть отбракованные сайты и увидеть причину исключения.")
            note.setWordWrap(True); note.setProperty("muted",True); root.addWidget(note)
            a=QPushButton("Все подходящие"); a.setProperty("primary",True); a.clicked.connect(lambda:(self.open_campaign.emit(int(campaign_id),"successful"),self.accept())); row.addWidget(a)
            b=QPushButton("Проверка алгоритма"); b.clicked.connect(lambda:(self.open_campaign.emit(int(campaign_id),"all"),self.accept())); row.addWidget(b)
        else:
            note=QLabel("Можно открыть все обработанные без ошибки результаты этого прохода — включая лиды с низкими оценками — и вручную проверить качество алгоритма."); note.setWordWrap(True); note.setProperty("muted",True); root.addWidget(note)
            a=QPushButton("Все обработанные этого скана"); a.setProperty("primary",True); a.clicked.connect(lambda:(self.open_last.emit(),self.accept())); row.addWidget(a)
            b=QPushButton("Только горячие"); b.clicked.connect(lambda:(self.open_hot.emit(),self.accept())); row.addWidget(b)
        root.addLayout(row)


class RemindersPopover(QFrame):
    open_lead = Signal(int)
    open_page = Signal(str)
    read_changed = Signal()

    def __init__(self, parent=None):
        # A small non-modal popup anchored to the bell. It closes when the user
        # clicks elsewhere and never blocks the whole application with a dialog.
        super().__init__(None, Qt.WindowType.Popup | Qt.WindowType.FramelessWindowHint)
        self.setObjectName("reminderPopover")
        self.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose, True)
        self.setFixedWidth(420)
        self.setMaximumHeight(380)
        self.setStyleSheet(
            f"QFrame#reminderPopover{{background:{COLORS['bg2']};border:1px solid {COLORS['border']};border-radius:12px;}}"
        )
        root = QVBoxLayout(self)
        root.setContentsMargins(14, 12, 14, 14)
        root.setSpacing(10)
        head = QHBoxLayout()
        title = QLabel("Уведомления")
        title.setStyleSheet("font-size:16px;font-weight:750;")
        head.addWidget(title)
        head.addStretch()
        self.count_label = QLabel("")
        self.count_label.setProperty("muted", True)
        head.addWidget(self.count_label)
        read = QPushButton('Прочитать всё')
        read.setProperty('ghost', True)
        read.clicked.connect(self.mark_read)
        head.addWidget(read)
        root.addLayout(head)

        from PySide6.QtWidgets import QScrollArea
        self.scroll = QScrollArea()
        self.scroll.setWidgetResizable(True)
        self.scroll.setFrameShape(QFrame.Shape.NoFrame)
        self.container = QWidget()
        self.list = QVBoxLayout(self.container)
        self.list.setContentsMargins(0, 0, 0, 0)
        self.list.setSpacing(8)
        self.scroll.setWidget(self.container)
        root.addWidget(self.scroll, 1)
        self.refresh()

    def refresh(self):
        from app.notifications import recent, unread_count
        while self.list.count():
            it = self.list.takeAt(0)
            w = it.widget()
            if w:
                w.deleteLater()
        rows = pending_reminders(50)
        events = recent(30)
        self.count_label.setText(str(unread_count()))
        for event in events:
            card=QFrame(); card.setObjectName('card'); lay=QVBoxLayout(card); lay.setContentsMargins(12,10,12,10)
            kinds={'success':'Готово','warning':'Внимание','error':'Ошибка','info':'Информация'}
            meta=QLabel(('Новое · ' if not event['is_read'] else '')+kinds.get(event['kind'],'Событие')+' · '+str(event['created_at'])[:16]+' UTC')
            meta.setProperty('muted',True); lay.addWidget(meta)
            body=QLabel(event['body']); body.setTextFormat(Qt.TextFormat.PlainText); body.setWordWrap(True); lay.addWidget(body)
            if event.get('page'):
                b=QPushButton('Открыть раздел'); b.clicked.connect(lambda _,p=event['page']:(self.open_page.emit(p),self.close())); lay.addWidget(b)
            self.list.addWidget(card)
        if not rows and not events:
            empty = QLabel("Новых событий нет. Здесь появятся результаты операций и напоминания.")
            empty.setWordWrap(True)
            empty.setProperty("muted", True)
            empty.setMinimumHeight(46)
            self.list.addWidget(empty)
            self.list.addStretch()
            self.resize(420, 110)
            return
        for row in rows:
            card = QFrame()
            card.setObjectName("card")
            lay = QHBoxLayout(card)
            lay.setContentsMargins(12, 9, 10, 9)
            lay.setSpacing(10)
            left = QVBoxLayout()
            left.setSpacing(3)
            name = QLabel(str(row.get("company") or row.get("title") or row.get("domain") or "Лид"))
            name.setWordWrap(True)
            name.setMaximumWidth(285)
            name.setStyleSheet("font-weight:700;")
            due = str(row.get("due_at") or "—").replace("T", " ")[:16]
            meta = QLabel(("Просрочено · " if row.get("is_due") else "Запланировано · ") + due)
            meta.setProperty("muted", True)
            left.addWidget(name)
            left.addWidget(meta)
            lay.addLayout(left, 1)
            btn = QPushButton("Открыть")
            btn.setFixedWidth(78)
            lid = int(row.get("lead_id") or 0)
            btn.clicked.connect(lambda _=False, lid=lid: self._open(lid))
            lay.addWidget(btn)
            self.list.addWidget(card)
        self.list.addStretch()
        self.resize(420, min(380, 76 + (len(rows)+len(events)) * 94))

    def mark_read(self):
        from app.notifications import mark_all_read
        mark_all_read(); self.refresh(); self.read_changed.emit()

    def show_under(self, anchor: QWidget):
        self.refresh()
        anchor_rect = anchor.rect()
        bottom_right = anchor.mapToGlobal(anchor_rect.bottomRight())
        screen = QApplication.screenAt(bottom_right) or QApplication.primaryScreen()
        avail = screen.availableGeometry()
        x = bottom_right.x() - self.width() + 1
        y = bottom_right.y() + 7
        x = max(avail.left() + 8, min(x, avail.right() - self.width() - 8))
        y = max(avail.top() + 8, min(y, avail.bottom() - self.height() - 8))
        self.move(x, y)
        self.show()
        self.raise_()

    def _open(self, lead_id: int):
        if lead_id:
            self.open_lead.emit(lead_id)
        self.close()


class MainWindow(QMainWindow):
    def __init__(self):
        _boot_log("main:init-start")
        # 4.0.2: the main tester window deliberately uses the native OS frame.
        # The 4.0.1 frameless resize filter depended on PySide enum conversions
        # that changed between PySide6 builds and could break all mouse events.
        # Native framing restores Windows move/resize/minimize/maximize/close
        # behaviour without reimplementing the window manager in Python.
        super().__init__(); self.resize(1440,900); self.setMinimumSize(1024,640); self.setWindowTitle(settings.product_name); self.scan=ScanController(self); self.state=load_ui_state(); self._force_close=False; self._shutting_down=False
        self.setWindowFlag(Qt.WindowType.FramelessWindowHint, False)
        self.setWindowFlag(Qt.WindowType.Window, True)
        fit_window_to_screen(self, 1440, 900, center=True)
        self._reminder_popover = None
        _boot_log("main:base-ok")
        self.central=QWidget(); self.setCentralWidget(self.central); root=QVBoxLayout(self.central); root.setContentsMargins(0,0,0,0); root.setSpacing(0); self.topbar=QFrame(); self.topbar.setObjectName("topbar"); self.topbar.setFixedHeight(64); self.topbar.setStyleSheet(f"QFrame#topbar{{background-color:{COLORS['bg2']};border-bottom:1px solid {COLORS['border']};}}"); bar=QHBoxLayout(self.topbar); bar.setContentsMargins(18,0,10,0); bar.setSpacing(4); bar.addWidget(Logo(32)); brand=QLabel("SITECTA"); brand.setStyleSheet("font-size:14px;font-weight:800;letter-spacing:2px;"); bar.addWidget(brand); bar.addSpacing(18)
        self.central.setObjectName('workspace')
        self.context_label=QLabel('Рабочее пространство'); self.context_label.setProperty('muted',True); bar.addWidget(self.context_label)
        bar.addStretch()
        self.scan_indicator=QLabel('Поиск не запущен'); self.scan_indicator.setProperty('muted',True); bar.addWidget(self.scan_indicator); bar.addSpacing(16)
        search=QPushButton('Поиск  Ctrl+K'); search.setProperty('ghost',True); search.clicked.connect(self.quick_search); bar.addWidget(search)
        self.reminder_wrap=QWidget(); self.reminder_wrap.setFixedSize(42,40)
        self.reminder_btn=QPushButton(self.reminder_wrap); self.reminder_btn.setGeometry(0,1,38,38); self.reminder_btn.setIcon(bell_icon(19)); self.reminder_btn.setToolTip("Напоминания"); self.reminder_btn.setProperty("ghost",True); self.reminder_btn.clicked.connect(self.open_reminders)
        self.reminder_badge=QLabel("", self.reminder_wrap); self.reminder_badge.setAlignment(Qt.AlignmentFlag.AlignCenter); self.reminder_badge.setStyleSheet("background:#E5484D;color:white;border:2px solid #0F1621;border-radius:9px;font-size:10px;font-weight:800;padding:0px;"); self.reminder_badge.hide(); self.reminder_badge.raise_(); bar.addWidget(self.reminder_wrap)
        self.settings_btn=QPushButton(); self.settings_btn.setIcon(gear_icon(19)); self.settings_btn.setToolTip("Настройки"); self.settings_btn.setProperty("ghost",True); self.settings_btn.setFixedWidth(38); self.settings_btn.clicked.connect(lambda:self.show_page("settings")); bar.addWidget(self.settings_btn)
        self.license_btn=QPushButton("ПРО"); self.license_btn.setToolTip("Лицензия"); self.license_btn.setMaximumWidth(175); self.license_btn.clicked.connect(lambda:self.show_page("license")); bar.addWidget(self.license_btn)
        # Window controls are provided by the native Windows title bar in 4.0.2.
        # This is intentionally more conservative for tester builds: moving,
        # resizing and system buttons keep working across PySide6 versions.
        root.addWidget(self.topbar)
        if settings.investor_demo:
            banner=QLabel('ДЕМОНСТРАЦИЯ · вымышленные компании и показатели · внешние отправки отключены'); banner.setWordWrap(True); banner.setStyleSheet('background:#243451;color:#D4E2FF;padding:8px 20px;font-size:13px;'); root.addWidget(banner)
        body=QHBoxLayout(); body.setContentsMargins(0,0,0,0); body.setSpacing(0)
        self.sidebar=QFrame(); self.sidebar.setObjectName('sidebar'); self.sidebar.setFixedWidth(208); side=QVBoxLayout(self.sidebar); side.setContentsMargins(12,16,12,16); side.setSpacing(4)
        self.nav_buttons={}; self.nav_names=[('dashboard','Обзор'),('leads','Компании'),('campaigns','Кампании и поиск'),('demos','Фабрика демо'),('outreach','Сообщения'),('crm','Воронка'),('analytics','Аналитика'),('integrations','Интеграции'),('export','Экспорт'),('license','Лицензия'),('diagnostics','Система'),('logs','Журнал'),('settings','Настройки')]
        for index,(key,label) in enumerate(self.nav_names):
            if index in (0,9):
                section=QLabel('РАБОТА' if index==0 else 'УПРАВЛЕНИЕ'); section.setProperty('sectionLabel',True); side.addWidget(section)
            b=QPushButton(label); b.setProperty('nav',True); b.setAccessibleName(label); b.clicked.connect(lambda _,k=key:self.show_page(k)); side.addWidget(b); self.nav_buttons[key]=b
        side.addStretch(); version=QLabel('Sitecta  ·  '+(settings.root/'VERSION.txt').read_text().strip()); version.setProperty('sectionLabel',True); side.addWidget(version)
        nav_scroll=QScrollArea(); nav_scroll.setWidgetResizable(True); nav_scroll.setFrameShape(QFrame.Shape.NoFrame); nav_scroll.setFixedWidth(208); self.sidebar.setMinimumWidth(190); self.sidebar.setMaximumWidth(208); nav_scroll.setWidget(self.sidebar); body.addWidget(nav_scroll); self.stack=QStackedWidget(); body.addWidget(self.stack,1); root.addLayout(body,1); self.pages={}
        _boot_log("main:pages-create-start")
        self.pages["dashboard"]=DashboardScreen(self.scan); _boot_log("main:page-dashboard-ok")
        self.pages["campaigns"]=CampaignsScreen(); _boot_log("main:page-campaigns-ok")
        self.pages["leads"]=LeadsScreen(); _boot_log("main:page-leads-ok")
        self.pages["crm"]=CRMScreen(); _boot_log("main:page-crm-ok")
        self.pages["demos"]=DemosScreen(); _boot_log("main:page-demos-ok")
        self.pages["analytics"]=AnalyticsScreen(); _boot_log("main:page-analytics-ok")
        self.pages["logs"]=LogsScreen(); _boot_log("main:page-logs-ok")
        self.pages["export"]=ExportScreen(); _boot_log("main:page-export-ok")
        from .investor_info import InvestorInfoScreen
        self.pages["settings"]=InvestorInfoScreen('Настройки') if settings.investor_demo else SettingsScreen(); _boot_log("main:page-settings-ok")
        self.pages["license"]=InvestorInfoScreen('Лицензия') if settings.investor_demo else LicenseScreen(); _boot_log("main:page-license-ok")
        self.pages["diagnostics"]=DiagnosticsScreen(); _boot_log("main:page-diagnostics-ok")
        self.pages['outreach']=OutreachScreen(); self.pages['outreach'].open_lead.connect(lambda lid:LeadDialog(lid,self).exec())
        self.pages['integrations']=IntegrationsScreen(); self.pages['integrations'].configure.connect(self.configure_integration)
        for p in self.pages.values(): self.stack.addWidget(p)
        self.pages["dashboard"].open_leads.connect(self.open_leads_view); self.pages["dashboard"].new_campaign.connect(self.open_campaign_wizard); self.pages["dashboard"].stop_scan.connect(self.scan.stop); self.pages["campaigns"].run_campaign.connect(self.start_campaign); self.pages["campaigns"].open_campaign.connect(self.open_campaign_view); self.pages["license"].reactivate.connect(self.reactivate)
        self.scan.started.connect(lambda *_: self.pages["dashboard"].on_scan_progress({"phase":"scan_sites","active":True,"requested":_[0] if _ else 0,"done":0})); self.scan.progress.connect(self.pages["dashboard"].on_scan_progress); self.scan.finished.connect(self.on_scan_finished); self.scan.failed.connect(self.on_scan_failed)
        self.scan.progress.connect(lambda p:self.scan_indicator.setText('Поиск выполняется' if p.get('active') else 'Поиск не запущен'))
        self.scan.started.connect(lambda amount,cid:self.context_label.setText(f'Кампания №{cid}' if cid else 'Общий поиск'))
        self._sc_search=QShortcut(QKeySequence("Ctrl+K"),self); self._sc_search.activated.connect(self.quick_search)
        self._sc_new=QShortcut(QKeySequence("Ctrl+N"),self); self._sc_new.activated.connect(self.open_campaign_wizard)
        self._sc_export=QShortcut(QKeySequence("Ctrl+E"),self); self._sc_export.activated.connect(lambda:self.show_page("export"))
        self._sc_settings=QShortcut(QKeySequence("Ctrl+,"),self); self._sc_settings.activated.connect(lambda:self.show_page("settings"))
        self._setup_tray(); _boot_log("main:tray-ok")
        self.refresh_license_pill(); self.show_page("dashboard"); _boot_log("main:dashboard-refresh-ok")
        QTimer.singleShot(400,self.maybe_onboard)
        self._reminder_timer=QTimer(self); self._reminder_timer.setInterval(60_000); self._reminder_timer.timeout.connect(self.refresh_reminder_badge); self._reminder_timer.start(); self.refresh_reminder_badge()
        _boot_log("main:init-done")

    def refresh_reminder_badge(self):
        try:
            from app.notifications import unread_count
            rows=pending_reminders(100)
            due=sum(1 for x in rows if x.get('is_due')); total=unread_count()+due
            self.reminder_btn.setToolTip(f'Уведомления: {total} новых, {due} касаний требуют внимания')
            self.reminder_btn.setAccessibleName(self.reminder_btn.toolTip())
            if total:
                label="99+" if total > 99 else str(total)
                self.reminder_badge.setText(label)
                width=24 if total > 99 else (20 if total > 9 else 18)
                self.reminder_badge.setFixedSize(width,18)
                self.reminder_badge.move(self.reminder_wrap.width()-width, 0)
                self.reminder_badge.show(); self.reminder_badge.raise_()
            else:
                self.reminder_badge.hide()
            if self._reminder_popover is not None and self._reminder_popover.isVisible():
                self._reminder_popover.refresh()
        except Exception:
            self.reminder_btn.setToolTip("Напоминания")
            self.reminder_badge.hide()

    def open_reminders(self):
        if self._reminder_popover is not None and self._reminder_popover.isVisible():
            self._reminder_popover.close(); self._reminder_popover=None; return
        pop=RemindersPopover(self)
        self._reminder_popover=pop
        pop.destroyed.connect(lambda *_: setattr(self, "_reminder_popover", None))
        pop.open_lead.connect(lambda lid: LeadDialog(lid,self).exec())
        pop.open_page.connect(self.show_page)
        pop.read_changed.connect(self.refresh_reminder_badge)
        pop.show_under(self.reminder_wrap)
        self.refresh_reminder_badge()
    def showEvent(self, event):
        super().showEvent(event)
        if os.name == "nt":
            QTimer.singleShot(0, self._apply_windows_titlebar_theme)

    def _apply_windows_titlebar_theme(self):
        """Ask Windows 10/11 to render the native caption in dark mode."""
        if os.name != "nt":
            return
        try:
            import ctypes
            hwnd = int(self.winId())
            enabled = ctypes.c_int(1)
            # 20 is DWMWA_USE_IMMERSIVE_DARK_MODE on current Windows;
            # 19 is used by older Windows 10 builds.
            for attr in (20, 19):
                try:
                    result = ctypes.windll.dwmapi.DwmSetWindowAttribute(
                        ctypes.c_void_p(hwnd), ctypes.c_uint(attr),
                        ctypes.byref(enabled), ctypes.sizeof(enabled)
                    )
                    if result == 0:
                        break
                except Exception:
                    continue
        except Exception:
            pass

    def _setup_tray(self):
        self.tray = None
        if SAFE_UI or not QSystemTrayIcon.isSystemTrayAvailable():
            return
        self.tray = QSystemTrayIcon(self)
        # Do not decode the multi-resolution .ico in the Python runtime.
        # The executable / installer still receive that icon at build time.
        self.tray.setIcon(self.style().standardIcon(QStyle.StandardPixmap.SP_ComputerIcon))
        menu = QMenu()
        open_action = menu.addAction("Открыть Sitecta")
        open_action.triggered.connect(self.show_from_tray)
        stop_action = menu.addAction("Остановить скан")
        stop_action.triggered.connect(self.scan.stop)
        menu.addSeparator()
        quit_action = menu.addAction("Выход")
        quit_action.triggered.connect(self.quit_app)
        self.tray.setContextMenu(menu)
        self.tray.activated.connect(lambda reason: self.show_from_tray() if reason == QSystemTrayIcon.ActivationReason.DoubleClick else None)
        self.tray.show()
    def show_from_tray(self): self.show(); self.raise_(); self.activateWindow()
    def quit_app(self):
        self._force_close=True; self.close()
    def closeEvent(self,event):
        if self.scan.running and (self._force_close or self.tray is None):
            self._shutting_down=True; self.scan.stop(); self.scan_indicator.setText('Останавливаем поиск перед выходом…')
            event.ignore()
            QTimer.singleShot(250,self._finish_shutdown)
            return
        if self._force_close:
            event.accept(); QApplication.quit(); return
        if self.tray is None:
            event.accept(); QApplication.quit(); return
        self.hide()
        self.tray.showMessage("Sitecta", "Приложение продолжает работать в фоне.", QSystemTrayIcon.MessageIcon.Information, 1800)
        event.ignore()
    def show_page(self,key):
        if key not in self.pages:return
        p=self.pages[key]; self.stack.setCurrentWidget(p)
        try:p.refresh()
        except Exception as exc:Toast(self,str(exc),'error')
        for k,b in self.nav_buttons.items(): b.setProperty("navActive",k==key); b.style().unpolish(b); b.style().polish(b)
    def _finish_shutdown(self):
        if self.scan.running:QTimer.singleShot(250,self._finish_shutdown)
        else:self._force_close=True; self.close()
    def record_notification(self,text,kind):
        from app.notifications import record
        key=next((k for k,p in self.pages.items() if p is self.stack.currentWidget()),'dashboard')
        record(text,kind,key); self.refresh_reminder_badge()
    def configure_integration(self,key):
        if settings.investor_demo:
            self.show_page('settings'); return
        self.show_page('settings')
        labels={'2gis':'Источники и API','yandex':'Источники и API','domain':'Система','telegram':'Система'}
        tabs=self.pages['settings'].tabs; target=labels.get(key,'Интеграции')
        for i in range(tabs.count()):
            if tabs.tabText(i)==target:tabs.setCurrentIndex(i); break
    def open_leads_view(self,view):
        self.pages["leads"].clear_campaign(view)
        self.show_page("leads")
    def open_campaign_view(self,campaign_id,view="successful"):
        self.pages["leads"].set_campaign(int(campaign_id),view)
        self.show_page("leads")
    def refresh_license_pill(self):
        if settings.investor_demo:
            self.license_btn.setText('Демо-режим'); return
        p=current_lease_payload() or {}; ok,_=lease_is_usable(p) if p else (False,''); self.license_btn.setText('Лицензия активна' if ok else 'Проверить лицензию')
    def open_campaign_wizard(self):
        w=CampaignWizard(self); w.created.connect(self.start_campaign); w.exec()
    def start_campaign(self,cid,amount):
        if self.scan.running: Toast(self,"Скан уже идёт","warning"); return
        if not self.scan.start(int(amount),int(cid)): Toast(self,"Не удалось запустить скан","error"); return
        self.show_page("dashboard"); Toast(self,f"Кампания #{cid} запущена","info")
    def on_scan_finished(self,result):
        if self._shutting_down:return
        label='Поиск остановлен' if result.get('cancelled') else 'Поиск завершён'
        self.scan_indicator.setText(label); self.record_notification(f"{label}: обработано {int(result.get('done') or 0)} компаний",'info' if result.get('cancelled') else 'success')
        self.pages["dashboard"].refresh(); self.pages["campaigns"].refresh(); self.pages["leads"]._rebuild_scope(); self.pages["leads"].refresh(); self.pages["analytics"].refresh(); d=ScanResultDialog(result,self); d.open_last.connect(lambda:self.open_leads_view("last_run")); d.open_hot.connect(lambda:self.open_leads_view("hot")); d.open_campaign.connect(self.open_campaign_view); d.exec()
    def on_scan_failed(self,msg): self.scan_indicator.setText('Ошибка поиска'); Toast(self,msg,"error",timeout=6000); self.pages["dashboard"].refresh()
    def quick_search(self):
        d=SearchDialog(self); d.open_lead.connect(lambda lid:LeadDialog(lid,self).exec()); d.exec()
    def reactivate(self):
        a=ActivationWindow(self); a.activated.connect(lambda _:(self.refresh_license_pill(),self.pages["license"].refresh())); a.exec()
    def maybe_onboard(self):
        if settings.investor_demo:return
        if not self.state.get("onboarding_done"):
            OnboardingDialog(self).exec(); self.state["onboarding_done"]=True; save_ui_state(self.state)


class SitectaApplication:
    def __init__(self):
        _boot_log(f"app:init safe_ui={int(SAFE_UI)}")
        if os.name == "nt":
            # Prefer the software raster path in the Python desktop build.  It
            # avoids vendor/OpenGL driver crashes that surface as 0xC0000005
            # inside QApplication.exec() and cannot be caught by Python.
            try:
                QApplication.setAttribute(Qt.ApplicationAttribute.AA_UseSoftwareOpenGL, True)
            except Exception:
                pass
        self.app = QApplication(sys.argv)
        _boot_log("app:qapplication-ok")
        try:
            self.app.setStyle("Fusion")
            _boot_log("app:fusion-style-ok")
        except Exception as exc:
            _boot_log(f"app:fusion-style-failed {type(exc).__name__}: {exc}")
        self.app.setApplicationName(settings.product_name)
        # Keep runtime icon decoding out of the Python development build.
        # Nuitka/Inno still embed assets/sitecta.ico into the shipped binary.
        self.app.setQuitOnLastWindowClosed(False)
        self.app.setStyleSheet(APP_QSS)
        _boot_log("app:stylesheet-ok")
        self.splash = SplashWindow()
        _boot_log("app:splash-created")
        self.main = None
    def run(self):
        _boot_log("app:splash-show")
        self.splash.show(); self._center(self.splash); QTimer.singleShot(450,self.check_license)
        _boot_log("app:event-loop")
        return self.app.exec()
    def _center(self,w):
        fit_window_to_screen(w, center=True)
    def check_license(self):
        self.splash.set_status("Проверка лицензии..."); payload=current_lease_payload()
        if not payload:
            QTimer.singleShot(250,lambda:self.show_activation("")); return
        ok,reason=lease_is_usable(payload)
        if not ok:
            QTimer.singleShot(250,lambda:self.show_activation(reason)); return
        # Try an online refresh in the background, but do not block a usable offline lease.
        self._license_worker = run_async(
            require_license,
            on_result=lambda p:self.open_main(),
            on_error=lambda _e:self.open_main(),
            on_finished=lambda:setattr(self, "_license_worker", None),
        )
    def show_activation(self,reason=""):
        self.splash.hide(); a=ActivationWindow(expired_reason=reason); self._center(a); a.activated.connect(lambda _p:self.open_main()); a.exec()
        if not a._success and self.main is None: self.app.quit()
    def open_main(self):
        if self.main is not None:return
        if settings.investor_demo:
            from app.investor_demo import seed_workspace
            seed_workspace()
        _boot_log("app:main-create")
        self.splash.set_status("Запуск интерфейса..."); self.main=MainWindow(); self._center(self.main); QTimer.singleShot(300,self._show_main)
        _boot_log("app:main-created")
    def _show_main(self): self.splash.hide(); self.main.show()


def main():
    return SitectaApplication().run()
