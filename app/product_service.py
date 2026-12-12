"""Desktop-facing operations built on the existing storage contracts."""
from __future__ import annotations
from datetime import datetime, timezone
import json
from .db import connect
from .config import settings
from .privacy import redact

MESSAGE_STATES = {'draft':'Черновик', 'needs_review':'Нужна проверка', 'ready':'Готово к отправке',
                  'sent':'Отправлено вручную', 'delivered':'Доставлено', 'unknown':'Доставка неизвестна',
                  'replied':'Получен ответ', 'stopped':'Контакт завершён'}
TRANSITIONS = {'draft':{'needs_review','ready','stopped'}, 'needs_review':{'draft','ready','stopped'},
               'ready':{'draft','sent','stopped'}, 'sent':{'delivered','unknown','replied','stopped'},
               'delivered':{'replied','stopped'}, 'unknown':{'replied','stopped'}, 'replied':{'stopped'}, 'stopped':set()}
STOP_STATUSES = {'WON','LOST','REJECTED','DO_NOT_CONTACT','REPLIED','INTERESTED','CALL_SCHEDULED','PROPOSAL_SENT'}

def outreach_queue(query='', status='', limit=200, offset=0):
    con=connect()
    try:
        where=['1=1']; params=[]
        if query:
            where.append('(l.company LIKE ? OR m.lead_domain LIKE ? OR m.body LIKE ?)'); params.extend(['%'+query.strip()+'%']*3)
        if status: where.append('m.status=?'); params.append(status)
        clause=' AND '.join(where)
        total=con.execute(f'SELECT COUNT(*) FROM outreach_messages m JOIN leads l ON l.domain=m.lead_domain WHERE {clause}',params).fetchone()[0]
        rows=con.execute(f'''SELECT m.*,l.rowid AS lead_id,l.company,l.status AS lead_status,l.next_contact_at,
            (SELECT MIN(f.due_at) FROM followups f WHERE f.outreach_message_id=m.id AND f.status='planned') AS followup_due
            FROM outreach_messages m JOIN leads l ON l.domain=m.lead_domain WHERE {clause}
            ORDER BY m.id DESC LIMIT ? OFFSET ?''',params+[limit,offset]).fetchall()
        return [dict(x) for x in rows], int(total)
    finally: con.close()

def save_message(message_id, subject, body):
    if not body.strip(): raise ValueError('Введите текст сообщения.')
    con=connect()
    try:
        row=con.execute('SELECT status FROM outreach_messages WHERE id=?',(message_id,)).fetchone()
        if not row or row['status'] not in {'draft','needs_review','ready'}:
            raise ValueError('Отправленное сообщение нельзя редактировать. Создайте новый черновик.')
        con.execute("UPDATE outreach_messages SET subject=?,body=?,status='needs_review' WHERE id=?",(subject.strip(),body.strip(),message_id)); con.commit()
    finally: con.close()

def change_message_state(message_id, state):
    con=connect()
    try:
        row=con.execute('SELECT m.*,l.status AS lead_status FROM outreach_messages m JOIN leads l ON l.domain=m.lead_domain WHERE m.id=?',(message_id,)).fetchone()
        if not row or state not in TRANSITIONS.get(row['status'],set()): raise ValueError('Этот переход состояния недоступен.')
        from .ui_service import normalize_status
        if state in {'ready','sent'} and normalize_status(row['lead_status']) in STOP_STATUSES:
            raise ValueError('Компания уже ответила или контакт завершён. Проверьте её статус в карточке.')
        now=datetime.now(timezone.utc).isoformat()
        con.execute('UPDATE outreach_messages SET status=?,sent_at=CASE WHEN ?=\'sent\' THEN ? ELSE sent_at END WHERE id=?',(state,state,now,message_id))
        target={'sent':'CONTACTED','replied':'REPLIED','stopped':None}.get(state)
        if target:
            con.execute('UPDATE leads SET status=? WHERE domain=?',(target,row['lead_domain']))
            con.execute('INSERT INTO funnel_events(lead_domain,from_status,to_status,actor,meta_json) VALUES(?,?,?,?,?)',
                        (row['lead_domain'],row['lead_status'],target,'desktop',json.dumps({'message_id':message_id,'manual':True})))
        if state in {'replied','stopped'}:
            con.execute("UPDATE followups SET status='stopped' WHERE lead_domain=? AND status='planned'",(row['lead_domain'],))
        con.commit()
    finally: con.close()

def integrations_payload():
    if settings.investor_demo:
        return [dict(key='demo',name='Демонстрационный набор',scope='Вымышленные компании из отдельной локальной базы. Сетевые источники и отправка отключены.',state='Изолирован',last='Внешних проверок нет')]
    definitions=[
        ('domain','Пул доменов','Поиск компаний из локальной базы или облачного пула',True),
        ('2gis','2ГИС','Компании, контакты и рейтинг из официального API',settings.dgis_enabled and bool(settings.dgis_api_key)),
        ('yandex','Яндекс','Поиск организаций и открытые контакты',settings.yandex_org_enabled and bool(settings.yandex_org_api_key)),
        ('telegram','Telegram-пульт','Удалённое управление через START.py bot',bool(settings.telegram_bot_token)),
        ('bitrix','Битрикс24','Передача выбранной компании через адаптер CRM',bool(settings.bitrix_webhook_url)),
        ('amocrm','amoCRM','Передача компании и её контактов через адаптер CRM',bool(settings.amocrm_access_token and settings.amocrm_base_url)),
        ('generic','Вебхук','Передача карточки в подключённую систему',bool(settings.generic_webhook_url))]
    con=connect()
    try:
        out=[]
        for key,name,scope,configured in definitions:
            log=con.execute('SELECT status,created_at FROM integration_log WHERE target=? ORDER BY id DESC LIMIT 1',(key,)).fetchone()
            source=con.execute('SELECT MAX(COALESCE(verified_at,discovered_at)) FROM lead_sources WHERE provider=?',(key,)).fetchone()[0]
            success=con.execute("SELECT created_at FROM integration_log WHERE target=? AND status IN ('ok','success','completed') ORDER BY id DESC LIMIT 1",(key,)).fetchone()
            last=(success[0] if success else None) or source
            state='Не настроено' if not configured else ('Настроено · проверка не выполнена' if not last else 'Есть сохранённые результаты')
            if log and log['status'] in {'error','failed'}: state='Требует внимания'
            out.append(dict(key=key,name=name,scope=scope,state=state,last=last or 'Нет успешной проверки'))
        return out
    finally: con.close()

def export_diagnostics(checks):
    path=settings.exports_dir / ('sitecta_diagnostics_'+datetime.now().strftime('%Y%m%d_%H%M%S')+'.txt')
    body=['Sitecta — диагностика', 'В отчёт включены результаты проверки; база компаний и конфигурация не включаются.','']
    for name,item in checks.items():
        body.append(f"{name}: {'работает' if item.get('ok') else 'требует внимания'}\n{redact(item.get('detail',''))}\n")
    path.write_text('\n'.join(body),encoding='utf-8'); return path
