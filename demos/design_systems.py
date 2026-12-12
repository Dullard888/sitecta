"""Deterministic niche-sensitive compositions; no invented commercial facts."""
from __future__ import annotations
import html

SYSTEMS = {
 'editorial':('Редакционный','Georgia,serif','Направления','Контекст','Связаться'),
 'commercial':('Лаконичный коммерческий','Segoe UI,Arial,sans-serif','Предложение','Как обратиться','Контакты'),
 'premium':('Частная практика','Georgia,serif','Направление работы','Перед обращением','Записаться'),
 'industrial':('Промышленность и B2B','Segoe UI,Arial,sans-serif','Профиль компании','Запрос поставки','Связь с компанией'),
 'local':('Локальный бизнес','Segoe UI,Arial,sans-serif','Рядом с вами','Как найти','Контакты'),
 'retail':('Каталог','Segoe UI,Arial,sans-serif','Категории','Уточнить наличие','Связаться'),
 'hospitality':('Отдых и размещение','Georgia,serif','О месте','Планирование поездки','Уточнить условия'),
 'professional':('Профессиональные услуги','Georgia,serif','Задача клиента','Порядок обращения','Обсудить задачу'),
 'utility':('Практичный сервис','Segoe UI,Arial,sans-serif','Что нужно решить','Передать задачу','Связаться'),
 'promo':('Событие и предложение','Segoe UI,Arial,sans-serif','Направление','Условия участия','Уточнить детали'),
}
GROUPS=[(('отдых','турбаз','гостин','отел','туризм'),('hospitality','editorial')),
        (('медицин','стомат','клиник','красот'),('premium','local')),
        (('производ','промышлен','сервер','логист','строитель'),('industrial','utility')),
        (('магазин','мебель','торгов','каталог'),('retail','commercial')),
        (('юрист','юрид','бухгал','консалт'),('professional','editorial')),
        (('ремонт','автосервис','сервис'),('utility','local')),
        (('событ','фестив','концерт'),('promo','editorial'))]

def choose(niche: str, seed: int) -> str:
    for words, options in GROUPS:
        if any(w in niche.casefold() for w in words):return options[seed % len(options)]
    options=tuple(k for k in SYSTEMS if k!='promo')
    return options[seed % len(options)]

def render(data: dict, number: int) -> tuple[str,str]:
    f=data['facts']; key=data['design_system']; title,font,first,second,cta=SYSTEMS[key]; e=html.escape
    company=e(f['company']); niche=e(f['niche']); city=e(f['city'])
    contact=f['phone'] or f['email']; href=('tel:'+f['phone']) if f['phone'] else ('mailto:'+f['email']) if f['email'] else '#contact'
    facts=[('Направление',f['niche']),('География',f['city']),('Адрес',f['address'])]
    fact_rows=''.join(f'<div><dt>{e(k)}</dt><dd>{e(v)}</dd></div>' for k,v in facts if v)
    known=''.join(f'<li>{e(str(x))}</li>' for x in data.get('gaps',[]))
    evidence=f'<aside class="audit"><strong>Основание концепции</strong><ul>{known}</ul><p>Наблюдения Sitecta. Перед публикацией требуется проверка владельцем.</p></aside>' if known else ''
    actions=data.get('recommended_actions',[])[:4]
    descriptions=actions or ['Уточнить содержание раздела вместе с компанией.','Разместить подтверждённые условия и доступный способ обращения.']
    if number%3==1:descriptions=list(reversed(descriptions))
    rows=''.join(f'<article><span>{i+1:02d}</span><h3>{e(str(text))}</h3><p>Предлагаемая структура. Содержание нужно согласовать.</p></article>' for i,text in enumerate(descriptions))
    first_section=f'<section id="details" class="details"><div class="section-title"><span>01 / {e(first)}</span><h2>{niche}</h2><p>Информация из сохранённой карточки компании.</p></div><dl>{fact_rows}</dl></section>'
    second_section=f'<section id="approach" class="approach"><div class="section-title"><span>02 / {e(second)}</span><h2>{e(second)}</h2></div><div class="steps">{rows}</div></section>'
    sections=[first_section,second_section]
    if number%2 or any('contact' in str(x).casefold() or 'контакт' in str(x).casefold() for x in data.get('gaps',[])):sections.reverse()
    mark=f'<div class="identity"><span>{niche}</span><b>{company}</b><small>{city or "Географию нужно уточнить"}</small></div>'
    hero=f'<section class="hero"><div class="intro"><p class="eyebrow">{niche}{" · "+city if city else ""}</p><h1>{company}</h1><p class="lead">{e(first)} и контактная информация компании.</p><a class="button primary" href="{e(href,quote=True)}">{e(cta)}</a></div>{mark}</section>'
    if key=='retail':hero=f'<section class="hero"><div class="intro"><p class="eyebrow">{niche}</p><h1>{company}</h1><a class="button primary" href="#details">Открыть направления</a></div><div class="catalog"><span>Направление из карточки</span><h2>{niche}</h2><p>Каталог товаров появится после получения данных компании.</p></div></section>'
    if key=='industrial':hero=f'<section class="hero"><div class="intro"><p class="eyebrow">{niche}</p><h1>{company}</h1><a class="button primary" href="{e(href,quote=True)}">Передать запрос</a></div><dl class="spec">{fact_rows}</dl></section>'
    if key=='hospitality':hero=f'<section class="hero"><div class="intro"><p class="eyebrow">{city or niche}</p><h1>{company}</h1><a class="button primary" href="{e(href,quote=True)}">Уточнить размещение</a></div><div class="photo-placeholder"><span>Фотография места</span><p>Добавляется владельцем. Реальных фотографий в источнике нет.</p></div></section>'
    page=f'''<!doctype html><html lang="ru"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><meta http-equiv="Content-Security-Policy" content="default-src 'none'; style-src 'self'; img-src 'self' data:; base-uri 'none'; form-action 'none'"><title>{company} — концепция Sitecta</title><link rel="stylesheet" href="styles.css"></head><body class="{key}"><div class="notice">Демонстрационная концепция · факты требуют проверки перед публикацией</div><header><a class="brand" href="#top">{company}</a><nav><a href="#details">{e(first)}</a><a href="#approach">{e(second)}</a><a href="#contact">Контакты</a></nav></header><main id="top">{hero}{''.join(sections)}{evidence}<section id="contact" class="contact"><span>Следующий шаг</span><h2>{e(cta)}</h2><p>{company}{' · '+city if city else ''}</p><a class="button primary" href="{e(href,quote=True)}">{e(contact or 'Контактные данные нужно уточнить')}</a></section></main><footer>Sitecta · локальная концепция · {e(f['domain'])}</footer></body></html>'''
    themes={'editorial':('#f6f3ec','#272921','#60704a'),'commercial':('#f8fafc','#172637','#2452c5'),'premium':('#f6f0e7','#3b3029','#8b603f'),'industrial':('#14222c','#f4f6f7','#d7ac52'),'local':('#f5f7f1','#1d3930','#216a50'),'retail':('#fffaf2','#242832','#a54424'),'hospitality':('#f1eee4','#273e36','#507466'),'professional':('#f4f2ee','#232f45','#495e85'),'utility':('#f1f5f7','#14262f','#086a7f'),'promo':('#f8eacf','#241d2d','#934431')}
    bg,fg,accent=themes[key]
    css=f''':root{{--bg:{bg};--fg:{fg};--accent:{accent};--border:color-mix(in srgb,var(--fg) 20%,transparent)}}*{{box-sizing:border-box}}html{{scroll-behavior:smooth;scroll-padding-top:24px}}body{{margin:0;background:var(--bg);color:var(--fg);font:16px/1.6 'Segoe UI',Arial,sans-serif}}h1,h2,h3,p{{margin-top:0}}h1,h2{{font-family:{font}}}a{{color:inherit;text-underline-offset:5px}}a:focus-visible{{outline:3px solid var(--accent);outline-offset:5px}}.notice{{padding:10px 24px;background:var(--fg);color:var(--bg);font-size:12px;text-align:center}}header,main,footer{{max-width:1240px;margin:auto;padding-left:40px;padding-right:40px}}header{{display:flex;align-items:center;justify-content:space-between;gap:24px;padding-top:24px;padding-bottom:24px;border-bottom:1px solid var(--border)}}.brand{{font-weight:700;text-decoration:none;max-width:44%;overflow-wrap:anywhere}}nav{{display:flex;gap:24px;font-size:14px}}.hero{{display:grid;grid-template-columns:1.1fr .9fr;gap:64px;align-items:center;padding:64px 0}}h1{{font-size:clamp(36px,5vw,70px);line-height:1.1;letter-spacing:-.035em;overflow-wrap:anywhere;margin:20px 0}}h2{{font-size:clamp(28px,3vw,42px);line-height:1.2}}h3{{font-size:19px;line-height:1.4}}.eyebrow,.section-title>span,.contact>span{{font-size:13px;font-weight:600;color:var(--accent)}}.lead{{font-size:19px;max-width:560px}}.button{{display:inline-flex;min-height:46px;align-items:center;padding:10px 20px;text-decoration:none;border:1px solid var(--accent);border-radius:4px;max-width:100%;overflow-wrap:anywhere}}.primary{{background:var(--accent);color:var(--bg)}}.identity,.catalog,.photo-placeholder{{padding:36px;border:1px solid var(--border);min-height:300px;display:flex;flex-direction:column;justify-content:space-between;background:color-mix(in srgb,var(--accent) 8%,var(--bg))}}.identity b{{font-size:32px;line-height:1.25;overflow-wrap:anywhere}}.identity small{{font-size:15px}}.details,.approach{{border-top:1px solid var(--border);padding:48px 0;display:grid;grid-template-columns:1fr 1.5fr;gap:48px}}dl{{margin:0}}dl>div{{padding:18px 0;border-bottom:1px solid var(--border)}}dt{{font-size:13px;opacity:.8}}dd{{margin:6px 0 0;font-size:20px;overflow-wrap:anywhere}}.steps{{display:grid;gap:16px}}article{{padding:20px 0;border-bottom:1px solid var(--border)}}article>span{{color:var(--accent);font-size:13px}}article p{{font-size:14px;margin-bottom:0}}.audit{{padding:24px;border:1px solid var(--border);font-size:14px}}.contact{{padding:56px 0}}footer{{padding-top:24px;padding-bottom:24px;border-top:1px solid var(--border);font-size:13px}}.photo-placeholder{{border-style:dashed;justify-content:center;min-height:360px}}.photo-placeholder span{{font-size:24px}}.photo-placeholder p{{max-width:260px}}.industrial h1{{text-transform:uppercase;font-size:clamp(36px,4vw,58px)}}.industrial .steps{{grid-template-columns:1fr 1fr}}.industrial .spec{{border-top:4px solid var(--accent);padding:24px;background:color-mix(in srgb,var(--bg) 90%,white)}}.retail .hero{{grid-template-columns:1fr 1fr}}.retail .details{{display:block}}.retail dl{{display:grid;grid-template-columns:repeat(3,1fr);gap:24px}}.premium .hero{{grid-template-columns:1.4fr .6fr}}.premium .identity{{border-width:0 0 0 1px;background:transparent}}.editorial .hero{{grid-template-columns:1.6fr .7fr}}.editorial .identity{{min-height:250px;border:none;border-left:1px solid var(--border)}}.commercial .identity{{min-height:220px}}.local .hero{{grid-template-columns:1fr 1fr}}.local .identity{{border-top:6px solid var(--accent)}}.hospitality .hero{{grid-template-columns:.85fr 1.15fr}}.professional .hero{{display:block;max-width:850px}}.professional .identity{{display:none}}.professional .approach{{grid-template-columns:1fr 2fr}}.utility .hero{{gap:24px;padding:40px 0}}.utility .identity{{min-height:220px}}.utility .details{{grid-template-columns:1fr 2fr}}.promo .hero{{display:block}}.promo h1{{font-size:clamp(48px,8vw,100px);font-weight:800}}.promo .identity{{display:none}}@media(max-width:760px){{header,main,footer{{padding-left:20px;padding-right:20px}}header{{flex-wrap:wrap}}.brand{{max-width:100%}}nav{{gap:16px;flex-wrap:wrap;font-size:13px}}.hero,.details,.approach{{grid-template-columns:1fr!important;gap:24px}}.hero{{padding:36px 0}}.identity{{min-height:200px}}.steps,.retail dl{{grid-template-columns:1fr!important}}.photo-placeholder{{min-height:220px}}.contact{{padding:36px 0}}}}@media(prefers-reduced-motion:reduce){{html{{scroll-behavior:auto}}}}'''
    return page,css
