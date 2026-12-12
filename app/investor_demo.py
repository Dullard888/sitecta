"""Explicitly synthetic, isolated workspace. Never enables or bypasses a license."""
from __future__ import annotations
import asyncio
import json
from datetime import datetime, timezone
from .config import settings
from .db import connect, create_campaign, add_campaign_leads, record_campaign_evaluations

SAMPLES = (
    ('atelier','Демо · Мастерская формы','Мебель'),
    ('clinic','Демо · Частная практика','Стоматология'),
    ('factory','Демо · Точная деталь','Производство'),
    ('stay','Демо · Тихий берег','Турбаза'),
    ('legal','Демо · Правовой кабинет','Юридические услуги'),
    ('repair','Демо · Городской сервис','Ремонт'),
    ('shop','Демо · Предметы дома','Магазин'),
    ('studio','Демо · Студия линии','Дизайн'),
    ('logistics','Демо · Маршрут','Логистика'),
    ('event','Демо · Открытая сцена','Фестиваль'),
    ('local','Демо · По соседству','Бытовые услуги'),
    ('consult','Демо · Практика решений','Консалтинг'),
)

def assert_isolated():
    expected = (settings.root / 'investor_demo').resolve()
    if not settings.investor_demo or not settings.db_path.resolve().is_relative_to(expected):
        raise RuntimeError('Демонстрационный набор разрешён только в отдельной папке investor_demo.')

def seed_workspace():
    assert_isolated()
    con=connect()
    try:
        con.execute('CREATE TABLE IF NOT EXISTS demo_metadata(version INTEGER PRIMARY KEY)')
        if con.execute('SELECT 1 FROM demo_metadata WHERE version=1').fetchone():
            con.execute("UPDATE leads SET source_summary='Демонстрационный набор' WHERE domain LIKE '%.example.invalid' AND COALESCE(source_summary,'')=''"); con.commit()
            if not con.execute('SELECT 1 FROM campaign_evaluations LIMIT 1').fetchone():
                cid=con.execute('SELECT MIN(id) FROM campaigns').fetchone()[0]
                run=con.execute('SELECT MIN(id) FROM scan_runs').fetchone()[0]
                record_campaign_evaluations(con,cid,run,[(key+'.example.invalid',True,'Демонстрационный набор: подходит без ограничений') for key,_,_ in SAMPLES])
            return
        # An existing non-demo database is not a valid seed target, even if copied here.
        if con.execute('SELECT 1 FROM leads LIMIT 1').fetchone():
            raise RuntimeError('Папка демо содержит неизвестные данные. Выберите чистую установку; данные не изменены.')
        cid=create_campaign(con,'Демонстрация · разные отрасли',{'sources':['demo'],'has_phone':False,'strict_niche':False,'min_need_score':0,'min_money_score':0,'min_contact_score':0,'min_alive_score':0,'min_niche_confidence':0},target_limit=len(SAMPLES))
        run=con.execute("INSERT INTO scan_runs(source,requested_limit,total,ok,status,finished_at) VALUES('Демонстрационный набор',?,?,?,'completed',CURRENT_TIMESTAMP)",(len(SAMPLES),len(SAMPLES),len(SAMPLES))).lastrowid
        for i,(key,name,niche) in enumerate(SAMPLES):
            domain=key+'.example.invalid'
            features={'has_viewport':i%3!=0,'has_cta':i%2!=0,'horizontal_overflow':i%3==0,'has_address':True,'has_legal_entity':i%2==0,'recent_activity':i%2==0,'contact_page_count':1,'demo_fixture':True}
            con.execute('''INSERT INTO leads(domain,company,title,niche,city,address,final_url,website_status,http_status,h1,features_json,emails_json,alive_score,business_score,money_score,need_score,contact_score,rank_score,status,last_run_id,note)
                VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)''',
                (domain,name,name,niche,'Демо-город','Демонстрационный адрес',None if i==5 else 'https://'+domain,'no_website' if i==5 else 'has_website',None if i==5 else 200,name,json.dumps(features),json.dumps(['hello@'+domain]),70,70,60,65,60,65,'NEW',run,'Вымышленная компания. Данные предназначены только для проверки интерфейса.'))
            con.execute("INSERT INTO lead_sources(domain,campaign_id,provider,provider_id,source_url,payload_json) VALUES(?,?,'Демонстрационный набор',?,?,'{\"synthetic\":true}')",(domain,cid,key,'fixture://sitecta/'+key))
        add_campaign_leads(con,cid,[key+'.example.invalid' for key,_,_ in SAMPLES])
        con.execute("UPDATE leads SET source_summary='Демонстрационный набор' WHERE domain LIKE '%.example.invalid'")
        record_campaign_evaluations(con,cid,run,[(key+'.example.invalid',True,'Демонстрационный набор: подходит без ограничений') for key,_,_ in SAMPLES]); con.commit()
    finally:con.close()
    from .growth_service import analyze_lead, generate_outreach
    for key,_,_ in SAMPLES:analyze_lead(key+'.example.invalid',cid)
    for key,_,_ in SAMPLES[:5]:generate_outreach(key+'.example.invalid','email',2)
    # These are explicitly labelled example pipeline states, not real send events.
    con=connect()
    try:
        for key,status in [('factory','CONTACTED'),('legal','REPLIED'),('stay','INTERESTED')]:
            con.execute('UPDATE leads SET status=? WHERE domain=?',(status,key+'.example.invalid'))
        con.execute('INSERT INTO demo_metadata(version) VALUES(1)'); con.commit()
    finally:con.close()

async def replay_scan(amount, campaign_id, emit, cancel_event):
    assert_isolated(); seed_workspace()
    from .campaigns import CampaignFilters, evaluate_row
    from .growth_service import analyze_lead
    con=connect()
    try:
        rows=con.execute('SELECT * FROM leads ORDER BY domain LIMIT ?',(max(1,min(int(amount),len(SAMPLES))),)).fetchall()
        campaign=con.execute('SELECT filters_json FROM campaigns WHERE id=?',(campaign_id,)).fetchone()
        filters=CampaignFilters.from_dict(json.loads(campaign[0]) if campaign else {})
        run=int(con.execute("INSERT INTO scan_runs(source,requested_limit) VALUES('Демонстрационный набор',?)",(amount,)).lastrowid); con.commit()
    finally:con.close()
    evaluations=[]; done=0
    for row in rows:
        if cancel_event.is_set():break
        await asyncio.to_thread(analyze_lead,row['domain'],campaign_id)
        match,reason=evaluate_row(row,filters); evaluations.append((row['domain'],match,reason)); done+=1
        emit({'phase':'demo_replay','active':True,'done':done,'ok':done,'requested':len(rows),'source':'Демонстрационный набор'})
        await asyncio.sleep(.12)
    con=connect()
    try:
        for domain,_,_ in evaluations:con.execute('UPDATE leads SET last_run_id=? WHERE domain=?',(run,domain))
        if campaign_id:
            record_campaign_evaluations(con,campaign_id,run,evaluations)
            add_campaign_leads(con,campaign_id,[d for d,matched,_ in evaluations if matched])
        strong=sum(1 for d,_,_ in evaluations if con.execute('SELECT opportunity_score FROM leads WHERE domain=?',(d,)).fetchone()[0]>=70)
        con.execute('UPDATE scan_runs SET total=?,ok=?,strong=?,status=?,finished_at=CURRENT_TIMESTAMP WHERE id=?',(done,done,strong,'cancelled' if cancel_event.is_set() else 'completed',run)); con.commit()
    finally:con.close()
    return {'run_id':run,'campaign_id':campaign_id,'done':done,'ok':done,'failed':0,'strong':strong,'cancelled':cancel_event.is_set(),'source':'Демонстрационный набор'}

async def prepare_previews():
    assert_isolated(); seed_workspace()
    from .growth_service import create_demo
    for key,_,_ in SAMPLES[:5]:
        domain=key+'.example.invalid'; con=connect()
        try:exists=con.execute('SELECT 1 FROM demos WHERE lead_domain=? LIMIT 1',(domain,)).fetchone()
        finally:con.close()
        if not exists:await create_demo(domain)

if __name__=='__main__':
    asyncio.run(prepare_previews())
    print('Изолированный демонстрационный набор готов. Внешние компании не запрашивались.')
