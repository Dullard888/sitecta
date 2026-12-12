from __future__ import annotations

import re
from pathlib import Path
from typing import Any

from openpyxl import load_workbook

from .db import connect, get_lead, set_crm_status, set_note, assign_lead, set_deal_amount
from .exporter import STATUS_DB_TO_RU

RU_TO_DB = {v: k for k, v in STATUS_DB_TO_RU.items()}


def _plain_status(value: Any) -> str:
    text = str(value or "").strip()
    text = re.sub(r"^[●•]\s*", "", text)
    text = re.sub(r"\s*▾\s*$", "", text).strip()
    return text


def import_xlsx_crm(path: str | Path, *, user_id: str | None = None) -> dict[str, int]:
    """Import only CRM/user-editable fields from our own Excel export.

    Scanner-derived fields are never trusted from Excel, so importing a workbook
    cannot overwrite scores/contacts/site analysis.
    """
    wb = load_workbook(Path(path), read_only=True, data_only=False)
    ws = wb["Лиды"] if "Лиды" in wb.sheetnames else wb.active
    headers = {str(cell.value or "").strip(): idx + 1 for idx, cell in enumerate(ws[1])}

    def column(*names: str) -> int | None:
        return next((headers[name] for name in names if name in headers), None)

    id_col = column("Идентификатор", "ID")
    status_col = column("Статус")
    if id_col is None or status_col is None:
        raise ValueError("Это не экспорт Sitecta: нет колонок «Идентификатор» и «Статус»")

    con = connect()
    changed = 0; skipped = 0; errors = 0
    try:
        for r in range(2, ws.max_row + 1):
            try:
                lead_id = ws.cell(r, id_col).value
                if lead_id in (None, ""):
                    continue
                lead = get_lead(con, int(lead_id))
                if not lead:
                    skipped += 1; continue
                status_ru = _plain_status(ws.cell(r, status_col).value)
                status = RU_TO_DB.get(status_ru)
                row_changed = False
                if status and status != lead["status"]:
                    set_crm_status(con, int(lead_id), status, user_id=user_id)
                    row_changed = True
                if "Заметка" in headers:
                    note = str(ws.cell(r, headers["Заметка"]).value or "").strip()
                    if note != str(lead["note"] or ""):
                        set_note(con, int(lead_id), note); row_changed = True
                assigned_col = column("Ответственный", "Назначен")
                if assigned_col is not None:
                    assigned = str(ws.cell(r, assigned_col).value or "").strip() or None
                    if assigned != (lead["assigned_to"] or None):
                        assign_lead(con, int(lead_id), assigned); row_changed = True
                if "Сумма сделки" in headers:
                    raw_amount = ws.cell(r, headers["Сумма сделки"]).value
                    if raw_amount not in (None, ""):
                        amount = float(raw_amount)
                        if lead["deal_amount"] is None or float(lead["deal_amount"]) != amount:
                            set_deal_amount(con, int(lead_id), amount, user_id=user_id); row_changed = True
                due_col = column("Следующий контакт", "След. контакт")
                if due_col is not None:
                    raw_due = ws.cell(r, due_col).value
                    due = str(raw_due or "").strip() or None
                    if due != (lead["next_contact_at"] or None):
                        con.execute("UPDATE leads SET next_contact_at=? WHERE rowid=?", (due, int(lead_id))); con.commit(); row_changed=True
                changed += int(row_changed)
            except Exception:
                errors += 1
    finally:
        con.close(); wb.close()
    return {"changed": changed, "skipped": skipped, "errors": errors}
