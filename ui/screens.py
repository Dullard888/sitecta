from __future__ import annotations

import asyncio
import json
import os
from datetime import datetime
from pathlib import Path
from typing import Any

from PySide6.QtCore import QDateTime, QSize, Qt, QTimer, Signal, QUrl
from PySide6.QtGui import QDesktopServices, QPixmap, QShortcut, QKeySequence
from PySide6.QtWidgets import (
    QAbstractItemView, QButtonGroup, QCheckBox, QComboBox, QDateTimeEdit, QDialog,
    QDialogButtonBox, QDoubleSpinBox, QFileDialog, QFormLayout, QFrame, QGridLayout,
    QHBoxLayout, QHeaderView, QLabel, QLineEdit, QListWidget, QListWidgetItem, QMessageBox,
    QPushButton, QScrollArea, QSizePolicy, QSpinBox, QSplitter, QStackedWidget, QTableWidget,
    QTableWidgetItem, QTabWidget, QTextEdit, QVBoxLayout, QWidget,
)

from app.config import settings
from app.ui_service import (
    STATUS_LABELS, STATUS_COLORS, dashboard_payload, lead_counts, list_leads, lead_details,
    save_lead_crm, campaigns_payload, create_campaign_from_ui, crm_columns, analytics_payload,
    export_view, run_summary, latest_run_id, team_members, campaign_payload, normalize_status,
    update_campaign_from_ui, delete_campaign_from_ui, pending_reminders,
)
from app.outreach import build_call_script, build_message, build_email
from app.growth_service import (
    analyze_lead, growth_details, create_demo as create_growth_demo,
    generate_outreach, add_note as add_growth_note, demos_payload, jobs_payload, capture_screenshots,
)
from app.db import connect, get_lead
from app.concept import generate_concept
from app.comparison import make_before_after
from app.naming import safe_stem
from app.license_client import current_lease_payload, license_summary, deactivate_installation, refresh_license, lease_is_usable
from app.diagnostics import run_diagnostics
from app.updater import check_update, download_update, launch_installer

from .components import (
    Card, StatCard, ScoreBadge, StatusChip, ToggleSwitch, Toast, EmptyState,
    copy_to_clipboard, plan_label, fit_window_to_screen,
)
from .theme import COLORS
from .workers import run_async, run_function


def _fmt_money(value: Any) -> str:
    try:
        return f"{float(value or 0):,.0f} ₽".replace(",", " ")
    except Exception:
        return "0 ₽"


def _first_json(row: dict, key: str) -> str:
    raw = row.get(key, "[]")
    try:
        values = json.loads(raw or "[]") if isinstance(raw, str) else raw
        return str(values[0]) if values else ""
    except Exception:
        return ""


def _display_name(row: dict) -> str:
    return str(row.get("company") or row.get("title") or row.get("domain") or "—")[:100]


def _greeting() -> str:
    hour = datetime.now().hour
    if 5 <= hour < 12:
        return "Доброе утро."
    if 12 <= hour < 18:
        return "Добрый день."
    if 18 <= hour < 23:
        return "Добрый вечер."
    return "Доброй ночи."


class Screen(QWidget):
    toast_requested = Signal(str, str)

    def refresh(self):
        pass


class DashboardScreen(Screen):
    open_leads = Signal(str)
    new_campaign = Signal()
    stop_scan = Signal()

    def __init__(self, scan_controller, parent=None):
        super().__init__(parent)
        self.scan = scan_controller
        outer=QVBoxLayout(self); outer.setContentsMargins(0,0,0,0); scroll=QScrollArea(); scroll.setWidgetResizable(True); scroll.setFrameShape(QFrame.Shape.NoFrame); content=QWidget(); scroll.setWidget(content); outer.addWidget(scroll)
        root = QVBoxLayout(content); root.setContentsMargins(28, 24, 28, 28); root.setSpacing(18)
        self.greeting_label = QLabel('Рабочий обзор'); self.greeting_label.setProperty("heading", True)
        sub = QLabel('Найдите компании → проверьте факты → подготовьте предложение → назначьте контакт.'); sub.setProperty("muted", True); sub.setWordWrap(True)
        root.addWidget(self.greeting_label); root.addWidget(sub)
        self.current_campaign=QLabel(); self.current_campaign.setProperty('subheading',True); self.current_campaign.setWordWrap(True)
        self.primary_action=QPushButton('Создать кампанию'); self.primary_action.setProperty('primary',True); self.primary_action.clicked.connect(self._next_action)
        action_row=QHBoxLayout(); action_row.addWidget(self.current_campaign,1); action_row.addWidget(self.primary_action); root.addLayout(action_row)

        self.stats_grid = QGridLayout(); self.stats_grid.setHorizontalSpacing(12); self.stats_grid.setVerticalSpacing(12)
        self.cards = {
            "new": StatCard("Найдено"), "analyzed": StatCard("Проанализировано"),
            "hot": StatCard("Горячие"), "demos": StatCard("Демо"),
            "ready": StatCard("Готовы к контакту"), "replies": StatCard("Ответы"),
            "interested": StatCard("Заинтересованы"), "sold": StatCard("Сделки"),
        }
        for i, c in enumerate(self.cards.values()):
            c.setMinimumHeight(112); c.layout_.setContentsMargins(14,12,14,12); c.layout_.setSpacing(4); c.value.setStyleSheet('font-size:24px;font-weight:700;')
            c.title.setWordWrap(True); c.subtitle.setWordWrap(True)
            self.stats_grid.setColumnStretch(i % 4, 1)
            self.stats_grid.addWidget(c, i // 4, i % 4)
        root.addLayout(self.stats_grid)

        self.scan_card = Card(padding=18)
        row = QHBoxLayout(); self.scan_title = QLabel("Сканирование не запущено"); self.scan_title.setProperty("subheading", True)
        self.scan_status = QLabel("Готово к запуску"); self.scan_status.setProperty("muted", True)
        txt = QVBoxLayout(); txt.addWidget(self.scan_title); txt.addWidget(self.scan_status)
        row.addLayout(txt, 1)
        self.stop_btn = QPushButton("Остановить"); self.stop_btn.setProperty("danger", True); self.stop_btn.hide(); self.stop_btn.clicked.connect(self.stop_scan.emit)
        row.addWidget(self.stop_btn)
        self.scan_card.layout_.addLayout(row)
        from PySide6.QtWidgets import QProgressBar
        self.progress = QProgressBar(); self.progress.setRange(0, 100); self.progress.setValue(0)
        self.scan_card.layout_.addWidget(self.progress)
        self.scan_meta = QLabel(""); self.scan_meta.setProperty("muted", True); self.scan_card.layout_.addWidget(self.scan_meta)
        root.addWidget(self.scan_card)

        quick = QHBoxLayout()
        b = QPushButton("+ Новая кампания"); b.setProperty("primary", True); b.clicked.connect(self.new_campaign.emit); quick.addWidget(b)
        b = QPushButton("Открыть все успешные"); b.clicked.connect(lambda: self.open_leads.emit("successful")); quick.addWidget(b)
        b = QPushButton("Открыть горячие"); b.clicked.connect(lambda: self.open_leads.emit("hot")); quick.addWidget(b)
        b = QPushButton("Последний скан"); b.clicked.connect(lambda: self.open_leads.emit("last_run")); quick.addWidget(b)
        quick.addStretch(); root.addLayout(quick)

        recent_card = Card(padding=0); recent_card.layout_.setSpacing(0)
        title_row = QHBoxLayout(); title_row.setContentsMargins(16, 14, 16, 10)
        t = QLabel("Последние успешные лиды"); t.setProperty("subheading", True); title_row.addWidget(t); title_row.addStretch()
        recent_card.layout_.addLayout(title_row)
        self.table = QTableWidget(0, 6); self.table.setHorizontalHeaderLabels(["Оценка", "Компания", "Ниша", "Город", "Телефон", "Статус"])
        self.table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows); self.table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.table.verticalHeader().hide(); self.table.verticalHeader().setDefaultSectionSize(42)
        hdr=self.table.horizontalHeader(); hdr.setSectionResizeMode(1, QHeaderView.ResizeMode.Stretch); hdr.setSectionResizeMode(0, QHeaderView.ResizeMode.ResizeToContents)
        hdr.setSectionResizeMode(2, QHeaderView.ResizeMode.ResizeToContents); hdr.setSectionResizeMode(3, QHeaderView.ResizeMode.ResizeToContents)
        hdr.setSectionResizeMode(4, QHeaderView.ResizeMode.Fixed); self.table.setColumnWidth(4, 150)
        hdr.setSectionResizeMode(5, QHeaderView.ResizeMode.Fixed); self.table.setColumnWidth(5, 170)
        self.table.setMinimumHeight(260); hdr.setMinimumSectionSize(90); hdr.setSectionResizeMode(1,QHeaderView.ResizeMode.Interactive); self.table.setColumnWidth(1,280)
        recent_card.layout_.addWidget(self.table)
        self.table.doubleClicked.connect(self._open_recent)
        root.addWidget(recent_card, 1)
        self.scan.progress.connect(self.on_scan_progress)

    def refresh(self):
        data = dashboard_payload()
        campaigns=campaigns_payload(); self.active_campaign=campaigns[0] if campaigns else None
        self.current_campaign.setText(('Кампания: '+str(self.active_campaign.get('name') or 'Без названия')) if self.active_campaign else 'Начните с ниши и региона')
        self.primary_action.setText('Создать кампанию' if not self.active_campaign else ('Разобрать компании' if data.get('successful') else 'Запустить поиск'))
        self._has_results=bool(data.get('successful')); self.primary_action.setEnabled(not self.scan.running)
        self.cards["new"].set_values(str(data.get("total", 0)), "в общей базе")
        self.cards["analyzed"].set_values(str(data.get("analyzed", 0)), "с доказательным аудитом")
        self.cards["hot"].set_values(str(data.get("hot", 0)), "высокая возможность")
        self.cards["demos"].set_values(str(data.get("demos", 0)), "локальные страницы")
        self.cards["ready"].set_values(str(data.get("ready", 0)), "можно готовить контакт")
        self.cards["replies"].set_values(str(data.get("replies", 0)), "получен ответ")
        self.cards["interested"].set_values(str(data.get("interested", 0)), "интерес и предложения")
        self.cards["sold"].set_values(str(data.get("sold", 0)), _fmt_money(data.get("revenue", 0)))
        rows = data.get("recent", [])
        self.table.setRowCount(len(rows))
        for r, lead in enumerate(rows):
            badge = ScoreBadge(int(lead.get("opportunity_score") or lead.get("rank_score") or 0)); self.table.setCellWidget(r, 0, badge)
            company_item = QTableWidgetItem(_display_name(lead)); company_item.setData(Qt.ItemDataRole.UserRole, int(lead.get("id") or 0)); self.table.setItem(r, 1, company_item)
            self.table.setItem(r, 2, QTableWidgetItem(str(lead.get("niche") or "—")))
            self.table.setItem(r, 3, QTableWidgetItem(str(lead.get("city") or "—")))
            self.table.setItem(r, 4, QTableWidgetItem(_first_json(lead, "phones_json") or "—"))
            chip = StatusChip(str(lead.get("status") or "NEW")); lid=int(lead.get("id") or 0); chip.changed.connect(lambda status,lid=lid:self._set_recent_status(lid,status)); self.table.setCellWidget(r, 5, chip)
        if self.scan.running:
            self.on_scan_progress(self.scan.last_progress)
        else:
            self.stop_btn.hide()
            self.scan_title.setText('Поиск не запущен')
            self.scan_status.setText('Облачный пул · доступность проверяется при запуске' if settings.pool_provider=='license_cloud' else ('Локальный пул готов' if settings.domain_pool_file.exists() else 'Пул будет подготовлен при запуске'))
            self.progress.hide(); self.scan_meta.setText('Результаты сохраняются локально. Источники — в разделе «Интеграции».')
            if settings.investor_demo:
                self.scan_status.setText('Демонстрационный набор · без внешнего поиска'); self.scan_meta.setText('Все компании и показатели в этом режиме вымышлены.')

    def _next_action(self):
        if not self.active_campaign:self.new_campaign.emit(); return
        if self._has_results:self.open_leads.emit('successful')
        elif self.active_campaign:
            host=self.window()
            if hasattr(host,'start_campaign'):host.start_campaign(self.active_campaign['id'],self.active_campaign.get('target_limit') or 1000)
        else:self.new_campaign.emit()

    def _refresh_greeting(self):
        text=_greeting()
        if self.greeting_label.text()!=text:
            self.greeting_label.setText(text)

    def _set_recent_status(self, lead_id: int, status: str):
        try:
            save_lead_crm(int(lead_id), status=normalize_status(status)); Toast(self,"Статус сохранён")
        except Exception as exc:
            Toast(self,str(exc),"error"); self.refresh()

    def _open_recent(self, *_):
        row = self.table.currentRow()
        item = self.table.item(row, 1) if row >= 0 else None
        if item and item.data(Qt.ItemDataRole.UserRole):
            LeadDialog(int(item.data(Qt.ItemDataRole.UserRole)), self).exec()

    def on_scan_progress(self, p: dict):
        if not p: return
        self.progress.show()
        phase = p.get("phase") or "scan_sites"
        names = {
            "commoncrawl_prepare": "Подготавливаем пул доменов",
            "commoncrawl_priority": "Отбираем перспективные домены",
            "commoncrawl_done": "Пул доменов готов",
            "pool_cache_fallback": "Используем локальный пул доменов",
            "cloud_pool": "Получаем защищённую порцию доменов",
            "browser_check": "Проверяем Chromium",
            "browser_install": "Устанавливаем Chromium",
            "scan_sites": "Сканируем сайты",
            "stopping": "Останавливаем скан",
            "complete": "Скан завершён",
            "cancelled": "Скан остановлен",
            "error": "Ошибка сканирования",
        }
        names.update(discovery='Ищем компании',enrichment='Собираем сведения',audit='Проверяем факты',scoring='Оцениваем приоритет')
        self.scan_title.setText(names.get(phase, 'Обрабатываем компании'))
        requested = int(p.get("requested") or 0); done = int(p.get("done") or 0)
        if requested > 0 and phase in {"scan_sites", "stopping", "complete", "cancelled"}:
            pct = min(100, int(done * 100 / requested)); self.progress.setValue(pct)
            self.scan_status.setText(f"{done:,} / {requested:,} сайтов · {pct}%")
            self.scan_meta.setText(f"Успешно: {int(p.get('ok') or 0):,} · Ошибок: {int(p.get('failed') or 0):,} · Горячих: {int(p.get('strong') or 0):,}")
        else:
            found = int(p.get("pool_found") or 0); target = int(p.get("pool_target") or 0)
            pct = min(100, int(found * 100 / target)) if target else 0; self.progress.setValue(pct)
            self.scan_status.setText(f"Пул: {found:,} / {target:,}" if target else "Подготовка...")
            self.scan_meta.setText(str(p.get("pool_warning") or p.get("last_domain") or ""))
        self.stop_btn.setVisible(bool(p.get("active", self.scan.running)))


class CampaignWizard(QDialog):
    created = Signal(int, int)
    updated = Signal(int)

    def __init__(self, parent=None, campaign: dict[str, Any] | None = None):
        super().__init__(parent)
        self.campaign = dict(campaign or {})
        self.editing = bool(self.campaign.get("id"))
        self.setWindowTitle("Редактирование кампании" if self.editing else "Новая кампания")
        fit_window_to_screen(self, 800, 680, center=True); self.setModal(True)
        root = QVBoxLayout(self); root.setContentsMargins(24, 22, 24, 22)
        self.step_label = QLabel("Шаг 1 из 4"); self.step_label.setProperty("muted", True)
        self.title = QLabel("Что ищем?"); self.title.setProperty("heading", True)
        root.addWidget(self.step_label); root.addWidget(self.title)
        self.stack = QStackedWidget(); root.addWidget(self.stack, 1)

        p1 = QWidget(); f1 = QFormLayout(p1); f1.setVerticalSpacing(14)
        self.name = QLineEdit(); self.name.setPlaceholderText("Например: Строительные компании Краснодара")
        self.niche = QComboBox(); self.niche.setEditable(True); self.niche.addItems(["", "Строительство", "Медицина", "Недвижимость", "Производство", "Автосервис", "Юристы", "Мебель", "Гостиницы", "Логистика", "Красота", "Образование"])
        self.goal=QLineEdit(); self.goal.setPlaceholderText("Опционально: зачем ищем эти компании")
        self.offer=QLineEdit(); self.offer.setPlaceholderText("Опционально: какое предложение будем готовить")
        folder_wrap=QWidget(); folder_lay=QHBoxLayout(folder_wrap); folder_lay.setContentsMargins(0,0,0,0); folder_lay.setSpacing(8)
        self.output_dir=QLineEdit(); self.output_dir.setPlaceholderText(r"Например: C:\Results\Строительные компании Краснодара")
        browse=QPushButton("Выбрать…"); browse.clicked.connect(self.choose_output_dir); folder_lay.addWidget(self.output_dir,1); folder_lay.addWidget(browse)
        storage_note=QLabel("Обязательно. В этой папке Sitecta будет хранить campaign.json, выгрузки, демо, логи и скриншоты ПК/телефона."); storage_note.setWordWrap(True); storage_note.setProperty("muted",True)
        f1.addRow("Название кампании *", self.name); f1.addRow("Папка результатов *",folder_wrap); f1.addRow("",storage_note)
        f1.addRow("Ниша", self.niche); f1.addRow("Цель",self.goal); f1.addRow("Предложение",self.offer); self.stack.addWidget(p1)

        p2 = QWidget(); f2 = QFormLayout(p2); f2.setVerticalSpacing(14)
        self.city = QLineEdit(); self.city.setPlaceholderText("Пусто = без ограничения по городу")
        self.region = QLineEdit(); self.region.setPlaceholderText("Опционально")
        self.market = QComboBox(); self.market.addItems(["Россия", "СНГ", "Международный", "Все рынки", "Свои зоны"]); self.market.setCurrentText("Россия")
        self.tlds = QLineEdit(); self.tlds.setText("ru, рф, su"); self.tlds.setPlaceholderText("ru, kz, com — через запятую")
        def sync_market(value):
            presets={
                "Россия":"ru, рф, su",
                "СНГ":"ru, рф, su, kz, by, uz, kg, am",
                "Международный":"com, net, org",
                "Все рынки":"ru, рф, su, kz, by, uz, kg, am, com, net, org",
            }
            if value in presets: self.tlds.setText(presets[value])
            self.tlds.setEnabled(value == "Свои зоны")
        self._sync_market=sync_market
        self.market.currentTextChanged.connect(sync_market); sync_market(self.market.currentText())
        phone_note=QLabel("Рынок используется не только для доменов: Sitecta проверяет телефонные коды и отбрасывает номера, невозможные для выбранного рынка."); phone_note.setWordWrap(True); phone_note.setProperty("muted",True)
        f2.addRow("Рынок", self.market); f2.addRow("Доменные зоны", self.tlds); f2.addRow("",phone_note); f2.addRow("Город", self.city); f2.addRow("Регион", self.region); self.stack.addWidget(p2)

        p3 = QWidget(); f3 = QFormLayout(p3); f3.setVerticalSpacing(14)
        self.phone = ToggleSwitch(True); self.email = ToggleSwitch(False); self.messenger = ToggleSwitch(False)
        self.strict_niche = ToggleSwitch(True)
        self.need = QSpinBox(); self.need.setRange(0,100); self.need.setValue(60)
        self.money = QSpinBox(); self.money.setRange(0,100); self.money.setValue(45)
        self.contact = QSpinBox(); self.contact.setRange(0,100); self.contact.setValue(60)
        f3.addRow("Строго по выбранной нише", self.strict_niche)
        f3.addRow("Телефон обязателен", self.phone); f3.addRow("Электронная почта обязательна", self.email); f3.addRow("Мессенджер обязателен", self.messenger)
        f3.addRow("Оценка потребности от", self.need); f3.addRow("Оценка бюджета от", self.money); f3.addRow("Оценка контактов от", self.contact); self.stack.addWidget(p3)

        p4 = QWidget(); f4 = QFormLayout(p4); f4.setVerticalSpacing(14)
        self.amount = QComboBox(); self.amount.setEditable(True); self.amount.addItems(["1000","5000","10000"]); self.amount.setCurrentText("5000")
        self.mode = QComboBox(); self.mode.addItems(["Обычный", "Быстрый", "Глубокий"])
        self.source_domains=QCheckBox("База доменов"); self.source_domains.setChecked(True); self.source_dgis=QCheckBox("2ГИС (если настроен ключ)"); self.source_yandex=QCheckBox("Яндекс (если настроен ключ)")
        source_box=QWidget(); source_lay=QVBoxLayout(source_box); source_lay.setContentsMargins(0,0,0,0); source_lay.addWidget(self.source_domains); source_lay.addWidget(self.source_dgis); source_lay.addWidget(self.source_yandex)
        f4.addRow("Сколько компаний проверить", self.amount); f4.addRow("Режим", self.mode); f4.addRow("Источники *",source_box); self.stack.addWidget(p4)
        self.launch_summary=QLabel(); self.launch_summary.setWordWrap(True); self.launch_summary.setProperty('muted',True); f4.addRow('Перед запуском',self.launch_summary)

        nav = QHBoxLayout(); self.back = QPushButton("Назад"); self.next = QPushButton("Далее"); self.next.setProperty("primary", True)
        self.back.clicked.connect(self.prev); self.next.clicked.connect(self.advance); nav.addWidget(self.back); nav.addStretch(); nav.addWidget(self.next); root.addLayout(nav)
        self._load_existing(); self._sync()
        if settings.investor_demo:
            self.output_dir.setText(str(settings.concepts_dir/'campaigns')); self.output_dir.setReadOnly(True); browse.setEnabled(False)
            self.source_domains.setText('Демонстрационный набор'); self.source_domains.setChecked(True); self.source_domains.setEnabled(False)
            self.source_dgis.setEnabled(False); self.source_yandex.setEnabled(False); self.market.setCurrentText('Свои зоны'); self.tlds.setText('invalid')
            self.amount.setCurrentText('12'); self.phone.setChecked(False); self.need.setValue(0); self.money.setValue(0); self.contact.setValue(0)

    def choose_output_dir(self):
        if settings.investor_demo:return
        base=self.output_dir.text().strip() or str(settings.root)
        path=QFileDialog.getExistingDirectory(self,"Куда сохранять результаты кампании",base)
        if path: self.output_dir.setText(str(Path(path).resolve()))

    def showEvent(self,event):
        super().showEvent(event); fit_window_to_screen(self,center=True)

    def _load_existing(self):
        if not self.editing: return
        f=dict(self.campaign.get("filters") or {})
        self.name.setText(str(self.campaign.get("name") or ""))
        self.output_dir.setText(str(self.campaign.get("output_dir") or f.get("output_dir") or ""))
        self.niche.setCurrentText(str((f.get("niches") or [""])[0] or "")); self.city.setText(str((f.get("cities") or [""])[0] or "")); self.region.setText(str((f.get("regions") or [""])[0] or ""))
        market=str(f.get("market") or "").strip()
        if not market:
            t={str(x).lower().lstrip('.') for x in (f.get("tlds") or [])}
            market="Россия" if t and t.issubset({"ru","рф","su"}) else "Свои зоны"
        if self.market.findText(market)>=0: self.market.setCurrentText(market)
        tlds=f.get("tlds") or []; self.tlds.setText(", ".join(str(x).lstrip('.') for x in tlds)); self.tlds.setEnabled(market=="Свои зоны")
        self.goal.setText(str(f.get("goal") or self.campaign.get("goal") or "")); self.offer.setText(str(f.get("offer") or self.campaign.get("offer") or ""))
        self.strict_niche.setChecked(bool(f.get("strict_niche",True))); self.phone.setChecked(bool(f.get("has_phone",True))); self.email.setChecked(f.get("has_email") is True); self.messenger.setChecked(f.get("has_messenger") is True)
        self.need.setValue(int(f.get("min_need_score",60) or 0)); self.money.setValue(int(f.get("min_money_score",45) or 0)); self.contact.setValue(int(f.get("min_contact_score",60) or 0))
        self.amount.setCurrentText(str(int(self.campaign.get("target_limit") or 5000)))
        mode=str(f.get("scan_mode") or "Обычный"); self.mode.setCurrentText(mode if self.mode.findText(mode)>=0 else "Обычный")
        sources=set(f.get("sources") or ["domain"]); self.source_domains.setChecked("domain" in sources); self.source_dgis.setChecked("2gis" in sources); self.source_yandex.setChecked("yandex" in sources)

    def _sync(self):
        i = self.stack.currentIndex(); self.step_label.setText(f"Шаг {i+1} из 4")
        titles = ["Что ищем и куда сохраняем?", "Где?", "Фильтры качества", "Объём и источники"]
        self.title.setText(titles[i]); self.back.setEnabled(i>0)
        self.next.setText(("Сохранить изменения" if self.editing else "Создать и запустить") if i==3 else ['Настроить географию','Настроить фильтры','Выбрать источники'][i])
        if i==3:self.launch_summary.setText(f"{self.name.text()} · {self.niche.currentText() or 'Все ниши'} · {self.city.text() or self.market.currentText()}\nЗоны: {self.tlds.text()}. Проверки: доступность, HTTPS, мобильная вёрстка, контакты и путь до обращения. Защита от повторов включена.")

    def prev(self):
        self.stack.setCurrentIndex(max(0, self.stack.currentIndex()-1)); self._sync()

    def _validate_step(self, i: int) -> bool:
        if i == 0:
            if not self.name.text().strip(): QMessageBox.warning(self,"Кампания","Укажите название кампании."); self.name.setFocus(); return False
            raw=self.output_dir.text().strip()
            if not raw: QMessageBox.warning(self,"Кампания","Выберите обязательную папку для результатов кампании."); self.output_dir.setFocus(); return False
            try:
                path=Path(raw).expanduser(); path.mkdir(parents=True,exist_ok=True)
                test=path/".sitecta_write_test"; test.write_text("ok",encoding="utf-8"); test.unlink(missing_ok=True); self.output_dir.setText(str(path.resolve()))
            except Exception as exc:
                QMessageBox.critical(self,"Кампания",f"В выбранную папку нельзя записывать данные:\n{exc}"); return False
        if i == 3 and not any((self.source_domains.isChecked(),self.source_dgis.isChecked(),self.source_yandex.isChecked())):
            QMessageBox.warning(self,"Кампания","Выберите хотя бы один источник."); return False
        return True

    def advance(self):
        i = self.stack.currentIndex()
        if not self._validate_step(i): return
        if i < 3:
            self.stack.setCurrentIndex(i+1); self._sync(); return
        try: amount = max(1, int(self.amount.currentText().strip()))
        except Exception:
            QMessageBox.warning(self,"Кампания","Количество компаний должно быть целым числом."); return
        niche = self.niche.currentText().strip(); city = self.city.text().strip(); name=self.name.text().strip()
        filters = {
            "niches": [niche] if niche else [], "cities": [city] if city else [],
            "market": self.market.currentText(), "tlds": [x.strip().lstrip(".") for x in self.tlds.text().split(",") if x.strip()],
            "regions": [self.region.text().strip()] if self.region.text().strip() else [],
            "strict_niche": self.strict_niche.isChecked(), "min_niche_confidence": 40,
            "min_lead_score": 0, "min_need_score": self.need.value(), "min_money_score": self.money.value(),
            "min_contact_score": self.contact.value(), "min_alive_score": 0,
            "has_phone": self.phone.isChecked(), "has_email": True if self.email.isChecked() else None,
            "has_messenger": True if self.messenger.isChecked() else None, "statuses": [],
            "goal": self.goal.text().strip(), "offer": self.offer.text().strip(), "scan_mode": self.mode.currentText(),
            "output_dir": self.output_dir.text().strip(),
            "sources": [src for src,enabled in (("domain",self.source_domains.isChecked()),("2gis",self.source_dgis.isChecked()),("yandex",self.source_yandex.isChecked())) if enabled],
        }
        try:
            if self.editing:
                cid=int(self.campaign["id"]); update_campaign_from_ui(cid,name,filters,amount); self.updated.emit(cid)
            else:
                cid = create_campaign_from_ui(name, filters, amount); self.created.emit(cid, amount)
        except Exception as exc:
            QMessageBox.critical(self, "Кампания", str(exc)); return
        self.accept()


class CampaignsScreen(Screen):
    run_campaign = Signal(int, int)
    open_campaign = Signal(int, str)

    def __init__(self, parent=None):
        super().__init__(parent)
        root = QVBoxLayout(self); root.setContentsMargins(28,24,28,28); root.setSpacing(14)
        row = QHBoxLayout(); h = QLabel("Кампании"); h.setProperty("heading", True); row.addWidget(h); row.addStretch()
        self.new_btn = QPushButton("+ Новая кампания"); self.new_btn.setProperty("primary", True); self.new_btn.clicked.connect(self.open_wizard); row.addWidget(self.new_btn); root.addLayout(row)
        sub = QLabel("Каждая кампания хранит свои фильтры, объём и найденные лиды."); sub.setProperty("muted", True); root.addWidget(sub)
        self.scroll = QScrollArea(); self.scroll.setWidgetResizable(True); self.scroll.setFrameShape(QFrame.Shape.NoFrame)
        self.content = QWidget(); self.grid = QGridLayout(self.content); self.grid.setContentsMargins(0,4,0,4); self.grid.setSpacing(12); self.grid.setAlignment(Qt.AlignmentFlag.AlignTop); self.scroll.setWidget(self.content); root.addWidget(self.scroll, 1)

    def open_wizard(self):
        w = CampaignWizard(self); w.created.connect(lambda cid, amount: (self.run_campaign.emit(cid, amount), self.refresh())); w.exec()

    def edit_campaign(self, campaign_id: int):
        payload=campaign_payload(int(campaign_id))
        if not payload: Toast(self,"Кампания не найдена","error"); return
        w=CampaignWizard(self,payload); w.updated.connect(lambda _cid:self.refresh()); w.exec()

    def delete_campaign(self, campaign_id: int, name: str):
        answer=QMessageBox.question(self,"Удалить кампанию",f"Удалить кампанию «{name}»?\n\nГлобальная база лидов не удалится. Будут удалены только сама кампания, её связи и история выборки.")
        if answer!=QMessageBox.StandardButton.Yes:return
        try: delete_campaign_from_ui(int(campaign_id)); Toast(self,"Кампания удалена"); self.refresh()
        except Exception as exc: Toast(self,str(exc),"error")

    def refresh(self):
        while self.grid.count():
            item=self.grid.takeAt(0); w=item.widget();
            if w: w.deleteLater()
        rows = campaigns_payload()
        if not rows:
            empty = EmptyState("Пока нет кампаний", "Создайте первую кампанию — Sitecta будет хранить её фильтры и результаты отдельно.", "Создать кампанию")
            empty.action.connect(self.open_wizard); self.grid.addWidget(empty,0,0,1,2); return
        for i, c in enumerate(rows):
            card = Card(padding=16)
            card.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Maximum)
            card.setMaximumHeight(260)
            title = QLabel(str(c.get("name") or f"Кампания #{c['id']}")); title.setProperty("subheading", True); card.layout_.addWidget(title)
            filters = c.get("filters") or {}; bits=[]
            if filters.get("niches"): bits.append(", ".join(filters["niches"]))
            if filters.get("cities"): bits.append(", ".join(filters["cities"]))
            if filters.get("tlds"): bits.append("зоны: " + ", ".join("." + str(x).lstrip(".") for x in filters["tlds"]))
            meta = QLabel(" · ".join(bits) or "Без ограничений"); meta.setProperty("muted", True); card.layout_.addWidget(meta)
            counts = QLabel(f"{int(c.get('lead_count') or 0):,} подходящих всего · {int(c.get('hot_count') or 0):,} горячих · цель проверки {int(c.get('target_limit') or 0):,}")
            card.layout_.addWidget(counts)
            if c.get("latest_run_id") is not None:
                last = QLabel(f"Последний запуск: {int(c.get('last_matched_count') or 0):,} подошли · {int(c.get('last_rejected_count') or 0):,} отбракованы")
                last.setProperty("muted", True); card.layout_.addWidget(last)
            output=str(c.get("output_dir") or (filters.get("output_dir") if isinstance(filters,dict) else "") or "")
            if output:
                loc=QLabel("Сохранение: "+output); loc.setProperty("dim",True); loc.setToolTip(output); card.layout_.addWidget(loc)
            r = QHBoxLayout()
            open_btn=QPushButton("Открыть результаты"); open_btn.clicked.connect(lambda _=False, cid=int(c['id']): self.open_campaign.emit(cid, "successful")); r.addWidget(open_btn)
            audit_btn=QPushButton("Проверка алгоритма"); audit_btn.setProperty("ghost", True); audit_btn.clicked.connect(lambda _=False, cid=int(c['id']): self.open_campaign.emit(cid, "all")); r.addWidget(audit_btn)
            edit=QPushButton("Изменить"); edit.setProperty("ghost",True); edit.clicked.connect(lambda _=False,cid=int(c['id']):self.edit_campaign(cid)); r.addWidget(edit)
            delete=QPushButton("Удалить"); delete.setProperty("danger",True); delete.clicked.connect(lambda _=False,cid=int(c['id']),name=str(c.get('name') or f"#{c['id']}"):self.delete_campaign(cid,name)); r.addWidget(delete)
            r.addStretch()
            run=QPushButton("Запустить"); run.setProperty("primary", True); run.clicked.connect(lambda _=False, cid=int(c['id']), amt=int(c.get('target_limit') or 5000): self.run_campaign.emit(cid, amt)); r.addWidget(run); card.layout_.addLayout(r)
            self.grid.addWidget(card, i//2, i%2)


class LeadDialog(QDialog):
    lead_updated = Signal()

    def __init__(self, lead_id: int, parent=None):
        super().__init__(parent)
        self.lead_id = int(lead_id); self.data = lead_details(lead_id) or {}; self.growth = growth_details(lead_id)
        self.setWindowTitle(_display_name(self.data)); fit_window_to_screen(self, 1280, 840, center=True); self.setModal(True)
        root = QVBoxLayout(self); root.setContentsMargins(20,18,20,18)
        top = QHBoxLayout(); titlebox=QVBoxLayout(); t=QLabel(_display_name(self.data)); t.setProperty("heading",True); titlebox.addWidget(t)
        d=QLabel(str(self.data.get("domain") or "")); d.setProperty("muted",True); titlebox.addWidget(d); top.addLayout(titlebox); top.addStretch(); top.addWidget(ScoreBadge(int(self.data.get("opportunity_score") or self.data.get("rank_score") or 0))); root.addLayout(top)
        split=QSplitter(); root.addWidget(split,1)
        left=QWidget(); ll=QVBoxLayout(left); self.tabs=QTabWidget(); ll.addWidget(self.tabs); split.addWidget(left)
        self.tabs.addTab(self._audit_tab(), "Аудит")
        self.tabs.addTab(self._screenshots_tab(), "Скриншоты")
        self.tabs.addTab(self._list_tab(self.growth.get("gaps", []), "title", "evidence"), "Точки роста")
        self.tabs.addTab(self._list_tab(self.growth.get("recommendations", []), "title", "action"), "Рекомендации")
        self.tabs.addTab(self._demo_tab(), "Демо")
        self.tabs.addTab(self._outreach_tab(), "Сообщения")
        self.tabs.addTab(self._notes_tab(), "Заметки")
        self.tabs.addTab(self._timeline_tab(), "История")

        right_scroll=QScrollArea(); right_scroll.setWidgetResizable(True); right_scroll.setFrameShape(QFrame.Shape.NoFrame); right=QWidget(); rr=QVBoxLayout(right); rr.setSpacing(12)
        scores=Card(); grid=QGridLayout(); opportunity=self.growth.get("score", {})
        score_items=[("Активность бизнеса","business_activity"),("Разрыв конверсии","conversion_gap"),("Доступность контакта","reachability"),("Потенциал демо","demo_potential"),("Коммерческий потенциал","commercial_potential"),("Уверенность","confidence")]
        for i,(lab,key) in enumerate(score_items):
            box=QVBoxLayout(); l=QLabel(lab); l.setWordWrap(True); l.setProperty("muted",True); v=QLabel(str(int(opportunity.get(key) or 0)) if opportunity else '—'); v.setStyleSheet("font-size:22px;font-weight:700;"); box.addWidget(l); box.addWidget(v); grid.addLayout(box,i//2,i%2)
        scores.layout_.addLayout(grid); rr.addWidget(scores)
        contact=Card(); contact.layout_.addWidget(QLabel("Контакты"))
        for label, value in [("Источник",str(self.data.get("source_summary") or "")),("Сайт","Есть" if str(self.data.get("website_status") or "has_website")=="has_website" else "Нет"),("Телефон", _first_json(self.data,"phones_json")),("Эл. почта",_first_json(self.data,"emails_json")),("Telegram",_first_json(self.data,"telegram_json")),("MAX",_first_json(self.data,"max_json"))]:
            row=QHBoxLayout(); row.addWidget(QLabel(label)); val=QLabel(value or "—"); val.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse); row.addWidget(val,1)
            if value and label not in {"Источник","Сайт"}:
                b=QPushButton("Копировать"); b.setProperty("ghost",True); b.clicked.connect(lambda _=False,x=value: (copy_to_clipboard(x), Toast(self,"Скопировано"))); row.addWidget(b)
            contact.layout_.addLayout(row)
        site=QPushButton("Открыть сайт"); site.setEnabled(bool(self.data.get("final_url"))); site.clicked.connect(self.open_site); contact.layout_.addWidget(site); rr.addWidget(contact)
        why=Card(); why.layout_.addWidget(QLabel("Почему Sitecta выбрал компанию"));
        reasons=self.data.get("reasons") or []
        if not reasons:
            reasons=["Сайт успешно проанализирован. Сверьте оценки с исходным сайтом вручную."]
        for x in reasons[:10]:
            l=QLabel("✓  "+str(x)); l.setWordWrap(True); l.setProperty("muted",True); why.layout_.addWidget(l)
        rr.addWidget(why)
        crm=Card(); crm.layout_.addWidget(QLabel("Работа с лидом")); form=QFormLayout()
        self.status=QComboBox();
        for k,v in STATUS_LABELS.items(): self.status.addItem(v,k)
        idx=self.status.findData(normalize_status(str(self.data.get("status") or "NEW"))); self.status.setCurrentIndex(max(0,idx))
        self.assigned=QComboBox(); self.assigned.addItem("Не назначен","")
        for m in team_members(): self.assigned.addItem(str(m.get("display_name") or m.get("user_id")),str(m.get("user_id")))
        ai=self.assigned.findData(str(self.data.get("assigned_to") or "")); self.assigned.setCurrentIndex(max(0,ai))
        self.reminder_enabled=QCheckBox("Назначить следующий контакт")
        self.next_contact=QDateTimeEdit(); self.next_contact.setCalendarPopup(True); self.next_contact.setDisplayFormat("dd.MM.yyyy HH:mm")
        existing_next=str(self.data.get("next_contact_at") or "")
        parsed_next=QDateTime.fromString(existing_next, Qt.DateFormat.ISODate) if existing_next else QDateTime()
        self.next_contact.setDateTime(parsed_next if parsed_next.isValid() else QDateTime.currentDateTime().addDays(1))
        self.reminder_enabled.setChecked(bool(existing_next)); self.next_contact.setEnabled(bool(existing_next)); self.reminder_enabled.toggled.connect(self.next_contact.setEnabled)
        self.deal=QDoubleSpinBox(); self.deal.setRange(0,1000000000); self.deal.setSuffix(" ₽"); self.deal.setValue(float(self.data.get("deal_amount") or 0))
        self.note=QTextEdit(); self.note.setPlaceholderText("Заметка по клиенту"); self.note.setPlainText(str(self.data.get("note") or "")); self.note.setMaximumHeight(100)
        form.addRow("Статус",self.status); form.addRow("Ответственный",self.assigned); form.addRow("Напоминание",self.reminder_enabled); form.addRow("Следующий контакт",self.next_contact); form.addRow("Сумма сделки",self.deal); form.addRow("Заметка",self.note); crm.layout_.addLayout(form)
        save=QPushButton("Сохранить изменения"); save.setProperty("primary",True); save.clicked.connect(self.save_crm); crm.layout_.addWidget(save); rr.addWidget(crm)
        actions=Card(); actions.layout_.addWidget(QLabel("Быстрые действия")); ar=QGridLayout()
        for i,(text,fn) in enumerate([("Скрипт звонка",self.call_script),("Сообщение",self.message_text),("Письмо",self.email_text),("Создать редизайн",self.create_concept),("До / После",self.make_comparison)]):
            b=QPushButton(text); b.clicked.connect(fn); ar.addWidget(b,i//2,i%2)
        actions.layout_.addLayout(ar); rr.addWidget(actions); rr.addStretch(); right_scroll.setWidget(right); split.addWidget(right_scroll); split.setSizes([620,480])

    def showEvent(self,event):
        super().showEvent(event); fit_window_to_screen(self,center=True)

    def _image_tab(self,path):
        w=QWidget(); l=QVBoxLayout(w); label=QLabel(); label.setAlignment(Qt.AlignmentFlag.AlignCenter); label.setMinimumSize(400,360)
        p=Path(str(path)) if path else None
        if p and p.exists():
            pm=QPixmap(str(p)); label.setPixmap(pm.scaled(650,520,Qt.AspectRatioMode.KeepAspectRatio,Qt.TransformationMode.SmoothTransformation))
        else:
            label.setText("Изображение пока не создано"); label.setProperty("muted",True)
        l.addWidget(label,1); return w

    def _set_preview(self, label: QLabel, path: str | None, *, mobile: bool = False):
        p=Path(str(path)) if path else None
        if p and p.exists():
            pm=QPixmap(str(p)); target=QSize(300 if mobile else 520, 520)
            label.setPixmap(pm.scaled(target,Qt.AspectRatioMode.KeepAspectRatio,Qt.TransformationMode.SmoothTransformation)); label.setText("")
            label.setToolTip(str(p))
        else:
            label.setPixmap(QPixmap()); label.setText("Скриншот пока не создан"); label.setProperty("muted",True)

    def _screenshots_tab(self):
        w=QWidget(); lay=QVBoxLayout(w); lay.setSpacing(10)
        warning=QLabel("Sitecta ждёт DOM, шрифты, видимые изображения и стабилизацию макета перед снимком. Но сайты с защитой от автоматизации, бесконечными виджетами или очень поздней lazy-загрузкой всё равно иногда могут попасть на скриншот не полностью.")
        warning.setWordWrap(True); warning.setStyleSheet(f"color:{COLORS['warning']};padding:10px;border:1px solid {COLORS['warning']};border-radius:8px;"); lay.addWidget(warning)
        row=QHBoxLayout(); row.setSpacing(12)
        desktop_card=Card(padding=10); dt=QLabel("ПК · 1440×1000"); dt.setProperty("subheading",True); desktop_card.layout_.addWidget(dt); self.desktop_preview=QLabel(); self.desktop_preview.setAlignment(Qt.AlignmentFlag.AlignCenter); self.desktop_preview.setMinimumSize(360,320); desktop_card.layout_.addWidget(self.desktop_preview,1); row.addWidget(desktop_card,3)
        mobile_card=Card(padding=10); mt=QLabel("Телефон · 390×844"); mt.setProperty("subheading",True); mobile_card.layout_.addWidget(mt); self.mobile_preview=QLabel(); self.mobile_preview.setAlignment(Qt.AlignmentFlag.AlignCenter); self.mobile_preview.setMinimumSize(220,320); mobile_card.layout_.addWidget(self.mobile_preview,1); row.addWidget(mobile_card,2)
        lay.addLayout(row,1)
        self._set_preview(self.desktop_preview,self.data.get("desktop_screenshot_path")); self._set_preview(self.mobile_preview,self.data.get("mobile_screenshot_path"),mobile=True)
        self.screenshot_status=QLabel(""); self.screenshot_status.setProperty("muted",True); lay.addWidget(self.screenshot_status)
        btn=QPushButton("Переснять ПК + телефон"); btn.setProperty("primary",True); btn.clicked.connect(self.recapture_screenshots); lay.addWidget(btn,0,Qt.AlignmentFlag.AlignLeft)
        scroll=QScrollArea(); scroll.setWidgetResizable(True); scroll.setFrameShape(QFrame.Shape.NoFrame); scroll.setWidget(w)
        return scroll

    def recapture_screenshots(self):
        self.screenshot_status.setText("Открываем сайт и ждём стабилизации страницы…")
        def done(result):
            self.data=lead_details(self.lead_id) or self.data
            self._set_preview(self.desktop_preview,result.get("desktop")); self._set_preview(self.mobile_preview,result.get("mobile"),mobile=True)
            stable=bool(result.get("stable")); self.screenshot_status.setText("✓ Оба макета стабилизировались перед снимком." if stable else "⚠ Скриншоты созданы, но страница продолжала менять макет. Перед отправкой клиенту проверьте их вручную.")
            Toast(self,"Скриншоты обновлены" if stable else "Скриншоты созданы с предупреждением","success" if stable else "warning")
        run_async(capture_screenshots,self.lead_id,on_result=done,on_error=lambda e:(self.screenshot_status.setText(e),Toast(self,e,"error")))

    def _list_tab(self, rows, title_key, detail_key):
        w=QScrollArea(); w.setWidgetResizable(True); w.setFrameShape(QFrame.Shape.NoFrame); body=QWidget(); lay=QVBoxLayout(body); lay.setSpacing(10)
        if not rows: lay.addWidget(EmptyState("Пока нет данных", "Запустите доказательный аудит лида."))
        for row in rows:
            card=Card(); title=QLabel(str(row.get(title_key) or "Наблюдение")); title.setProperty("subheading",True); card.layout_.addWidget(title)
            detail=QLabel(str(row.get(detail_key) or "")); detail.setTextFormat(Qt.TextFormat.PlainText); detail.setWordWrap(True); detail.setProperty("muted",True); card.layout_.addWidget(detail)
            if row.get('impact') or row.get('rationale'):
                impact=QLabel('Почему важно: '+str(row.get('impact') or row.get('rationale'))); impact.setWordWrap(True); impact.setTextFormat(Qt.TextFormat.PlainText); card.layout_.addWidget(impact)
            lay.addWidget(card)
        lay.addStretch(); w.setWidget(body); return w

    def _audit_tab(self):
        w=QWidget(); lay=QVBoxLayout(w); rows=self.growth.get("findings", [])
        info=QLabel('Наблюдения получены при проверке. Оценка и рекомендации — интерпретация этих фактов.'); info.setWordWrap(True); info.setProperty("muted",True); lay.addWidget(info)
        score=self.growth.get("score", {})
        if score:
            total=QLabel(f"Оценка возможности: {int(score.get('total') or 0)} из 100"); total.setProperty("subheading",True); lay.addWidget(total)
            try: explanations=json.loads(score.get("explanation_json") or "[]")
            except Exception: explanations=[]
            for text in explanations:
                why=QLabel("• "+str(text)); why.setWordWrap(True); why.setProperty("muted",True); lay.addWidget(why)
        if rows:
            for row in rows:
                card=Card(padding=12); title=QLabel(str(row.get('title') or 'Наблюдение')); title.setWordWrap(True); title.setProperty('subheading',True); title.setTextFormat(Qt.TextFormat.PlainText); card.layout_.addWidget(title)
                severity={'critical':'Критично','high':'Важно','medium':'Требует проверки','low':'Небольшое влияние','info':'Информация'}.get(str(row.get('severity')),'Наблюдение')
                observed=self.data.get('scanned_at')
                calculated=row.get('created_at') or self.growth.get('audit',{}).get('finished_at')
                values=[('Факт',row.get('evidence')),('Источник',row.get('source_url') or 'Источник не сохранён'),('Данные получены',str(observed)+' UTC' if observed else 'Дата не сохранена'),('Аудит рассчитан',str(calculated)+' UTC' if calculated else 'Дата не сохранена'),('Уверенность',f"{float(row.get('confidence') or 0):.0%} · {severity}")]
                for label,value in values:
                    item=QLabel(f'{label}: {value}'); item.setWordWrap(True); item.setTextFormat(Qt.TextFormat.PlainText); item.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse); item.setProperty('muted',True); card.layout_.addWidget(item)
                lay.addWidget(card)
        else: lay.addWidget(EmptyState("Аудит ещё не запущен", "Проверьте сайт, контакты, доверие и путь до заявки."))
        for source in self.growth.get('sources',[]):
            item=QLabel(f"Источник компании: {source.get('provider')} · запись {source.get('provider_id') or 'без номера'}\nПолучено: {source.get('verified_at') or source.get('discovered_at') or 'Дата не сохранена'} UTC\n{source.get('source_url') or 'Ссылка не сохранена'}"); item.setWordWrap(True); item.setTextFormat(Qt.TextFormat.PlainText); item.setProperty('muted',True); lay.addWidget(item)
        b=QPushButton("Запустить аудит"); b.setProperty("primary",True); b.clicked.connect(self.run_growth_audit); lay.addWidget(b); lay.addStretch()
        scroll=QScrollArea(); scroll.setWidgetResizable(True); scroll.setWidget(w); return scroll

    def _demo_tab(self):
        from .demo_preview import DemoPreview
        w=QWidget(); lay=QVBoxLayout(w); self.demo_preview=DemoPreview(); artifacts=self.growth.get('demos',[])
        self.demo_preview.set_artifact(artifacts[0] if artifacts else {}); lay.addWidget(self.demo_preview,1)
        self.demo_button=QPushButton('Создать новую версию' if artifacts else 'Создать локальное демо и ZIP'); self.demo_button.setProperty('primary',True); self.demo_button.clicked.connect(self.create_concept); lay.addWidget(self.demo_button); return w

    def _outreach_tab(self):
        w=QWidget(); lay=QVBoxLayout(w); box=QTextEdit(); box.setReadOnly(True); drafts=self.growth.get("outreach", []); box.setPlainText("\n\n———\n\n".join(str(x.get("body") or "") for x in drafts) if drafts else "Черновики ещё не подготовлены."); lay.addWidget(box,1); row=QHBoxLayout()
        for label,channel in [("Telegram","telegram"),("MAX","max"),("Эл. почта","email")]:
            b=QPushButton(label); b.clicked.connect(lambda _=False,c=channel:self.make_outreach(c)); row.addWidget(b)
        lay.addLayout(row); return w

    def _notes_tab(self):
        w=QWidget(); lay=QVBoxLayout(w); history=QTextEdit(); history.setReadOnly(True); history.setPlainText("\n\n".join(str(x.get("body") or "") for x in self.growth.get("notes", [])) or "Заметок пока нет."); lay.addWidget(history,1); self.growth_note=QTextEdit(); self.growth_note.setPlaceholderText("Добавить заметку к лиду"); self.growth_note.setMaximumHeight(90); lay.addWidget(self.growth_note); b=QPushButton("Сохранить заметку"); b.clicked.connect(self.save_growth_note); lay.addWidget(b); return w

    def _timeline_tab(self):
        rows=[]
        for item in self.growth.get("timeline", []):
            row=dict(item); row["to_status"]=STATUS_LABELS.get(str(row.get("to_status")),str(row.get("to_status") or "Событие")); rows.append(row)
        return self._list_tab(rows,"to_status","created_at")

    def run_growth_audit(self):
        run_function(analyze_lead,self.lead_id,on_result=lambda _:(Toast(self,"Аудит и оценка возможности обновлены"),self.accept()),on_error=lambda e:Toast(self,e,"error"))

    def make_outreach(self,channel):
        try:
            drafts=generate_outreach(self.lead_id,channel,3); self._show_text("Черновики", "\n\n———\n\n".join((x.get("subject","")+"\n"+x["body"]).strip() for x in drafts))
        except Exception as exc: Toast(self,str(exc),"error")

    def save_growth_note(self):
        text=self.growth_note.toPlainText().strip()
        if not text:return
        try:add_growth_note(self.lead_id,text); self.growth_note.clear(); Toast(self,"Заметка сохранена")
        except Exception as exc:Toast(self,str(exc),"error")

    def _before_after_path(self):
        before=self.data.get("desktop_screenshot_path"); after=self.data.get("concept_path")
        if before and after and Path(str(before)).exists() and Path(str(after)).exists():
            out=settings.concepts_dir / f"{safe_stem(str(self.data.get('domain') or 'lead'))}_before_after.jpg"
            if out.exists(): return str(out)
        return None

    def open_site(self):
        if settings.investor_demo:Toast(self,'В демонстрационном режиме используются локальные страницы. Откройте вкладку «Демо».','info'); return
        url=str(self.data.get("final_url") or "")
        if url: QDesktopServices.openUrl(QUrl(url))

    def save_crm(self):
        status=str(self.status.currentData()); note=self.note.toPlainText(); amount=float(self.deal.value()) or None; assigned=str(self.assigned.currentData() or "") or None
        next_at=self.next_contact.dateTime().toString(Qt.DateFormat.ISODate) if self.reminder_enabled.isChecked() else None
        try:
            save_lead_crm(self.lead_id,status=status,note=note,deal_amount=amount,assigned_to=assigned,next_contact_at=next_at)
            Toast(self,"Лид сохранён"); self.lead_updated.emit()
        except Exception as exc: Toast(self,str(exc),"error")

    def _show_text(self,title,text):
        d=QDialog(self); d.setWindowTitle(title); d.resize(640,480); lay=QVBoxLayout(d); box=QTextEdit(); box.setPlainText(text); lay.addWidget(box); b=QPushButton("Копировать"); b.clicked.connect(lambda: (copy_to_clipboard(box.toPlainText()),Toast(d,"Скопировано"))); lay.addWidget(b); d.exec()

    def _row_for_outreach(self):
        con=connect(); row=get_lead(con,self.lead_id); con.close(); return row
    def call_script(self): self._show_text("Скрипт звонка",build_call_script(self._row_for_outreach()))
    def message_text(self): self._show_text("Сообщение",build_message(self._row_for_outreach()))
    def email_text(self):
        subject,body=build_email(self._row_for_outreach()); self._show_text("Письмо",subject+"\n\n"+body)
    def create_concept(self):
        from PySide6.QtWidgets import QInputDialog
        reason=''
        if self.growth.get('demos'):
            reason,ok=QInputDialog.getText(self,'Новая версия демо','Почему нужна новая версия? Предыдущая останется сохранена.')
            if not ok:return
            if not reason.strip():Toast(self,'Укажите причину новой версии.','warning'); return
        self.demo_button.setEnabled(False); self.demo_button.setText('Собираем страницу и предпросмотр…')
        def done(result):
            self.data['concept_path']=result.get('preview_path') or result.get('index_path')
            self.growth.setdefault('demos',[]).insert(0,result); self.demo_preview.set_artifact(result)
            Toast(self,'Демо создано. Проверьте страницу перед передачей клиенту.'); self.lead_updated.emit()
        def finished():
            self.demo_button.setEnabled(True); self.demo_button.setText('Создать новую версию' if self.growth.get('demos') else 'Создать локальное демо и ZIP')
        run_async(create_growth_demo,self.lead_id,reason=reason,on_result=done,on_error=lambda e:Toast(self,e,'error'),on_finished=finished)
    def make_comparison(self):
        before=self.data.get("desktop_screenshot_path"); after=self.data.get("concept_path")
        if not before or not after or not Path(str(before)).exists() or not Path(str(after)).exists(): Toast(self,"Сначала нужен скриншот и концепт","warning"); return
        try:
            path=make_before_after(str(self.data.get("domain")),before,after); Toast(self,"До/После готово")
            existing=next((i for i in range(self.tabs.count()) if self.tabs.tabText(i)=="До / После"),-1)
            if existing>=0: self.tabs.removeTab(existing)
            idx=self.tabs.addTab(self._image_tab(path),"До / После"); self.tabs.setCurrentIndex(idx)
        except Exception as exc: Toast(self,str(exc),"error")


class LeadsScreen(Screen):
    def __init__(self,parent=None):
        super().__init__(parent); self.view="successful"; self.offset=0; self.page_size=100; self.total=0; self.campaign_id=None; self._global_explicit=False; self._request_id=0
        root=QVBoxLayout(self); root.setContentsMargins(28,24,28,28); root.setSpacing(12)
        top=QHBoxLayout(); h=QLabel("Компании"); h.setProperty("heading",True); top.addWidget(h)
        top.addSpacing(18); self.scope=QComboBox(); self.scope.setMinimumWidth(300); self.scope.currentIndexChanged.connect(self.scope_changed); top.addWidget(self.scope)
        top.addStretch(); self.search=QLineEdit(); self.search.setPlaceholderText("Компания, домен, телефон..."); self.search.setMaximumWidth(360); self.search.returnPressed.connect(self.refresh); top.addWidget(self.search); root.addLayout(top)
        self.note=QLabel(""); self.note.setProperty("muted",True); self.note.setWordWrap(True); root.addWidget(self.note)
        filters=QHBoxLayout(); self.group=QButtonGroup(self); self.group.setExclusive(True); self.view_buttons={}
        for value,label in [("successful","Все успешные"),("hot","Горячие"),("last_run","Последний скан"),("all","Все записи")]:
            b=QPushButton(label); b.setCheckable(True); b.clicked.connect(lambda _=False,v=value:self.set_view(v)); self.group.addButton(b); self.view_buttons[value]=b; filters.addWidget(b)
        self.view_buttons["successful"].setChecked(True)
        filters.addStretch(); root.addLayout(filters); filters=QHBoxLayout()
        self.status_filter=QComboBox(); self.status_filter.addItem("Все статусы","all")
        for k,v in STATUS_LABELS.items(): self.status_filter.addItem(v,k)
        self.status_filter.currentIndexChanged.connect(self.refresh); filters.addWidget(self.status_filter)
        self.website_filter=QComboBox(); self.website_filter.addItem("Любой сайт","all"); self.website_filter.addItem("Есть сайт","has_website"); self.website_filter.addItem("Нет сайта","no_website"); self.website_filter.currentIndexChanged.connect(self.refresh); filters.addWidget(self.website_filter)
        self.source_filter=QComboBox(); self.source_filter.addItem("Все источники",""); self.source_filter.addItem("2ГИС","2gis"); self.source_filter.addItem("Яндекс","yandex"); self.source_filter.addItem("CSV","csv"); self.source_filter.addItem("Домены","domain"); self.source_filter.currentIndexChanged.connect(self.refresh); filters.addWidget(self.source_filter)
        self.score_filter=QSpinBox(); self.score_filter.setRange(0,100); self.score_filter.setPrefix("Оценка от "); self.score_filter.valueChanged.connect(self.refresh); filters.addWidget(self.score_filter)
        self.sort=QComboBox()
        for label,key in [('Высокий приоритет','priority'),('Компания: А–Я','company'),('Новые проверки','recent'),('Следующий контакт','next')]:self.sort.addItem(label,key)
        self.sort.currentIndexChanged.connect(self.refresh); filters.addWidget(self.sort); filters.addStretch(); root.addLayout(filters)
        self.summary=QLabel(""); self.summary.setProperty("muted",True); root.addWidget(self.summary)
        self.table=QTableWidget(0,11); self.table.setHorizontalHeaderLabels(["Возможность","Компания","Ниша","География","Сайт","Контакты","Рейтинг","Главный разрыв","Источник","Готовность демо","Статус"]); self.table.verticalHeader().hide(); self.table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows); self.table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers); self.table.setAlternatingRowColors(True); self.table.doubleClicked.connect(self.open_selected)
        hdr=self.table.horizontalHeader(); hdr.setSectionResizeMode(1,QHeaderView.ResizeMode.Stretch)
        for c in [0,4,6,8,9]: hdr.setSectionResizeMode(c,QHeaderView.ResizeMode.ResizeToContents)
        hdr.setSectionResizeMode(7,QHeaderView.ResizeMode.Stretch); hdr.setSectionResizeMode(10,QHeaderView.ResizeMode.Fixed); self.table.setColumnWidth(10,160)
        root.addWidget(self.table,1)
        self.table.setColumnCount(14); self.table.setHorizontalHeaderLabels(['Приоритет','Компания / домен','Ниша','География','Сайт','Контакты','Рейтинг','Точка роста','Источник','Потенциал демо','Статус','Ответственный','Последняя проверка','Следующий контакт'])
        hdr.setSectionResizeMode(QHeaderView.ResizeMode.Interactive); hdr.setMinimumSectionSize(80)
        for col,width in enumerate([100,280,150,140,120,190,100,250,140,140,180,160,160,160]):self.table.setColumnWidth(col,width)
        self.table.setWordWrap(False); self.table.setTextElideMode(Qt.TextElideMode.ElideRight)
        self.search_timer=QTimer(self); self.search_timer.setSingleShot(True); self.search_timer.setInterval(300); self.search_timer.timeout.connect(self.refresh); self.search.textChanged.connect(lambda _:self.search_timer.start())
        bottom=QHBoxLayout(); self.previous=QPushButton('Предыдущая страница'); self.previous.clicked.connect(self.load_previous); bottom.addWidget(self.previous); bottom.addStretch(); self.more=QPushButton('Следующая страница'); self.more.clicked.connect(self.load_more); bottom.addWidget(self.more); root.addLayout(bottom)
        self._rebuild_scope()

    def _rebuild_scope(self):
        current=self.campaign_id
        campaigns=campaigns_payload()
        # Product UX: once at least one campaign exists, the Leads tab defaults to
        # the latest campaign rather than the global database. The global audit view
        # remains available explicitly from the selector.
        if current is None and campaigns and not self._global_explicit:
            current=int(campaigns[0]["id"])
            self.campaign_id=current
        self.scope.blockSignals(True); self.scope.clear(); self.scope.addItem("Вся база Sitecta (аудит)",None)
        for c in campaigns: self.scope.addItem(f"Кампания: {c.get('name') or '#'+str(c['id'])}",int(c['id']))
        idx=self.scope.findData(current); self.scope.setCurrentIndex(idx if idx>=0 else 0); self.scope.blockSignals(False); self._sync_scope_ui()

    def scope_changed(self):
        self.campaign_id=self.scope.currentData(); self._global_explicit=self.campaign_id is None; self.offset=0; self.view="successful"; self.view_buttons["successful"].setChecked(True); self._sync_scope_ui(); self.refresh()

    def _sync_scope_ui(self):
        if self.campaign_id is not None:
            self.view_buttons["successful"].setText("Подходящие")
            self.view_buttons["hot"].setText("Горячие")
            self.view_buttons["last_run"].setText("Последний запуск")
            self.view_buttons["all"].setText("Отбракованные")
            c=campaign_payload(int(self.campaign_id)) or {}
            self.note.setText(f"Показаны только результаты кампании «{c.get('name','')}». «Подходящие» — все сайты, прошедшие фильтры кампании, даже с низкой оценкой. «Отбракованные» нужны для проверки логики фильтра.")
        else:
            self.view_buttons["successful"].setText("Проверенные")
            self.view_buttons["hot"].setText("Высокий приоритет")
            self.view_buttons["last_run"].setText("Последний скан")
            self.view_buttons["all"].setText("Все записи")
            self.note.setText("Это глобальная накопленная база Sitecta. Для работы с конкретной нишей выберите кампанию сверху — тогда посторонние отрасли в её результаты не попадут.")

    def set_campaign(self,campaign_id:int,view="successful"):
        self._global_explicit=False; self.campaign_id=int(campaign_id); self._rebuild_scope(); idx=self.scope.findData(self.campaign_id); self.scope.setCurrentIndex(idx if idx>=0 else 0); self.view=view; self.offset=0
        for k,b in self.view_buttons.items(): b.setChecked(k==view)
        self._sync_scope_ui(); self.refresh()

    def clear_campaign(self,view="successful"):
        self._global_explicit=True; self.campaign_id=None; self._rebuild_scope(); self.view=view; self.offset=0
        for k,b in self.view_buttons.items(): b.setChecked(k==view)
        self._sync_scope_ui(); self.refresh()

    def set_view(self,v):
        self.view=v; self.offset=0; self.refresh()

    def _query_args(self,offset=0):
        kwargs=dict(query=self.search.text(),status=str(self.status_filter.currentData() or "all"),limit=self.page_size,offset=offset,
                    min_score=self.score_filter.value(),website_presence=str(self.website_filter.currentData() or "all"),source=str(self.source_filter.currentData() or ""),sort=self.sort.currentData())
        if self.campaign_id is not None:
            mode={"successful":"matched","hot":"hot","last_run":"last_matched","all":"rejected"}[self.view]
            return dict(view='successful',campaign_id=int(self.campaign_id),campaign_mode=mode,**kwargs)
        return dict(view=self.view,**kwargs)

    def _query(self,offset=0):return list_leads(**self._query_args(offset))

    def refresh(self):
        self.offset=0; self._load_page()

    def _load_page(self):
        self._request_id+=1; request=self._request_id; kwargs=self._query_args(self.offset)
        self.summary.setText('Загружаем компании…'); self.more.setEnabled(False); self.previous.setEnabled(False)
        def done(result):
            if request!=self._request_id:return
            rows,self.total=result; self._fill(rows)
            self.summary.setText(f'{self.offset+1 if rows else 0}–{self.offset+len(rows)} из {self.total:,} компаний' if rows else 'Компаний по этим условиям нет. Измените фильтры или запустите поиск.')
            self.more.setEnabled(self.offset+len(rows)<self.total); self.previous.setEnabled(self.offset>0)
        def failed(error):
            if request!=self._request_id:return
            self.summary.setText('Не удалось загрузить компании. Нажмите Enter в строке поиска для повторной попытки.'); Toast(self,error,'error')
        run_function(list_leads,**kwargs,on_result=done,on_error=failed)

    def _fill(self,rows,append=False):
        start=self.table.rowCount() if append else 0
        if not append:self.table.setRowCount(0)
        self.table.setRowCount(start+len(rows))
        for i,lead in enumerate(rows,start):
            self.table.setRowHeight(i,52); self.table.setCellWidget(i,0,ScoreBadge(int(lead.get("opportunity_score") or lead.get("rank_score") or 0)))
            item=QTableWidgetItem(f"{_display_name(lead)}\n{lead.get('domain') or ''}"); item.setData(Qt.ItemDataRole.UserRole,int(lead.get("id") or 0)); self.table.setItem(i,1,item)
            self.table.setItem(i,2,QTableWidgetItem(str(lead.get("niche") or "—"))); self.table.setItem(i,3,QTableWidgetItem(str(lead.get("city") or lead.get("address") or "—")))
            site="Есть" if str(lead.get("website_status") or "has_website")=="has_website" else "Нет"; self.table.setItem(i,4,QTableWidgetItem(site))
            contacts=" · ".join(x for x in [_first_json(lead,"phones_json"),_first_json(lead,"emails_json")] if x) or "—"; self.table.setItem(i,5,QTableWidgetItem(contacts))
            rating=(f"{float(lead.get('rating')):.1f} · {int(lead.get('review_count') or 0)}" if lead.get("rating") is not None else "—"); self.table.setItem(i,6,QTableWidgetItem(rating))
            self.table.setItem(i,7,QTableWidgetItem(str(lead.get("strongest_gap") or "—"))); self.table.setItem(i,8,QTableWidgetItem(str(lead.get("source_summary") or "—"))); self.table.setItem(i,9,QTableWidgetItem(str(int(lead.get("demo_readiness") or 0))))
            chip=StatusChip(str(lead.get("status") or "NEW")); lid=int(lead.get("id") or 0); chip.changed.connect(lambda status,lid=lid:self.quick_status(lid,status)); self.table.setCellWidget(i,10,chip)
            if lead.get("campaign_reason"):
                self.table.item(i,1).setToolTip(str(lead.get("campaign_reason")))
            for col,key in [(11,'assigned_to'),(12,'scanned_at'),(13,'next_contact_at')]:self.table.setItem(i,col,QTableWidgetItem(str(lead.get(key) or '—')))
            for col in range(self.table.columnCount()):
                item=self.table.item(i,col)
                if item and not item.toolTip():item.setToolTip(item.text())

    def load_more(self):
        self.offset+=self.page_size; self._load_page()

    def load_previous(self):self.offset=max(0,self.offset-self.page_size); self._load_page()

    def open_selected(self,*_):
        row=self.table.currentRow(); item=self.table.item(row,1) if row>=0 else None
        if not item:return
        lid=int(item.data(Qt.ItemDataRole.UserRole) or 0); d=LeadDialog(lid,self); d.lead_updated.connect(self.refresh); d.exec()

    def quick_status(self,lid,status):
        try: save_lead_crm(lid,status=status); Toast(self,"Статус сохранён")
        except Exception as exc: Toast(self,str(exc),"error")


class KanbanList(QListWidget):
    status_changed=Signal(int,str)
    def __init__(self,status,parent=None):
        super().__init__(parent); self.status=status; self.setProperty("kanban",True); self.setWordWrap(False); self.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff); self.setVerticalScrollMode(QAbstractItemView.ScrollMode.ScrollPerPixel); self.setAcceptDrops(True); self.setDragEnabled(True); self.setDragDropMode(QAbstractItemView.DragDropMode.DragDrop); self.setDefaultDropAction(Qt.DropAction.MoveAction); self.setSpacing(4)
    def dropEvent(self,event):
        source=event.source(); item=source.currentItem() if isinstance(source,QListWidget) else None
        if item:
            lid=int(item.data(Qt.ItemDataRole.UserRole)); text=item.text(); event.acceptProposedAction(); source.takeItem(source.row(item)); new=QListWidgetItem(text); new.setData(Qt.ItemDataRole.UserRole,lid); self.addItem(new); self.status_changed.emit(lid,self.status)
        else: super().dropEvent(event)


class CRMScreen(Screen):
    def __init__(self,parent=None):
        super().__init__(parent); root=QVBoxLayout(self); root.setContentsMargins(28,24,28,28); root.setSpacing(14); h=QLabel("Воронка продаж"); h.setProperty("heading",True); root.addWidget(h); sub=QLabel("Перетаскивайте карточки между этапами — статус изменится автоматически."); sub.setProperty("muted",True); root.addWidget(sub)
        explain=QLabel("Здесь только коммерческие этапы после отбора лида. Технические состояния сканирования и аудита сюда не выводятся."); explain.setWordWrap(True); explain.setProperty("muted",True); root.addWidget(explain)
        scroll=QScrollArea(); scroll.setWidgetResizable(True); scroll.setFrameShape(QFrame.Shape.NoFrame); board=QWidget(); self.board=QHBoxLayout(board); self.board.setContentsMargins(0,2,0,2); self.board.setSpacing(6); scroll.setWidget(board); root.addWidget(scroll,1); self.lists={}; self.column_titles={}
        for st in ["NEW","FIT","HOT","DEMO_CREATED","READY_TO_CONTACT","CONTACTED","REPLIED","INTERESTED","CALL_SCHEDULED","PROPOSAL_SENT","WON","LOST"]:
            col=Card(padding=8); col.layout_.setSpacing(7); col.setMinimumWidth(180); col.setMaximumWidth(210); title=QLabel(STATUS_LABELS[st]); title.setStyleSheet(f"font-weight:700;color:{STATUS_COLORS[st]};"); col.layout_.addWidget(title); lst=KanbanList(st); lst.status_changed.connect(self.change_status); lst.itemDoubleClicked.connect(lambda item:self.open_lead(int(item.data(Qt.ItemDataRole.UserRole)))); col.layout_.addWidget(lst,1); self.board.addWidget(col); self.lists[st]=lst; self.column_titles[st]=title

    def refresh(self):
        data=crm_columns(100)
        for st,lst in self.lists.items():
            rows=data.get(st,[]); lst.clear(); self.column_titles[st].setText(f"{STATUS_LABELS[st]}  ·  {len(rows)}")
            for lead in rows:
                name=_display_name(lead); name=(name[:31]+"…") if len(name)>32 else name
                phone=_first_json(lead,'phones_json') or 'без телефона'
                item=QListWidgetItem(f"{name}\n{int(lead.get('rank_score') or 0)} · {phone}"); item.setSizeHint(QSize(172,62)); item.setData(Qt.ItemDataRole.UserRole,int(lead.get("id") or 0)); item.setToolTip(f"{_display_name(lead)}\n{lead.get('domain') or ''}"); lst.addItem(item)
    def change_status(self,lid,status):
        try: save_lead_crm(lid,status=status); Toast(self,f"Статус: {STATUS_LABELS[status]}")
        except Exception as exc: Toast(self,str(exc),"error"); self.refresh()
    def open_lead(self,lid):
        d=LeadDialog(lid,self); d.lead_updated.connect(self.refresh); d.exec()


class AnalyticsScreen(Screen):
    def __init__(self,parent=None):
        super().__init__(parent); root=QVBoxLayout(self); root.setContentsMargins(24,24,24,24); root.setSpacing(16)
        row=QHBoxLayout(); h=QLabel('Аналитика'); h.setProperty('heading',True); row.addWidget(h); row.addStretch(); self.period=QComboBox()
        for label,days in [('За всё время',None),('Добавлены за 7 дней',7),('Добавлены за 30 дней',30),('Добавлены за 90 дней',90)]:self.period.addItem(label,days)
        self.period.currentIndexChanged.connect(self.refresh); row.addWidget(self.period); root.addLayout(row)
        note=QLabel('Текущие результаты компаний, добавленных за выбранный период. Это не история изменений. Прочерк означает, что данных для расчёта нет.'); note.setWordWrap(True); note.setProperty('muted',True); root.addWidget(note)
        grid=QGridLayout(); self.kpi_cards=[StatCard('Компании'),StatCard('Средний приоритет'),StatCard('Получили ответ'),StatCard('Демо после аудита'),StatCard('Сделки'),StatCard('Выручка')]
        for i,card in enumerate(self.kpi_cards):grid.addWidget(card,i//3,i%3)
        root.addLayout(grid)
        self.table=QTableWidget(0,2); self.table.setHorizontalHeaderLabels(['Показатель','Компаний']); self.table.verticalHeader().hide(); self.table.horizontalHeader().setSectionResizeMode(0,QHeaderView.ResizeMode.Stretch); self.table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers); root.addWidget(self.table,1)
        self.niches=QLabel(); self.niches.setWordWrap(True); self.niches.setProperty('muted',True); root.addWidget(self.niches)
    def refresh(self):
        d=analytics_payload(self.period.currentData()); rate=lambda value:'—' if value is None else f'{value}%'
        vals=[d.get('total',0),d.get('avg_opportunity') if d.get('avg_opportunity') is not None else '—',rate(d.get('reply_rate')),rate(d.get('demo_rate')),d.get('sold',0),_fmt_money(d.get('revenue',0))]
        captions=['в текущей базе','только компании с аудитом',f"{d.get('reply_numerator',0)} ответов / {d.get('reply_denominator',0)} контактов",f"{d.get('demo_numerator',0)} с демо / {d.get('demo_denominator',0)} с аудитом",'по сохранённым статусам','суммы выигранных сделок']
        for card,value,caption in zip(self.kpi_cards,vals,captions):card.set_values(str(value),caption)
        rows=d.get('funnel',[]); self.table.setRowCount(len(rows))
        for i,(label,value) in enumerate(rows):self.table.setItem(i,0,QTableWidgetItem(label)); self.table.setItem(i,1,QTableWidgetItem(str(value))); self.table.setRowHeight(i,38)
        self.niches.setText('Ниши: '+ ' · '.join(f"{x.get('niche') or 'Не определена'} — {int(x.get('count') or 0)}" for x in d.get('by_niche',[])[:5]))


class DemosScreen(Screen):
    def __init__(self,parent=None):
        super().__init__(parent); from .demo_preview import DemoPreview
        self.rows=[]; root=QVBoxLayout(self); root.setContentsMargins(24,24,24,24); root.setSpacing(12)
        h=QLabel('Фабрика демо'); h.setProperty('heading',True); root.addWidget(h)
        sub=QLabel('Концепции на основе фактов компании и её ниши. Каждая версия остаётся локальной.'); sub.setProperty('muted',True); sub.setWordWrap(True); root.addWidget(sub)
        self.table=QTableWidget(0,3); self.table.setHorizontalHeaderLabels(['Компания','Дизайн-система','Создано']); self.table.verticalHeader().hide(); self.table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows); self.table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers); self.table.horizontalHeader().setSectionResizeMode(0,QHeaderView.ResizeMode.Stretch); self.table.setMaximumHeight(230); self.table.itemSelectionChanged.connect(self.open_selected); root.addWidget(self.table)
        self.table.setColumnWidth(1,240); self.table.setColumnWidth(2,185)
        self.preview=DemoPreview(); root.addWidget(self.preview,1)
    def refresh(self):
        from demos.design_systems import SYSTEMS
        self.rows=demos_payload(); self.table.setRowCount(len(self.rows))
        for i,row in enumerate(self.rows):
            vals=[row.get('company') or row['lead_domain'],SYSTEMS.get(row['archetype'],(row['archetype'],))[0],row.get('created_at') or '—']
            for col,value in enumerate(vals):self.table.setItem(i,col,QTableWidgetItem(str(value)))
            self.table.setRowHeight(i,42)
        if self.rows:self.table.selectRow(0)
        else:self.preview.set_artifact({})
    def open_selected(self,*_):
        index=self.table.currentRow()
        self.preview.set_artifact(self.rows[index] if 0<=index<len(self.rows) else {})


class LogsScreen(Screen):
    def __init__(self,parent=None):
        super().__init__(parent); root=QVBoxLayout(self); root.setContentsMargins(28,24,28,28); root.setSpacing(14); row=QHBoxLayout(); h=QLabel("Журнал заданий"); h.setProperty("heading",True); row.addWidget(h); row.addStretch(); b=QPushButton("Обновить"); b.clicked.connect(self.refresh); row.addWidget(b); root.addLayout(row); self.table=QTableWidget(0,7); self.table.setHorizontalHeaderLabels(["№","Тип","Объект","Состояние","Прогресс","Попытки","Ошибка"]); self.table.verticalHeader().hide(); self.table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers); self.table.horizontalHeader().setSectionResizeMode(6,QHeaderView.ResizeMode.Stretch); root.addWidget(self.table,1)
    def refresh(self):
        rows=jobs_payload(); self.table.setRowCount(len(rows))
        states={"queued":"в очереди","running":"выполняется","retrying":"повтор","completed":"готово","failed":"ошибка","cancelled":"отменено"}
        for i,row in enumerate(rows):
            kind={'campaign':'Поиск по кампании','audit':'Аудит','demo':'Создание демо','outreach':'Подготовка сообщений','export':'Экспорт'}.get(str(row.get('job_type')),'Фоновая операция')
            vals=[row.get("id"),kind,row.get("entity_key"),states.get(str(row.get("state")),row.get("state")),f"{int(row.get('progress') or 0)}%",f"{int(row.get('attempts') or 0)}/{int(row.get('max_attempts') or 0)}",__import__('app.privacy',fromlist=['user_error']).user_error(row.get("error")) if row.get('error') else '']
            for col,value in enumerate(vals): self.table.setItem(i,col,QTableWidgetItem(str(value)))


class ExportScreen(Screen):
    def __init__(self,parent=None):
        super().__init__(parent); root=QVBoxLayout(self); root.setContentsMargins(28,24,28,28); root.setSpacing(16); h=QLabel("Экспорт"); h.setProperty("heading",True); root.addWidget(h); sub=QLabel("Экспортируйте всю базу, только успешные результаты, горячие лиды или последний скан."); sub.setProperty("muted",True); root.addWidget(sub)
        card=Card(); card.setMinimumWidth(620); card.setMaximumWidth(760); form=QFormLayout(); form.setHorizontalSpacing(24); form.setVerticalSpacing(14); self.view=QComboBox(); self.view.addItem("Все успешные","successful"); self.view.addItem("Горячие","hot"); self.view.addItem("Последний скан","last_run"); self.view.addItem("Вся база","all"); self.format=QComboBox(); self.format.addItem("Книга Excel (.xlsx)","xlsx"); self.format.addItem("Таблица CSV (.csv)","csv"); form.addRow("Что экспортировать",self.view); form.addRow("Формат файла",self.format); card.layout_.addLayout(form); b=QPushButton("Создать файл"); b.setProperty("primary",True); b.setMinimumWidth(170); b.clicked.connect(self.do_export); card.layout_.addWidget(b,0,Qt.AlignmentFlag.AlignLeft); self.result=QLabel(""); self.result.setProperty("muted",True); card.layout_.addWidget(self.result); root.addWidget(card,0,Qt.AlignmentFlag.AlignLeft); root.addStretch()
    def do_export(self):
        self.result.setText("Создаём экспорт...")
        run_function(export_view,str(self.view.currentData()),run_id=latest_run_id(),fmt=str(self.format.currentData()),on_result=self.done,on_error=lambda e:(self.result.setText(e),Toast(self,e,"error")))
    def done(self,path):
        self.result.setText(f"✓ Готово: {path}"); Toast(self,"Экспорт завершён");
        try: os.startfile(Path(path).parent)  # type: ignore[attr-defined]
        except Exception: pass


class SettingsScreen(Screen):
    def __init__(self,parent=None):
        super().__init__(parent); from dotenv import dotenv_values,set_key
        self.set_key=set_key; self.env=settings.root/".env"; self.values=dict(dotenv_values(self.env)) if self.env.exists() else {}
        root=QVBoxLayout(self); root.setContentsMargins(28,24,28,28); root.setSpacing(12); h=QLabel("Настройки"); h.setProperty("heading",True); root.addWidget(h)
        hint=QLabel("Ключи доступа скрыты. Изменения источников и подключений применятся после перезапуска приложения."); hint.setWordWrap(True); hint.setProperty("muted",True); root.addWidget(hint)
        self.tabs=QTabWidget(); root.addWidget(self.tabs,1); self.fields={}
        self._add_general(); self._add_sources(); self._add_demo(); self._add_messages(); self._add_scan(); self._add_ai(); self._add_proxy(); self._add_integrations(); self._add_developer()
        b=QPushButton("Сохранить настройки"); b.setProperty("primary",True); b.clicked.connect(self.save); root.addWidget(b,0,Qt.AlignmentFlag.AlignRight)

    def _page(self,name):
        w=QWidget(); f=QFormLayout(w); f.setContentsMargins(12,22,12,12); f.setHorizontalSpacing(26); f.setVerticalSpacing(14); f.setFieldGrowthPolicy(QFormLayout.FieldGrowthPolicy.AllNonFixedFieldsGrow); scroll=QScrollArea(); scroll.setWidgetResizable(True); scroll.setWidget(w); self.tabs.addTab(scroll,name); return f

    def _line(self,form,label,key,secret=False,placeholder=""):
        e=QLineEdit(str(self.values.get(key) or "")); e.setPlaceholderText(placeholder); e.setEchoMode(QLineEdit.EchoMode.Password if secret else QLineEdit.EchoMode.Normal); form.addRow(label,e); self.fields[key]=e; return e

    def _bool_combo(self,form,label,key,default=False):
        c=QComboBox(); c.addItem("Выключено","0"); c.addItem("Включено","1")
        raw=str(self.values.get(key) if self.values.get(key) is not None else ("1" if default else "0")).strip().lower(); c.setCurrentIndex(1 if raw in {"1","true","yes","on"} else 0)
        form.addRow(label,c); self.fields[key]=c; return c

    def _warning(self,form,text):
        l=QLabel("⚠  "+text); l.setWordWrap(True); l.setStyleSheet(f"color:{COLORS['warning']};background:#231E13;border:1px solid {COLORS['warning']};border-radius:8px;padding:10px;")
        form.addRow("",l); return l

    def _add_general(self):
        f=self._page("Общие"); f.addRow("Интерфейс",QLabel("Sitecta · тёмная тема · синий акцент")); self._line(f,"Название компании","WHITE_LABEL_COMPANY"); self._line(f,"Контакт поддержки","SUPPORT_CONTACT")

    def _add_scan(self):
        f=self._page("Сканирование"); c=QComboBox()
        for label,value in [("Экономный","eco"),("Обычный","normal"),("Быстрый","fast"),("Серверный","server")]: c.addItem(label,value)
        current=str(self.values.get("RESOURCE_PROFILE") or settings.resource_profile); idx=c.findData(current); c.setCurrentIndex(idx if idx>=0 else 1); f.addRow("Профиль ресурсов",c); self.fields["RESOURCE_PROFILE"]=c; self._line(f,"Повторно проверять домен через, дней","RESCAN_AFTER_DAYS",placeholder="21")
        note=QLabel("Sitecta хранит дату последней проверки домена и не запускает повторный анализ раньше заданного срока, если повтор не вызван явно."); note.setWordWrap(True); note.setProperty("muted",True); f.addRow("Защита от повторов",note)

    def _add_sources(self):
        f=self._page("Источники и API"); self._warning(f,"Внешние API 2ГИС и Яндекса могут менять лимиты, формат ответов или временно работать нестабильно. Если источник перестал отдавать данные — сохраните журнал ошибки и обратитесь в техподдержку Sitecta.")
        self._bool_combo(f,"Использовать 2ГИС","DGIS_ENABLED"); self._line(f,"Ключ API 2ГИС","DGIS_API_KEY",True); self._line(f,"Локаль 2ГИС","DGIS_LOCALE",placeholder="ru_RU"); self._line(f,"Страниц 2ГИС","DGIS_MAX_PAGES",placeholder="10")
        self._bool_combo(f,"Использовать Яндекс","YANDEX_ORG_ENABLED"); self._line(f,"Ключ API Яндекса","YANDEX_ORG_API_KEY",True); self._line(f,"Срок кэша, часов","API_CACHE_TTL_HOURS",placeholder="168")

    def _add_demo(self):
        f=self._page("Демо"); self._bool_combo(f,"Создавать ZIP вместе с демо","DEMO_EXPORT_ZIP",True)
        info=QLabel("Скриншоты исходного сайта создаются отдельно в карточке лида в двух форматах: ПК и телефон. Демо остаётся локальным и не публикуется автоматически."); info.setWordWrap(True); info.setProperty("muted",True); f.addRow("Как работает",info)

    def _add_messages(self):
        f=self._page("Сообщения"); self._line(f,"Тон сообщений","OUTREACH_DEFAULT_TONE",placeholder="деловой"); self._line(f,"Призыв к действию","OUTREACH_DEFAULT_CTA",placeholder="Показать короткий разбор?")
        auto=self._bool_combo(f,"Автоматическая отправка","AUTO_SEND",False); auto.setEnabled(False); safe=QLabel("Сообщения сохраняются как черновики. Проверьте факты, затем отправьте выбранный текст вручную."); safe.setWordWrap(True); safe.setProperty("muted",True); f.addRow("Безопасность",safe)

    def _add_ai(self):
        f=self._page("ИИ"); self._warning(f,"ИИ-функции зависят от внешнего API и могут быть временно недоступны, ограничены по квоте или менять поведение после обновлений модели. При повторяющихся ошибках обратитесь в техподдержку Sitecta.")
        self._line(f,"Ключ API OpenAI","OPENAI_API_KEY",True); self._line(f,"Модель распознавания","OPENAI_VISION_MODEL",placeholder="gpt-5.6"); self._bool_combo(f,"Распознавание изображений","VISION_ENABLED"); self._bool_combo(f,"ИИ-квалификация лидов","AI_QUALIFICATION_ENABLED")

    def _add_proxy(self):
        f=self._page("Прокси"); self._line(f,"Адреса прокси","PROXY_URLS",True,placeholder="socks5://... , http://...")

    def _add_integrations(self):
        f=self._page("Интеграции"); self._warning(f,"Адаптеры передают выбранные записи. Наличие ключа не подтверждает доступ: перед рабочей передачей проверьте подключение на согласованной тестовой записи.")
        self._line(f,"Вебхук Битрикс24","BITRIX_WEBHOOK_URL",True); self._line(f,"Адрес amoCRM","AMOCRM_BASE_URL"); self._line(f,"Токен amoCRM","AMOCRM_ACCESS_TOKEN",True); self._line(f,"Универсальный вебхук","GENERIC_WEBHOOK_URL",True)

    def _add_developer(self):
        f=self._page("Система"); self._line(f,"Адрес сервера лицензий","LICENSE_SERVER_URL"); f.addRow("База данных",QLabel(str(settings.db_path))); f.addRow("Файл пула доменов",QLabel(str(settings.domain_pool_file)))
        self._line(f,'Токен Telegram-пульта','TELEGRAM_BOT_TOKEN',True); self._line(f,'Разрешённые пользователи Telegram','TELEGRAM_ALLOWED_USER_IDS',True); self._line(f,'Чат уведомлений','TELEGRAM_CHAT_ID',True)
        note=QLabel('Пульт запускается отдельно через RUN_BOT.bat. Доступ ограничивается указанными пользователями.'); note.setWordWrap(True); note.setProperty('muted',True); f.addRow('Telegram',note)

    def save(self):
        if not self.env.exists(): self.env.write_text("",encoding="utf-8")
        for key,w in self.fields.items():
            if isinstance(w,QComboBox): val=str(w.currentData() if w.currentData() is not None else w.currentText())
            else: val=w.text()
            self.set_key(str(self.env),key,val,quote_mode="always")
        Toast(self,"Настройки сохранены. Для части параметров нужен перезапуск.")


class LicenseScreen(Screen):
    reactivate=Signal()
    def __init__(self,parent=None):
        super().__init__(parent); root=QVBoxLayout(self); root.setContentsMargins(28,24,28,28); root.setSpacing(16); h=QLabel("Лицензия"); h.setProperty("heading",True); root.addWidget(h); self.card=Card(); self.card.setMaximumWidth(820); self.plan=QLabel(); self.plan.setStyleSheet("font-size:26px;font-weight:700;"); self.status=QLabel(); self.exp=QLabel(); self.exp.setProperty("muted",True); self.install=QLabel(); self.install.setProperty("dim",True); self.card.layout_.addWidget(self.plan); self.card.layout_.addWidget(self.status); self.card.layout_.addWidget(self.exp); self.card.layout_.addWidget(self.install); row=QHBoxLayout(); b=QPushButton("Проверить лицензию"); b.clicked.connect(self.check); row.addWidget(b); b=QPushButton("Сменить ключ"); b.clicked.connect(self.reactivate.emit); row.addWidget(b); b=QPushButton("Деактивировать устройство"); b.setProperty("danger",True); b.clicked.connect(self.deactivate); row.addWidget(b); row.addStretch(); self.card.layout_.addLayout(row); root.addWidget(self.card); root.addStretch()
    def refresh(self):
        from datetime import datetime, timezone
        p=current_lease_payload() or {}; ok,reason=lease_is_usable(p) if p else (False,'Не активирована')
        grace=False
        try:grace=ok and datetime.fromisoformat(str(p.get('lease_expires_at')).replace('Z','+00:00'))<datetime.now(timezone.utc)
        except (ValueError,TypeError):pass
        self.plan.setText(f"Тариф «{plan_label(p.get('plan'))}»" if p else 'Лицензия не активирована')
        self.status.setText('Доступна офлайн · требуется связь с сервером' if grace else ('Активна' if ok else reason))
        self.status.setWordWrap(True); self.status.setStyleSheet(f"color:{COLORS['warning'] if grace else COLORS['success'] if ok else COLORS['error']};font-weight:700;")
        self.exp.setText(f"Подписка до: {p.get('subscription_expires_at','—')}"); self.exp.setWordWrap(True)
        self.install.setText('Устройство привязано к лицензии' if p.get('installation_id') else 'Устройство не активировано')
    def check(self):
        run_async(refresh_license,on_result=lambda p:(Toast(self,"Лицензия проверена"),self.refresh()),on_error=lambda e:(self.status.setText('Сервер недоступен. Срок локального доступа не продлевается.'),Toast(self,e,'error')))
    def deactivate(self):
        if QMessageBox.question(self,"Деактивация","Отвязать это устройство от лицензии?")!=QMessageBox.StandardButton.Yes:return
        run_async(deactivate_installation,on_result=lambda _:(Toast(self,"Устройство деактивировано"),self.refresh(),self.reactivate.emit()),on_error=lambda e:Toast(self,e,"error"))


class DiagnosticsScreen(Screen):
    def __init__(self,parent=None):
        super().__init__(parent); self.checks={}; self.busy=False
        root=QVBoxLayout(self); root.setContentsMargins(24,24,24,24); root.setSpacing(12)
        row=QHBoxLayout(); h=QLabel('Система'); h.setProperty('heading',True); row.addWidget(h); row.addStretch()
        self.retry=QPushButton('Проверить системы'); self.retry.clicked.connect(self.refresh); row.addWidget(self.retry)
        self.export=QPushButton('Сохранить диагностику'); self.export.clicked.connect(self.export_report); row.addWidget(self.export); root.addLayout(row)
        self.state=QLabel(); self.state.setWordWrap(True); self.state.setProperty('muted',True); root.addWidget(self.state)
        self.table=QTableWidget(0,3); self.table.setHorizontalHeaderLabels(['Компонент','Состояние','Что сделать']); self.table.verticalHeader().hide(); self.table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers); self.table.horizontalHeader().setSectionResizeMode(2,QHeaderView.ResizeMode.Stretch); self.table.setColumnWidth(0,180); self.table.setColumnWidth(1,180); root.addWidget(self.table,1)
        self.details=QTextEdit(); self.details.setReadOnly(True); self.details.hide()
        toggle=QPushButton('Технические сведения'); toggle.setCheckable(True); toggle.toggled.connect(self.details.setVisible); root.addWidget(toggle,0,Qt.AlignmentFlag.AlignLeft); root.addWidget(self.details)
    def refresh(self):
        if self.busy:return
        self.busy=True; self.retry.setEnabled(False); self.export.setEnabled(False); self.state.setText('Проверяем компоненты… Можно продолжать работу в других разделах.')
        run_async(run_diagnostics,on_result=self.show_result,on_error=lambda e:self.show_result({'Проверка':{'ok':False,'detail':e}}))
    def show_result(self,data):
        from app.privacy import redact
        self.busy=False; self.retry.setEnabled(True); self.export.setEnabled(True); self.checks=data; self.table.setRowCount(len(data))
        actions={'Интернет':'Проверьте соединение. Сохранённые компании доступны офлайн.','Лицензия':'Откройте «Лицензию» и повторите проверку.','Браузер':'Установите Chromium через install_windows.bat.','База данных':'Проверьте доступ к папке данных.','Telegram':'Укажите токен пульта в настройках, если используете его.'}
        for i,(name,v) in enumerate(data.items()):
            ok=bool(v.get('ok')); values=[name,'Работает' if ok else 'Требует внимания','Дополнительных действий не требуется' if ok else actions.get(name,'Откройте технические сведения и повторите проверку.')]
            for j,value in enumerate(values):
                item=QTableWidgetItem(value); item.setToolTip(value); self.table.setItem(i,j,item)
            self.table.setRowHeight(i,44)
        failures=sum(not bool(v.get('ok')) for v in data.values()); self.state.setText(f'Проверка завершена. Требуют внимания: {failures}.')
        self.details.setPlainText('\n\n'.join(name+': '+redact(v.get('detail','')) for name,v in data.items()))
    def export_report(self):
        from app.product_service import export_diagnostics
        try:path=export_diagnostics(self.checks); Toast(self,f'Диагностика сохранена: {path}')
        except Exception as exc:Toast(self,str(exc),'error')


class SearchDialog(QDialog):
    open_lead=Signal(int)
    def __init__(self,parent=None):
        super().__init__(parent); self.resize(620,420); self.setWindowTitle("Быстрый поиск"); root=QVBoxLayout(self); self.q=QLineEdit(); self.q.setPlaceholderText("Компания, домен, телефон..."); root.addWidget(self.q); self.list=QListWidget(); root.addWidget(self.list,1); self.q.textChanged.connect(self.refresh); self.list.itemActivated.connect(self.open_item); self.q.setFocus()
    def refresh(self):
        rows,_=list_leads(view="successful",query=self.q.text(),limit=30); self.list.clear();
        for r in rows:
            it=QListWidgetItem(f"{int(r.get('rank_score') or 0):>3}  {_display_name(r)} · {r.get('domain')}"); it.setData(Qt.ItemDataRole.UserRole,int(r.get('id') or 0)); self.list.addItem(it)
    def open_item(self,it): self.open_lead.emit(int(it.data(Qt.ItemDataRole.UserRole))); self.accept()
