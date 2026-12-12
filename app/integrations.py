from __future__ import annotations

import json
import httpx
from .config import settings
from .db import connect


def _payload(row) -> dict:
    def j(key):
        try: return json.loads(row[key] or "[]")
        except Exception: return []
    return {
        "domain": row["domain"], "url": row["final_url"], "company": row["company"] or row["title"],
        "city": row["city"], "niche": row["niche"], "score": row["rank_score"],
        "need_score": row["need_score"], "money_score": row["money_score"],
        "contact_score": row["contact_score"], "alive_score": row["alive_score"],
        "phones": j("phones_json"), "emails": j("emails_json"), "status": row["status"],
    }


async def push_generic(row, url: str | None = None) -> dict:
    if settings.investor_demo: raise ValueError('Внешняя передача отключена в демонстрационном режиме.')
    url = (url or settings.generic_webhook_url).strip()
    if not url: raise ValueError("Не указан адрес универсального вебхука")
    async with httpx.AsyncClient(timeout=20) as c:
        r = await c.post(url, json=_payload(row)); r.raise_for_status()
        return {"status_code": r.status_code, "body": r.text[:1000]}


async def push_bitrix(row, webhook_url: str | None = None) -> dict:
    if settings.investor_demo: raise ValueError('Внешняя передача отключена в демонстрационном режиме.')
    base = (webhook_url or settings.bitrix_webhook_url).rstrip("/")
    if not base: raise ValueError("Не указан адрес вебхука Битрикс24")
    p = _payload(row)
    # Universal CRM API: Lead entityTypeId=1.
    fields = {"title": f"Sitecta: {p['company'] or p['domain']}", "sourceId": "WEB", "comments": f"{p['url']}\nОценка: {p['score']}\nНиша: {p['niche']}\nГород: {p['city']}"}
    fm = []
    for x in p["phones"][:3]: fm.append({"typeId": "PHONE", "value": x, "valueType": "WORK"})
    for x in p["emails"][:3]: fm.append({"typeId": "EMAIL", "value": x, "valueType": "WORK"})
    if fm: fields["fm"] = fm
    async with httpx.AsyncClient(timeout=20) as c:
        r = await c.post(f"{base}/crm.item.add.json", json={"entityTypeId": 1, "fields": fields}); r.raise_for_status()
        return r.json()


async def push_amocrm(row) -> dict:
    if settings.investor_demo: raise ValueError('Внешняя передача отключена в демонстрационном режиме.')
    if not settings.amocrm_base_url or not settings.amocrm_access_token:
        raise ValueError("Не указаны адрес amoCRM или токен доступа")
    p = _payload(row)
    lead = {"name": f"Sitecta: {p['company'] or p['domain']}", "_embedded": {"contacts": []}}
    contact = {"name": p["company"] or p["domain"], "custom_fields_values": []}
    if p["phones"]:
        contact["custom_fields_values"].append({"field_code": "PHONE", "values": [{"value": x, "enum_code": "WORK"} for x in p["phones"][:3]]})
    if p["emails"]:
        contact["custom_fields_values"].append({"field_code": "EMAIL", "values": [{"value": x, "enum_code": "WORK"} for x in p["emails"][:3]]})
    lead["_embedded"]["contacts"].append(contact)
    headers = {"Authorization": f"Bearer {settings.amocrm_access_token}"}
    async with httpx.AsyncClient(timeout=20, headers=headers) as c:
        r = await c.post(f"{settings.amocrm_base_url}/api/v4/leads/complex", json=[lead]); r.raise_for_status()
        return r.json()


def log_integration(domain: str, target: str, status: str, response: dict, external_id: str | None = None) -> None:
    con = connect()
    try:
        con.execute("INSERT INTO integration_log(domain,target,external_id,status,response_json) VALUES(?,?,?,?,?)",
                    (domain, target, external_id, status, json.dumps(response, ensure_ascii=False)))
        con.commit()
    finally: con.close()
