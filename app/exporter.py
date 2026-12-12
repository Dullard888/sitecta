from __future__ import annotations

import csv
from datetime import datetime
from pathlib import Path

from openpyxl import Workbook
from openpyxl.formatting.rule import FormulaRule, ColorScaleRule
from openpyxl.styles import Alignment, Border, Font, PatternFill, Side
from openpyxl.utils import get_column_letter
from openpyxl.worksheet.datavalidation import DataValidation

from .config import settings
from .db import json_value

STATUS_DB_TO_RU = {
    "NEW": "Новый", "ENRICHING": "Обогащение", "ANALYZED": "Проанализирован",
    "REJECTED": "Не подходит", "FIT": "Подходит", "HOT": "Горячий",
    "DEMO_CREATED": "Демо создано", "READY_TO_CONTACT": "Готов к контакту",
    "CONTACTED": "Связались", "REPLIED": "Ответил", "INTERESTED": "Интерес",
    "CALL_SCHEDULED": "Созвон назначен", "PROPOSAL_SENT": "Предложение отправлено",
    "WON": "Договорились", "LOST": "Сделка проиграна", "DO_NOT_CONTACT": "Не связываться",
    "new": "Новый",
    "selected": "Отобран",
    "work": "В работу",
    "called": "Позвонил",
    "no_answer": "Не ответил",
    "callback": "Перезвонить",
    "interested": "Интерес",
    "proposal": "КП отправлено",
    "negotiation": "Переговоры",
    "sold": "Договорились",
    "rejected": "Отказ",
    "junk": "Мусор",
}

STATUS_DISPLAY = {label: f"●  {label}  ▾" for label in STATUS_DB_TO_RU.values()}
STATUS_OPTIONS = [STATUS_DISPLAY[x] for x in (
    "Новый", "Отобран", "В работу", "Позвонил", "Не ответил", "Перезвонить",
    "Интерес", "КП отправлено", "Переговоры", "Договорились", "Отказ", "Мусор"
)]
STATUS_COLORS = {
    STATUS_DISPLAY["Новый"]: "EAF2FF",
    STATUS_DISPLAY["Отобран"]: "DCEBFF",
    STATUS_DISPLAY["В работу"]: "E2E8FF",
    STATUS_DISPLAY["Позвонил"]: "FFF0BF",
    STATUS_DISPLAY["Не ответил"]: "F7E6B5",
    STATUS_DISPLAY["Перезвонить"]: "FFE1A8",
    STATUS_DISPLAY["Интерес"]: "DCF3E5",
    STATUS_DISPLAY["КП отправлено"]: "CFEED8",
    STATUS_DISPLAY["Переговоры"]: "C4E9D0",
    STATUS_DISPLAY["Договорились"]: "AEE3BE",
    STATUS_DISPLAY["Отказ"]: "F4CCCC",
    STATUS_DISPLAY["Мусор"]: "E7E7E7",
}
STATUS_FONT_COLORS = {k: "334155" for k in STATUS_COLORS}
STATUS_FONT_COLORS[STATUS_DISPLAY["Договорились"]] = "176A3A"
STATUS_FONT_COLORS[STATUS_DISPLAY["Отказ"]] = "8A2F2F"
STATUS_FONT_COLORS[STATUS_DISPLAY["Мусор"]] = "666666"

HEADERS = [
    "Идентификатор", "Оценка", "Статус", "Домен", "Компания", "Ниша", "Город",
    "Телефоны", "Эл. почта", "Telegram", "ВКонтакте", "MAX",
    "Потребность", "Бюджет", "Контакты", "Активность сайта", "Состояние дизайна", "Бизнес-потенциал", "Оценка модели", "Ответственный", "Следующий контакт", "Сумма сделки",
    "Причины", "Что сказать", "Заметка", "Ссылка", "Снимок для компьютера", "Снимок для телефона", "Скорость страницы", "Дата сканирования",
]


def _status_label(value: str | None) -> str:
    plain = STATUS_DB_TO_RU.get(str(value or "new"), str(value or "Новый"))
    return STATUS_DISPLAY.get(plain, f"●  {plain}  ▾")


def _row_values(r):
    ps = "/".join(str(r[k]) if r[k] is not None else "-" for k in (
        "pagespeed_performance", "pagespeed_accessibility", "pagespeed_best_practices", "pagespeed_seo"
    ))
    return [
        r["id"], r["rank_score"], _status_label(r["status"]), r["domain"],
        r["company"] or r["title"] or "", r["niche"] or "", r["city"] or "",
        " | ".join(json_value(r, "phones_json", [])),
        " | ".join(json_value(r, "emails_json", [])),
        " | ".join(json_value(r, "telegram_json", [])),
        " | ".join(json_value(r, "vk_json", [])),
        " | ".join(json_value(r, "max_json", [])),
        r["need_score"], r["money_score"], r["contact_score"], r["alive_score"], r["design_score"], r["business_score"],
        r["model_score"] if r["model_score"] is not None else "",
        r["assigned_to"] or "", r["next_contact_at"] or "", r["deal_amount"] if r["deal_amount"] is not None else "",
        " | ".join(json_value(r, "reasons_json", [])),
        " | ".join(json_value(r, "pitch_json", [])),
        r["note"] or "", r["final_url"] or "",
        r["desktop_screenshot_path"] or "", r["mobile_screenshot_path"] or "",
        ps, r["scanned_at"],
    ]


def _file_hyperlink(path_value: str) -> str | None:
    if not path_value:
        return None
    try:
        return Path(path_value).resolve().as_uri()
    except Exception:
        return None


def export_xlsx(rows, path: str | Path | None = None) -> Path:
    rows = list(rows)
    if path is None:
        path = settings.exports_dir / f"leads_{datetime.now().strftime('%Y%m%d_%H%M%S')}.xlsx"
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)

    wb = Workbook()
    ws = wb.active
    ws.title = "Лиды"
    ws.append(HEADERS)

    header_fill = PatternFill("solid", fgColor="172033")
    header_font = Font(color="FFFFFF", bold=True, size=11)
    thin = Side(style="thin", color="D9E1F2")
    border = Border(bottom=thin)

    for cell in ws[1]:
        cell.font = header_font
        cell.fill = header_fill
        cell.alignment = Alignment(horizontal="center", vertical="center", wrap_text=True)
    ws.row_dimensions[1].height = 28

    for r in rows:
        ws.append(_row_values(r))

    # Practical CRM layout first; long diagnostic columns stay to the right.
    widths = [7,10,22,27,32,18,18,25,30,26,26,26,9,9,9,9,9,9,9,18,20,16,55,55,34,42,25,25,20,22]
    for i, width in enumerate(widths, 1):
        ws.column_dimensions[get_column_letter(i)].width = width

    ws.freeze_panes = "D2"
    ws.sheet_view.showGridLines = False
    last_row = max(2, ws.max_row)

    # IMPORTANT FOR EXCEL COMPATIBILITY:
    # Do not create an OOXML "Table" object here. Some desktop Microsoft Excel
    # builds repaired openpyxl-generated table1.xml and removed the Table and its
    # AutoFilter. We only need ordinary worksheet filtering, which is much more
    # robust and gives the same user-facing filter arrows on the header row.
    ws.auto_filter.ref = f"A1:AD{last_row}"

    # CRM dropdown source lives on THIS SAME worksheet in a hidden helper column.
    # This avoids two failure modes seen in real desktop Excel:
    #   1) cross-sheet Data Validation references being repaired/removed;
    #   2) inline comma-separated lists behaving differently across locales.
    # The user never sees this helper column.
    helper_col = 32  # AF
    helper_letter = get_column_letter(helper_col)
    ws.cell(1, helper_col, "__CRM_STATUS_OPTIONS__")
    for idx, label in enumerate(STATUS_OPTIONS, start=2):
        ws.cell(idx, helper_col, label)
    ws.column_dimensions[helper_letter].hidden = True

    status_formula = f"=${helper_letter}$2:${helper_letter}${len(STATUS_OPTIONS) + 1}"
    dv = DataValidation(type="list", formula1=status_formula, allow_blank=False)
    dv.error = "Выбери статус из выпадающего списка"
    dv.errorTitle = "Неверный статус"
    dv.prompt = "Кликни по цветному статусу и выбери значение из списка"
    dv.promptTitle = "Этап воронки"
    dv.showErrorMessage = True
    # No floating tooltip on every selection: the permanent ▾ in the cell already
    # communicates that this is an interactive dropdown.
    dv.showInputMessage = False
    # In OOXML/openpyxl this flag is inverted: False means the dropdown arrow is shown.
    dv.showDropDown = False
    ws.add_data_validation(dv)
    dv.add(f"C2:C{last_row}")

    # Status colors follow the dropdown value.
    status_border = Border(
        left=Side(style="medium", color="FFFFFF"),
        right=Side(style="medium", color="FFFFFF"),
        top=Side(style="medium", color="FFFFFF"),
        bottom=Side(style="medium", color="FFFFFF"),
    )
    for label, color in STATUS_COLORS.items():
        ws.conditional_formatting.add(
            f"C2:C{last_row}",
            FormulaRule(
                formula=[f'$C2="{label}"'],
                fill=PatternFill("solid", fgColor=color),
                font=Font(bold=True, color=STATUS_FONT_COLORS[label]),
                border=status_border,
            ),
        )

    # High score = greener, weak = redder.
    ws.conditional_formatting.add(
        f"B2:B{last_row}",
        ColorScaleRule(
            start_type="num", start_value=0, start_color="F4CCCC",
            mid_type="num", mid_value=55, mid_color="FFF2CC",
            end_type="num", end_value=100, end_color="C6EFCE",
        ),
    )

    for row_idx in range(2, ws.max_row + 1):
        # Skip hidden helper rows? They only occupy AA, but rows 2..7 overlap normal
        # lead rows; formatting A:W is still exactly what we want.
        ws.row_dimensions[row_idx].height = 34
        for col_idx in range(1, 31):
            cell = ws.cell(row_idx, col_idx)
            cell.alignment = Alignment(vertical="top", wrap_text=True)
            cell.border = border

        ws.cell(row_idx, 2).font = Font(bold=True)
        status_cell = ws.cell(row_idx, 3)
        status_cell.alignment = Alignment(horizontal="center", vertical="center", wrap_text=False)
        status_cell.border = status_border
        status_cell.font = Font(
            bold=True,
            size=10,
            color=STATUS_FONT_COLORS.get(status_cell.value, "334155"),
        )
        if status_cell.value in STATUS_COLORS:
            status_cell.fill = PatternFill("solid", fgColor=STATUS_COLORS[status_cell.value])

        # Clickable website.
        url_cell = ws.cell(row_idx, 26)
        if url_cell.value:
            url_cell.hyperlink = str(url_cell.value)
            url_cell.style = "Hyperlink"

        # Clickable screenshot cells with compact text instead of absolute paths.
        for col_idx, label in ((27, "Открыть desktop"), (28, "Открыть mobile")):
            cell = ws.cell(row_idx, col_idx)
            link = _file_hyperlink(str(cell.value or ""))
            if link:
                cell.value = label
                cell.hyperlink = link
                cell.style = "Hyperlink"

        # First messenger link is clickable even if there are several separated by |.
        for col_idx in (10, 11, 12):
            cell = ws.cell(row_idx, col_idx)
            if cell.value:
                first = str(cell.value).split(" | ", 1)[0]
                if first.startswith("http"):
                    cell.hyperlink = first
                    cell.style = "Hyperlink"

    # No visible status legend: every lead's Status cell itself is the control.
    # The helper list in AA is hidden and only exists to back Data Validation.

    wb.save(path)
    return path


def export_csv(rows, path: str | Path) -> Path:
    rows = list(rows)
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", newline="", encoding="utf-8-sig") as fh:
        w = csv.writer(fh)
        w.writerow(HEADERS)
        for r in rows:
            w.writerow(_row_values(r))
    return path
