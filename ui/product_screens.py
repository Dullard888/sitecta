from __future__ import annotations
import json
from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import (QWidget,QVBoxLayout,QHBoxLayout,QLabel,QPushButton,QLineEdit,QComboBox,
    QTableWidget,QTableWidgetItem,QAbstractItemView,QHeaderView,QSplitter,QTextEdit,QMessageBox,QScrollArea,QFrame,QLayout)
from app.product_service import (MESSAGE_STATES,TRANSITIONS,outreach_queue,save_message,change_message_state,integrations_payload)
from .components import Card, Toast

class OutreachScreen(QWidget):
    open_lead=Signal(int)
    def __init__(self,parent=None):
        super().__init__(parent); self.rows=[]; self.selected=None
        root=QVBoxLayout(self); root.setContentsMargins(24,24,24,24); root.setSpacing(12)
        title=QLabel('Сообщения'); title.setProperty('heading',True); root.addWidget(title)
        note=QLabel('Проверьте факт, отредактируйте черновик и зафиксируйте результат контакта. Отправка выполняется вручную.'); note.setWordWrap(True); note.setProperty('muted',True); root.addWidget(note)
        controls=QHBoxLayout(); self.search=QLineEdit(); self.search.setPlaceholderText('Компания, домен или текст'); self.search.returnPressed.connect(self.refresh); controls.addWidget(self.search,1)
        self.status=QComboBox(); self.status.addItem('Все состояния','')
        for k,v in MESSAGE_STATES.items(): self.status.addItem(v,k)
        self.status.currentIndexChanged.connect(self.refresh); controls.addWidget(self.status)
        refresh=QPushButton('Обновить'); refresh.clicked.connect(self.refresh); controls.addWidget(refresh); root.addLayout(controls)
        self.summary=QLabel(); self.summary.setProperty('muted',True); root.addWidget(self.summary)
        split=QSplitter(); self.table=QTableWidget(0,4); self.table.setHorizontalHeaderLabels(['Компания','Канал','Состояние','Следующее касание'])
        self.table.verticalHeader().hide(); self.table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows); self.table.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection); self.table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.table.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.Interactive); self.table.setColumnWidth(0,235); self.table.setColumnWidth(1,110); self.table.setColumnWidth(2,180); self.table.setColumnWidth(3,180); self.table.itemSelectionChanged.connect(self.select); split.addWidget(self.table)
        panel=QWidget(); p=QVBoxLayout(panel); self.company=QLabel('Выберите сообщение'); self.company.setProperty('subheading',True); self.company.setWordWrap(True); p.addWidget(self.company)
        self.subject=QLineEdit(); self.subject.setPlaceholderText('Тема письма'); p.addWidget(self.subject)
        self.body=QTextEdit(); self.body.setPlaceholderText('Черновики создаются в карточке компании → Сообщения'); p.addWidget(self.body,1)
        self.evidence=QLabel(); self.evidence.setWordWrap(True); self.evidence.setTextFormat(Qt.TextFormat.PlainText); self.evidence.setProperty('muted',True); p.addWidget(self.evidence)
        row=QHBoxLayout(); self.save=QPushButton('Сохранить текст'); self.save.clicked.connect(self.save_draft); row.addWidget(self.save)
        copy=QPushButton('Копировать'); copy.clicked.connect(lambda: __import__('PySide6.QtWidgets',fromlist=['QApplication']).QApplication.clipboard().setText(self.body.toPlainText())); row.addWidget(copy); p.addLayout(row)
        row=QHBoxLayout(); self.next=QComboBox(); row.addWidget(self.next,1); self.apply=QPushButton('Изменить состояние'); self.apply.setProperty('primary',True); self.apply.clicked.connect(self.transition); row.addWidget(self.apply); p.addLayout(row)
        self.open=QPushButton('Открыть компанию'); self.open.clicked.connect(lambda: self.open_lead.emit(self.selected['lead_id']) if self.selected else None); p.addWidget(self.open)
        panel_scroll=QScrollArea(); panel_scroll.setWidgetResizable(True); panel_scroll.setFrameShape(QFrame.Shape.NoFrame)
        p.setSizeConstraint(QLayout.SizeConstraint.SetMinimumSize); panel_scroll.setWidget(panel)
        split.addWidget(panel_scroll); split.setSizes([500,460]); panel_scroll.setMinimumWidth(390); self.body.setMinimumHeight(160); root.addWidget(split,1); self.select()
    def refresh(self):
        try:
            self.rows,total=outreach_queue(self.search.text(),self.status.currentData()); self.table.setRowCount(len(self.rows))
            for i,row in enumerate(self.rows):
                vals=[row.get('company') or row['lead_domain'],{'telegram':'Telegram','email':'Эл. почта','max':'MAX'}.get(row['channel'],row['channel']),MESSAGE_STATES.get(row['status'],'Неизвестно'),row.get('followup_due') or row.get('next_contact_at') or 'Не назначено']
                for j,value in enumerate(vals):
                    item=QTableWidgetItem(str(value)); item.setToolTip(str(value)); self.table.setItem(i,j,item)
                self.table.setRowHeight(i,48)
            self.summary.setText(f'Показано {len(self.rows)} из {total}. Повторные касания прекращаются после ответа или закрытия контакта.' if total else 'Сообщений пока нет. Откройте компанию и нажмите «Подготовить сообщение».')
            if self.rows and self.table.currentRow()<0:self.table.selectRow(0)
            self.select()
        except Exception as exc: self.summary.setText('Не удалось загрузить очередь. Повторите обновление.'); Toast(self,str(exc),'error')
    def select(self):
        index=self.table.currentRow(); self.selected=self.rows[index] if 0<=index<len(self.rows) else None; row=self.selected or {}
        self.company.setText(str(row.get('company') or row.get('lead_domain') or 'Выберите сообщение'))
        self.subject.setText(row.get('subject') or ''); self.body.setPlainText(row.get('body') or '')
        self.subject.setCursorPosition(0)
        try: evidence=json.loads(row.get('evidence_json') or '[]')
        except ValueError: evidence=[]
        self.evidence.setText('Основание: '+('; '.join(map(str,evidence)) if evidence else 'Нет подтверждённого наблюдения. Проверьте факты перед контактом.'))
        self.evidence.setToolTip(self.evidence.text())
        editable=row.get('status') in {'draft','needs_review','ready'}; self.body.setReadOnly(not editable); self.subject.setReadOnly(not editable); self.save.setEnabled(editable); self.open.setEnabled(bool(row)); self.next.clear()
        for k in MESSAGE_STATES:
            if k in TRANSITIONS.get(row.get('status'),set()): self.next.addItem(MESSAGE_STATES[k],k)
        self.apply.setEnabled(self.next.count()>0)
    def save_draft(self):
        if not self.selected:return
        try: save_message(self.selected['id'],self.subject.text(),self.body.toPlainText()); self.refresh(); Toast(self,'Текст сохранён и ожидает проверки')
        except Exception as exc:Toast(self,str(exc),'error')
    def transition(self):
        if not self.selected:return
        state=self.next.currentData()
        if state=='sent' and QMessageBox.question(self,'Подтвердить отправку','Вы уже отправили это сообщение вручную? Sitecta сохранит время контакта.')!=QMessageBox.StandardButton.Yes:return
        try: change_message_state(self.selected['id'],state); self.refresh(); Toast(self,'Состояние сообщения обновлено')
        except Exception as exc:Toast(self,str(exc),'error')

class IntegrationsScreen(QWidget):
    configure=Signal(str)
    def __init__(self,parent=None):
        super().__init__(parent); root=QVBoxLayout(self); root.setContentsMargins(24,24,24,24)
        h=QLabel('Интеграции'); h.setProperty('heading',True); root.addWidget(h)
        text=QLabel('Статус основан на конфигурации и сохранённых операциях. Наличие ключа не подтверждает доступность сервиса.'); text.setWordWrap(True); text.setProperty('muted',True); root.addWidget(text)
        scroll=QScrollArea(); scroll.setWidgetResizable(True); body=QWidget(); self.list=QVBoxLayout(body); scroll.setWidget(body); root.addWidget(scroll,1)
    def refresh(self):
        while self.list.count():
            it=self.list.takeAt(0)
            if it.widget():it.widget().deleteLater()
        for item in integrations_payload():
            card=Card(padding=16); row=QHBoxLayout(); name=QLabel(item['name']); name.setProperty('subheading',True); row.addWidget(name); row.addStretch(); row.addWidget(QLabel(item['state'])); card.layout_.addLayout(row)
            desc=QLabel(item['scope']); desc.setWordWrap(True); desc.setProperty('muted',True); card.layout_.addWidget(desc)
            row=QHBoxLayout(); row.addWidget(QLabel('Последняя операция: '+item['last']),1); b=QPushButton('Настроить'); b.clicked.connect(lambda _,k=item['key']:self.configure.emit(k)); row.addWidget(b); card.layout_.addLayout(row); self.list.addWidget(card)
        self.list.addStretch()
