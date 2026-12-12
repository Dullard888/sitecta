from __future__ import annotations

import asyncio
import html
import json
import logging
import threading
from datetime import datetime, timezone
from pathlib import Path

from aiogram import Bot, Dispatcher, F, Router, types
from aiogram.exceptions import TelegramBadRequest
from aiogram.filters import Command, CommandStart
from aiogram.types import InlineKeyboardButton, InlineKeyboardMarkup, FSInputFile

from .config import settings
from .db import (
    connect, create_batch, get_lead, json_value, last_batch_id, set_note, stats, top_leads,
    set_crm_status, analytics_summary, search_leads, add_reminder, due_reminders, mark_reminder_sent,
    lead_history, upsert_team_member, assign_lead, list_team, list_campaigns, get_campaign, create_campaign,
    add_list_rule, remove_list_rule, list_list_rules, team_performance, set_deal_amount,
)
from .exporter import export_xlsx
from .learning import train_and_apply, user_top_leads
from .scanner import run_scan
from .telegram_batch import send_batch
from .concept import generate_concept
from .comparison import make_before_after
from .outreach import build_call_script, build_message
from .diagnostics import run_diagnostics, format_diagnostics
from .license_client import require_license, license_summary
from .cloud_pool import prepare_cloud_pool_file
from .integrations import push_generic, push_bitrix, push_amocrm, log_integration
from .updater import check_update, download_update, launch_installer
from .background import run_background_refresh_forever
from .campaigns import CampaignFilters
from .excel_import import import_xlsx_crm

log = logging.getLogger(__name__)
router = Router()
_scan_task: asyncio.Task | None = None
_scan_cancel_event: asyncio.Event | None = None
_cc_cancel_event: threading.Event | None = None
_scan_progress: dict = {"active": False, "phase": "idle"}


def _allowed(user_id: int) -> bool:
    allowed = set(settings.telegram_allowed_user_ids or ())
    if not allowed and settings.telegram_chat_id:
        allowed = {str(settings.telegram_chat_id)}
    return str(user_id) in allowed


def _merge_scan_progress(payload: dict) -> None:
    global _scan_progress
    merged = dict(_scan_progress)
    merged.update(payload)
    _scan_progress = merged


def _fmt_bytes(value: int | float | None) -> str:
    try:
        n = float(value or 0)
    except Exception:
        n = 0.0
    return f"{n / 1024 / 1024:.1f} МБ"


def _scan_active() -> bool:
    return bool(_scan_task and not _scan_task.done()) or bool(_scan_progress.get("active"))


def main_kb() -> InlineKeyboardMarkup:
    rows = [
        [
            InlineKeyboardButton(text="🆕 Новые 20", callback_data="batch:20"),
            InlineKeyboardButton(text="🆕 Новые 50", callback_data="batch:50"),
            InlineKeyboardButton(text="🆕 Новые 100", callback_data="batch:100"),
        ],
        [
            InlineKeyboardButton(text="▶️ Скан 1 000", callback_data="scan:1000"),
            InlineKeyboardButton(text="▶️ Скан 5 000", callback_data="scan:5000"),
        ],
        [
            InlineKeyboardButton(text="📦 Последняя пачка", callback_data="lastbatch"),
            InlineKeyboardButton(text="📊 Статистика", callback_data="stats"),
        ],
        [
            InlineKeyboardButton(text="✅ Все успешные", callback_data="successful_export"),
            InlineKeyboardButton(text="📥 Excel всей базы", callback_data="export"),
        ],
        [InlineKeyboardButton(text="🧠 Мой рейтинг", callback_data="learn")],
        [
            InlineKeyboardButton(text="🎯 Кампании", callback_data="campaigns"),
            InlineKeyboardButton(text="📈 Воронка", callback_data="analytics"),
        ],
        [
            InlineKeyboardButton(text="🔎 Поиск", callback_data="searchhelp"),
            InlineKeyboardButton(text="🔧 Диагностика", callback_data="diag"),
        ],
        [
            InlineKeyboardButton(text="⬆️ Обновление", callback_data="updatecheck"),
            InlineKeyboardButton(text="🔐 Лицензия", callback_data="licenseinfo"),
        ],
        [InlineKeyboardButton(text="⚙️ Статус сканера", callback_data="scanstatus")],
    ]
    if _scan_active() and _scan_progress.get("phase") != "stopping":
        rows.append([InlineKeyboardButton(text="⛔ Остановить скан", callback_data="scanstop")])
    return InlineKeyboardMarkup(inline_keyboard=rows)


def back_kb(*, refresh_scan: bool = False) -> InlineKeyboardMarkup:
    rows = []
    if refresh_scan:
        rows.append([InlineKeyboardButton(text="🔄 Обновить", callback_data="scanstatus")])
        if _scan_active() and _scan_progress.get("phase") != "stopping":
            rows.append([InlineKeyboardButton(text="⛔ Остановить скан", callback_data="scanstop")])
    rows.append([InlineKeyboardButton(text="🏠 Главное меню", callback_data="menu")])
    return InlineKeyboardMarkup(inline_keyboard=rows)


def detail_kb(lead_id: int) -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(inline_keyboard=[
        [
            InlineKeyboardButton(text="🎯 Отобран", callback_data=f"st:selected:{lead_id}"),
            InlineKeyboardButton(text="🔥 В работу", callback_data=f"st:work:{lead_id}"),
            InlineKeyboardButton(text="📞 Позвонил", callback_data=f"st:called:{lead_id}"),
        ],
        [
            InlineKeyboardButton(text="📵 Не ответил", callback_data=f"st:no_answer:{lead_id}"),
            InlineKeyboardButton(text="⏰ Перезвонить", callback_data=f"st:callback:{lead_id}"),
            InlineKeyboardButton(text="⭐ Интерес", callback_data=f"st:interested:{lead_id}"),
        ],
        [
            InlineKeyboardButton(text="📄 КП", callback_data=f"st:proposal:{lead_id}"),
            InlineKeyboardButton(text="🤝 Переговоры", callback_data=f"st:negotiation:{lead_id}"),
            InlineKeyboardButton(text="💰 Договорились", callback_data=f"st:sold:{lead_id}"),
        ],
        [
            InlineKeyboardButton(text="🚫 Отказ", callback_data=f"st:rejected:{lead_id}"),
            InlineKeyboardButton(text="🗑 Мусор", callback_data=f"st:junk:{lead_id}"),
        ],
        [
            InlineKeyboardButton(text="☎️ Скрипт звонка", callback_data=f"outreach:{lead_id}"),
            InlineKeyboardButton(text="🕘 История", callback_data=f"history:{lead_id}"),
        ],
        [
            InlineKeyboardButton(text="✨ Концепт", callback_data=f"concept:{lead_id}"),
            InlineKeyboardButton(text="🌓 До/после", callback_data=f"compare:{lead_id}"),
        ],
    ])


def _main_text() -> str:
    active = bool(_scan_task and not _scan_task.done())
    if active:
        phase = _scan_progress.get("phase", "starting")
        labels = {
            "commoncrawl_prepare": "подготавливаю приоритетный пул",
            "commoncrawl": "читаю Common Crawl",
            "commoncrawl_priority": "отбираю бизнес-домены по веб-рейтингу",
            "commoncrawl_done": "приоритетный пул готов",
            "cloud_pool": "получаю приоритетные домены с сервера лицензий",
            "browser_check": "проверяю Chromium",
            "browser_install": "устанавливаю Chromium",
            "scan_sites": "сканирую сайты",
            "stopping": "останавливаю текущий проход",
        }
        scanner = f"🟢 Сканер работает: {labels.get(phase, phase)}"
    else:
        scanner = "⚪ Сканер сейчас свободен"
    return (
        "<b>Sitecta</b>\n"
        "Разведка рынка для веб-продаж · кампании и воронка продаж.\n\n"
        f"{scanner}\n\n"
        "Выбери действие:"
    )


def _scan_status_text() -> str:
    p = dict(_scan_progress)
    phase = p.get("phase", "idle")
    active = bool(_scan_task and not _scan_task.done()) or bool(p.get("active"))

    if phase in {"idle", None}:
        return "⚙️ <b>Статус сканера</b>\n\nСкан ещё не запускался."

    if phase == "stopping":
        return (
            "⚙️ <b>Статус сканера</b>\n\n"
            "⛔ <b>Останавливаю текущий проход…</b>\n"
            "Новые домены больше не берутся. Уже начатые запросы спокойно завершаются.\n\n"
            "После остановки бот сам пришлёт частичную пачку найденных лидов. "
            "Если подходящих лидов нет — пришлёт итог с нулём."
        )

    if phase in {"commoncrawl_prepare", "commoncrawl", "commoncrawl_priority", "commoncrawl_done"}:
        found = int(p.get("pool_found", 0) or 0)
        target = int(p.get("pool_target", 0) or 0)
        harmonic_rank = int(p.get("harmonic_rank", 0) or 0)
        target_seen = int(p.get("target_seen", p.get("ru_seen", 0)) or 0)
        rejected_name = int(p.get("rejected_name", 0) or 0)
        priority_extra = ""
        if p.get("pool_mode") == "priority_ranked":
            priority_extra = (
                f"\n🌐 Сейчас глобальный HC rank: <b>{harmonic_rank:,}</b>" if harmonic_rank else ""
            )
            if target_seen or rejected_name:
                priority_extra += f"\n🎯 Целевых доменов встречено: <b>{target_seen:,}</b> · отброшено по имени: <b>{rejected_name:,}</b>"
        read_bytes = int(p.get("read_bytes", 0) or 0)
        total_bytes = int(p.get("total_bytes", 0) or 0)
        release = html.escape(str(p.get("commoncrawl_release") or "определяется…"))
        if total_bytes > 0:
            pct = min(100.0, read_bytes / total_bytes * 100)
            read_line = f"Прочитано архива: <b>{_fmt_bytes(read_bytes)} / {_fmt_bytes(total_bytes)} ({pct:.1f}%)</b>"
        else:
            read_line = f"Прочитано архива: <b>{_fmt_bytes(read_bytes)}</b>"
        cache = "\n✅ Используется уже сохранённый приоритетный пул." if p.get("pool_cached") else ""
        if p.get("pool_mode") == "priority_ranked":
            stage_title = "🌐 <b>Этап: рейтинг Common Crawl → целевые домены</b>\n"
            hint = "\n<i>Пул идёт не по алфавиту: первыми сохраняются более заметные и нормальные по имени домены.</i>"
        else:
            stage_title = "🌐 <b>Этап: Common Crawl → целевые рынки</b>\n"
            hint = ""
        return (
            "⚙️ <b>Статус сканера</b>\n\n"
            f"{stage_title}"
            f"Релиз: <code>{release}</code>\n"
            f"{read_line}\n"
            f"Приоритетный пул: <b>{found:,}</b>{f' / {target:,}' if target else ''}"
            f"{priority_extra}{cache}{hint}"
        )

    if phase == "cloud_pool":
        return (
            "⚙️ <b>Статус сканера</b>\n\n"
            "☁️ <b>Получаю коммерческий пул доменов</b>\n"
            f"Запрошено: <b>{int(p.get('requested',0) or 0):,}</b>\n"
            "Источник и курсор привязаны к активной лицензии; старые домены повторно не выдаются."
        )

    if phase == "browser_install":
        return (
            "⚙️ <b>Статус сканера</b>\n\n"
            "🎭 <b>Устанавливаю Chromium для Playwright</b>\n"
            "Браузер не был найден. Бот скачивает его автоматически тем же Python-интерпретатором.\n\n"
            "После установки скан продолжится сам."
        )

    if phase == "browser_unavailable":
        return (
            "⚙️ <b>Статус сканера</b>\n\n"
            "⚠️ <b>Chromium сейчас недоступен</b>\n"
            "Скан продолжится без браузерных скриншотов и mobile-render проверки. "
            "HTML, контакты и основной скоринг продолжат работать.\n\n"
            f"<code>{html.escape(str(p.get('browser_error') or ''))}</code>"
        )

    if phase == "browser_check":
        return (
            "⚙️ <b>Статус сканера</b>\n\n"
            "🎭 <b>Проверяю Chromium / Playwright</b>\n"
            "После проверки начнётся анализ сайтов."
        )

    if phase == "scan_sites":
        requested = int(p.get("requested", 0) or 0)
        queued = int(p.get("queued", 0) or 0)
        done = int(p.get("done", 0) or 0)
        ok = int(p.get("ok", 0) or 0)
        failed = int(p.get("failed", 0) or 0)
        skipped = int(p.get("skipped", 0) or 0)
        strong = int(p.get("strong", 0) or 0)
        overall_before = int(p.get("overall_before", 0) or 0)
        overall_estimate = int(p.get("overall_estimate", overall_before + done) or 0)
        cursor_now = int(p.get("cursor_current_bytes", 0) or 0)
        cursor_total = int(p.get("cursor_total_bytes", 0) or 0)
        cursor_pct = (cursor_now / cursor_total * 100) if cursor_total else 0
        pct = (done / requested * 100) if requested else 0
        last_domain = html.escape(str(p.get("last_domain") or "—"))
        resumed = "продолжен с сохранённой позиции" if p.get("cursor_restored") else "начат с начала текущего пула"
        browser_warn = "\n⚠️ Этот проход идёт без Chromium/скриншотов." if p.get("browser_fallback") else ""
        return (
            "⚙️ <b>Статус сканера</b>\n\n"
            f"🔎 <b>Этап: анализ сайтов</b> · проход #{p.get('run_id', '—')}\n"
            f"Текущий проход: <b>{done:,} / {requested:,}</b> ({pct:.1f}%)\n"
            f"Всего записей в базе: <b>≈ {overall_estimate:,}</b> (до прохода {overall_before:,})\n"
            f"Курсор пула: <b>{cursor_pct:.1f}%</b> · {resumed}\n"
            f"Передано в очередь: <b>{queued:,}</b>\n"
            f"✅ OK: <b>{ok:,}</b> · ❌ Fail: <b>{failed:,}</b>\n"
            f"⏭ Skip: <b>{skipped:,}</b> · 🔥 Strong: <b>{strong:,}</b>\n"
            f"Последний: <code>{last_domain}</code>"
            f"{browser_warn}"
        )

    if phase == "cancelled":
        cursor_now = int(p.get("cursor_current_bytes", 0) or 0)
        cursor_total = int(p.get("cursor_total_bytes", 0) or 0)
        cursor_pct = (cursor_now / cursor_total * 100) if cursor_total else 0
        return (
            "⚙️ <b>Последний проход остановлен вручную</b>\n\n"
            f"Проход: #{p.get('run_id', '—')}\n"
            f"Успел проверить: <b>{int(p.get('done', 0) or 0):,}</b>\n"
            f"✅ OK: <b>{int(p.get('ok', 0) or 0):,}</b> · ❌ Fail: <b>{int(p.get('failed', 0) or 0):,}</b>\n"
            f"🔥 Подходящих: <b>{int(p.get('strong', 0) or 0):,}</b>\n"
            f"📍 Безопасный курсор сохранён на <b>{cursor_pct:.1f}%</b>."
        )

    if phase == "complete":
        cursor_now = int(p.get("cursor_current_bytes", 0) or 0)
        cursor_total = int(p.get("cursor_total_bytes", 0) or 0)
        cursor_pct = (cursor_now / cursor_total * 100) if cursor_total else 0
        return (
            "⚙️ <b>Последний проход завершён</b>\n\n"
            f"Проход: #{p.get('run_id', '—')}\n"
            f"Готово: <b>{int(p.get('done', 0) or 0):,}</b>\n"
            f"✅ OK: <b>{int(p.get('ok', 0) or 0):,}</b> · ❌ Fail: <b>{int(p.get('failed', 0) or 0):,}</b>\n"
            f"🔥 Strong: <b>{int(p.get('strong', 0) or 0):,}</b>\n"
            f"📍 Курсор сохранён на <b>{cursor_pct:.1f}%</b> текущего пула.\n"
            "Следующий проход продолжит отсюда, а не пойдёт заново с первой строки."
        )

    if phase == "error":
        return (
            "⚙️ <b>Сканер остановлен с ошибкой</b>\n\n"
            f"<code>{html.escape(str(p.get('error') or 'Неизвестная ошибка'))}</code>"
        )

    return f"⚙️ <b>Статус сканера</b>\n\nЭтап: <code>{html.escape(str(phase))}</code>\nАктивен: {'да' if active else 'нет'}"


async def _edit_panel(message: types.Message, text: str, reply_markup: InlineKeyboardMarkup | None = None) -> None:
    try:
        await message.edit_text(
            text,
            parse_mode="HTML",
            reply_markup=reply_markup,
            disable_web_page_preview=True,
        )
    except TelegramBadRequest as exc:
        if "message is not modified" not in str(exc).lower():
            raise


def _status_ru(value: str | None) -> str:
    return {
        "new": "Новый", "selected": "Отобран", "work": "В работу", "called": "Позвонил",
        "no_answer": "Не ответил", "callback": "Перезвонить", "interested": "Интерес",
        "proposal": "КП отправлено", "negotiation": "Переговоры", "sold": "Договорились",
        "rejected": "Отказ", "junk": "Мусор",
    }.get(str(value or "new"), str(value or "Новый"))


def _detail_text(row, *, compact: bool = False) -> str:
    phones = json_value(row, "phones_json", [])
    emails = json_value(row, "emails_json", [])
    reasons = json_value(row, "reasons_json", [])
    pitch = json_value(row, "pitch_json", [])
    reason_limit = 4 if compact else 8
    pitch_limit = 2 if compact else 5
    text = (
        f"🔥 <b>#{row['id']} · {row['rank_score']}/100</b>\n"
        f"<a href=\"{html.escape(row['final_url'] or '')}\">{html.escape(row['domain'])}</a>\n"
        f"{html.escape((row['company'] or row['title'] or '')[:120])}\n\n"
        f"🧩 Потребность {row['need_score']} · 💰 Бюджет {row['money_score']} · ☎️ Контакты {row['contact_score']} · ❤️ Активность {row['alive_score']}\n"
        f"🎨 Дизайн {row['design_score']} · 💼 Бизнес {row['business_score']} · 🏷 {html.escape(row['niche'] or 'другое')}"
        + (f" · 📍 {html.escape(row['city'])}" if row['city'] else "")
        + f"\n📌 <b>{html.escape(_status_ru(row['status']))}</b>\n"
        f"☎️ {html.escape(', '.join(phones[:3]) or '—')}\n"
        f"✉️ {html.escape(', '.join(emails[:2]) or '—')}\n\n"
        f"<b>Почему:</b>\n" + "\n".join("• " + html.escape(x) for x in reasons[:reason_limit])
        + (("\n\n<b>Заход:</b>\n" + "\n".join("• " + html.escape(x) for x in pitch[:pitch_limit])) if pitch else "")
        + ((f"\n\n📝 {html.escape(row['note'][:220])}") if row['note'] else "")
    )
    return text[:980 if compact else 3900]


async def _send_detail(bot: Bot, chat_id: int, row):
    shot = row["desktop_screenshot_path"] or row["mobile_screenshot_path"]
    if shot and Path(shot).exists():
        # Telegram photo captions are limited to 1024 chars. Keep the whole card in ONE
        # message instead of sending a second duplicate text message.
        await bot.send_photo(
            chat_id,
            FSInputFile(shot),
            caption=_detail_text(row, compact=True),
            parse_mode="HTML",
            reply_markup=detail_kb(row["id"]),
        )
    else:
        await bot.send_message(
            chat_id,
            _detail_text(row),
            parse_mode="HTML",
            disable_web_page_preview=True,
            reply_markup=detail_kb(row["id"]),
        )


@router.message(CommandStart())
async def start(message: types.Message):
    if not _allowed(message.from_user.id):
        return
    await message.answer(_main_text(), parse_mode="HTML", reply_markup=main_kb())


@router.callback_query(F.data == "menu")
async def menu_cb(cb: types.CallbackQuery):
    if not _allowed(cb.from_user.id):
        return
    await cb.answer()
    await _edit_panel(cb.message, _main_text(), main_kb())


@router.message(Command(commands=["lead", "lid"]))
async def lead_cmd(message: types.Message):
    if not _allowed(message.from_user.id):
        return
    parts = (message.text or "").split(maxsplit=1)
    if len(parts) < 2:
        await message.answer("Использование: <code>/lid 123</code> или <code>/lead site.ru</code>", parse_mode="HTML")
        return
    con = connect(); row = get_lead(con, parts[1].strip()); con.close()
    if not row:
        await message.answer("Лид не найден.")
        return
    await _send_detail(message.bot, message.chat.id, row)


@router.message(Command("note"))
async def note_cmd(message: types.Message):
    if not _allowed(message.from_user.id):
        return
    parts = (message.text or "").split(maxsplit=2)
    if len(parts) < 3:
        await message.answer("Использование: <code>/note 123 текст заметки</code>", parse_mode="HTML")
        return
    con = connect(); row = set_note(con, parts[1], parts[2]); con.close()
    await message.answer("✅ Заметка сохранена." if row else "Лид не найден.")


@router.callback_query(F.data.startswith("batch:"))
async def batch_cb(cb: types.CallbackQuery):
    if not _allowed(cb.from_user.id):
        return
    n = max(1, min(100, int(cb.data.split(":")[1])))
    con = connect()
    rows = top_leads(con, n, settings.batch_min_score, status="new", dedupe=True, unseen_only=True)
    if not rows:
        con.close()
        await cb.answer("Нет новых непоказанных лидов под фильтр", show_alert=True)
        return
    batch_id = create_batch(con, rows, f"Новые непоказанные лиды — {len(rows)}", settings.batch_min_score)
    con.close()
    await cb.answer(f"Пачка #{batch_id} готовится")
    await send_batch(cb.bot, cb.message.chat.id, batch_id)


@router.callback_query(F.data == "lastbatch")
async def last_batch(cb: types.CallbackQuery):
    if not _allowed(cb.from_user.id):
        return
    con = connect(); bid = last_batch_id(con); con.close()
    if not bid:
        await cb.answer("Пачек пока нет", show_alert=True)
        return
    await cb.answer(f"Пачка #{bid}")
    await send_batch(cb.bot, cb.message.chat.id, bid)


async def _progress(p: dict):
    p = dict(p)
    if p.get("phase") is None:
        p["phase"] = "scan_sites"
    # Keep the visible state on "stopping" while in-flight browser/network work
    # winds down. The final cancelled payload is allowed through.
    if (
        _scan_cancel_event is not None
        and _scan_cancel_event.is_set()
        and not p.get("finished")
    ):
        p["phase"] = "stopping"
        p["cancel_requested"] = True
    p["active"] = not bool(p.get("finished"))
    _merge_scan_progress(p)


def _campaign_scan_tlds(campaign_id: int | None) -> tuple[str, ...]:
    if campaign_id is None:
        return tuple(settings.target_tlds)
    try:
        con = connect()
        try:
            row = con.execute("SELECT filters_json FROM campaigns WHERE id=?", (int(campaign_id),)).fetchone()
        finally:
            con.close()
        data = json.loads(row[0] or "{}") if row else {}
        values = data.get("tlds") or settings.target_tlds
        return tuple(str(x).strip().lower().lstrip(".") for x in values if str(x).strip())
    except Exception:
        return tuple(settings.target_tlds)


async def _scan_job(
    bot: Bot,
    chat_id: int,
    amount: int,
    cancel_event: asyncio.Event,
    cc_cancel_event: threading.Event,
    *,
    campaign_id: int | None = None,
    user_id: str | None = None,
):
    global _scan_task, _scan_cancel_event, _cc_cancel_event
    try:
        await require_license("scanner")
        scan_input = settings.domain_pool_file
        force_scan = False
        scan_tlds = _campaign_scan_tlds(campaign_id)
        if settings.pool_provider == "license_cloud":
            _merge_scan_progress({"active": True, "phase": "cloud_pool", "requested": amount, "pool_target": amount})
            scan_input = await prepare_cloud_pool_file(
                max(amount, settings.cloud_pool_chunk_size), reuse_pending=True, tlds=scan_tlds
            )
            force_scan = False
        else:
            import importlib
            cc = importlib.import_module("app.commoncrawl_domains")
            pool_cached = cc.count_matching(settings.domain_pool_file, scan_tlds)
            _merge_scan_progress({
                "active": True, "phase": "commoncrawl_prepare", "requested": amount,
                "pool_target": amount, "pool_found": pool_cached, "read_bytes": 0, "total_bytes": 0, "error": None,
            })
            loop = asyncio.get_running_loop()
            def cc_progress(payload: dict) -> None:
                data = dict(payload); data["active"] = True; data["requested"] = amount
                if cc_cancel_event.is_set(): data["phase"] = "stopping"; data["cancel_requested"] = True
                loop.call_soon_threadsafe(_merge_scan_progress, data)
            await asyncio.to_thread(
                cc.prepare_local_pool, amount, tlds=scan_tlds, progress_cb=cc_progress, cancel_event=cc_cancel_event
            )
            scan_input = await asyncio.to_thread(
                cc.filter_pool_for_tlds,
                settings.domain_pool_file,
                scan_tlds,
                settings.data_dir / f"telegram_pool_{campaign_id or 'default'}.txt",
            )

        if cancel_event.is_set() or cc_cancel_event.is_set():
            _merge_scan_progress({
                "active": False,
                "phase": "cancelled",
                "cancelled": True,
                "run_id": None,
                "done": 0,
                "ok": 0,
                "failed": 0,
                "strong": 0,
            })
            await bot.send_message(
                chat_id,
                "⛔ Скан остановлен вручную. Анализ сайтов ещё не начался, поэтому "
                "за этот запуск новых лидов нет.",
            )
            return

        _merge_scan_progress({"active": True, "phase": "browser_check", "requested": amount})
        result = await run_scan(
            scan_input, amount, force=force_scan, progress_cb=_progress, auto_batch=True,
            cancel_event=cancel_event, campaign_id=campaign_id, user_id=(user_id or str(chat_id)),
        )
        final_phase = "cancelled" if result.get("cancelled") else "complete"
        _merge_scan_progress({
            "active": False,
            "phase": final_phase,
            **result,
            "requested": amount,
        })

        campaign_note = f" · кампания #{campaign_id}" if campaign_id is not None else ""
        if result.get("cancelled"):
            if result.get("batch_id"):
                await bot.send_message(
                    chat_id,
                    f"⛔ Проход #{result['run_id']}{campaign_note} остановлен вручную. "
                    f"Успел проверить {result['done']:,} сайтов; "
                    f"новых непоказанных лидов: {int(result.get('batch_count', 0)):,}. "
                    "Ниже — все найденные за этот проход, от лучшего к худшему.",
                )
                await send_batch(bot, chat_id, int(result["batch_id"]))
            else:
                await bot.send_message(
                    chat_id,
                    f"⛔ Проход #{result['run_id']}{campaign_note} остановлен вручную. "
                    f"Успел проверить {result['done']:,} сайтов. "
                    f"Живых: {result['ok']:,}, ошибок: {result['failed']:,}. "
                    "Подходящих лидов по текущему фильтру не найдено.",
                )
        elif result.get("batch_id"):
            await send_batch(bot, chat_id, int(result["batch_id"]))
        else:
            await bot.send_message(
                chat_id,
                f"✅ Проход #{result['run_id']}{campaign_note} завершён. Новых непоказанных лидов под фильтр не найдено.",
            )
    except Exception as exc:
        log.exception("scan job failed")
        _merge_scan_progress({
            "active": False,
            "phase": "error",
            "error": f"{type(exc).__name__}: {exc}",
        })
        await bot.send_message(chat_id, f"❌ Сканер упал: {type(exc).__name__}: {exc}")
    finally:
        _scan_task = None
        _scan_cancel_event = None
        _cc_cancel_event = None


@router.callback_query(F.data.startswith("scan:"))
async def scan_cb(cb: types.CallbackQuery):
    global _scan_task, _scan_cancel_event, _cc_cancel_event
    if not _allowed(cb.from_user.id):
        return
    amount = int(cb.data.split(":")[1])
    if _scan_task and not _scan_task.done():
        await cb.answer("Скан уже идёт", show_alert=True)
        await _edit_panel(cb.message, _scan_status_text(), back_kb(refresh_scan=True))
        return

    _scan_cancel_event = asyncio.Event()
    _cc_cancel_event = threading.Event()
    _merge_scan_progress({
        "active": True,
        "phase": "commoncrawl_prepare",
        "requested": amount,
        "pool_found": 0,
        "read_bytes": 0,
        "total_bytes": 0,
        "error": None,
        "cancelled": False,
        "cancel_requested": False,
    })
    await cb.answer(f"Запустил {amount:,}")
    await _edit_panel(cb.message, _scan_status_text(), back_kb(refresh_scan=True))
    _scan_task = asyncio.create_task(
        _scan_job(
            cb.bot, cb.message.chat.id, amount, _scan_cancel_event, _cc_cancel_event,
            user_id=str(cb.from_user.id),
        )
    )


@router.callback_query(F.data == "scanstop")
async def scan_stop(cb: types.CallbackQuery):
    global _scan_cancel_event, _cc_cancel_event
    if not _allowed(cb.from_user.id):
        return
    if not _scan_task or _scan_task.done():
        await cb.answer("Активного скана уже нет", show_alert=True)
        await _edit_panel(cb.message, _scan_status_text(), back_kb(refresh_scan=True))
        return

    if _scan_cancel_event is not None:
        _scan_cancel_event.set()
    if _cc_cancel_event is not None:
        _cc_cancel_event.set()
    _merge_scan_progress({
        "active": True,
        "phase": "stopping",
        "cancel_requested": True,
    })
    await cb.answer("Останавливаю скан")
    await _edit_panel(cb.message, _scan_status_text(), back_kb(refresh_scan=True))

@router.callback_query(F.data == "scanstatus")
async def scan_status(cb: types.CallbackQuery):
    if not _allowed(cb.from_user.id):
        return
    await cb.answer()
    await _edit_panel(cb.message, _scan_status_text(), back_kb(refresh_scan=True))


@router.callback_query(F.data == "stats")
async def stats_cb(cb: types.CallbackQuery):
    if not _allowed(cb.from_user.id):
        return
    con = connect(); s = stats(con); con.close()
    await cb.answer()
    await _edit_panel(
        cb.message,
        "📊 <b>База лидов</b>\n\n"
        f"Всего: <b>{s['all']}</b>\n"
        f"Живых: <b>{s['available']}</b>\n"
        f"С телефоном: <b>{s['with_phone']}</b>\n"
        f"Сильных: <b>{s['strong']}</b>\n\n"
        f"🆕 new: {s['new']}\n🔥 work: {s['work']}\n📞 called: {s['called']}\n"
        f"⭐ interested: {s['interested']}\n🗑 rejected: {s['rejected']}\n💰 sold: {s['sold']}",
        back_kb(),
    )


@router.callback_query(F.data == "export")
async def export_cb(cb: types.CallbackQuery):
    if not _allowed(cb.from_user.id):
        return
    con = connect(); rows = top_leads(con, 100000, 0, status="all", dedupe=False); con.close()
    if not rows:
        await cb.answer("База пустая", show_alert=True)
        return
    path = export_xlsx(rows, settings.exports_dir / "leads_all.xlsx")
    await cb.answer("Отправляю Excel")
    await cb.bot.send_document(cb.message.chat.id, FSInputFile(path), caption="📥 Вся база лидов")


@router.callback_query(F.data == "successful_export")
async def successful_export_cb(cb: types.CallbackQuery):
    if not _allowed(cb.from_user.id):
        return
    con = connect()
    rows = con.execute(
        """SELECT rowid AS id,* FROM leads WHERE error IS NULL
           ORDER BY rank_score DESC,lead_score DESC,scanned_at DESC LIMIT 100000"""
    ).fetchall()
    con.close()
    if not rows:
        await cb.answer("Успешных результатов пока нет", show_alert=True)
        return
    path = export_xlsx(rows, settings.exports_dir / "leads_successful_all.xlsx")
    await cb.answer("Отправляю все успешные")
    await cb.bot.send_document(
        cb.message.chat.id,
        FSInputFile(path),
        caption=(
            f"✅ Все успешно проанализированные сайты: {len(rows):,}. "
            "Здесь нет отсечки по оценке — можно вручную проверить качество алгоритма."
        ),
    )


@router.callback_query(F.data == "learn")
async def learn_cb(cb: types.CallbackQuery):
    if not _allowed(cb.from_user.id):
        return
    con = connect(); result = train_and_apply(con, user_id=str(cb.from_user.id)); con.close()
    await cb.answer()
    if result.get("trained"):
        text = (
            "🧠 <b>Рейтинг переобучен</b>\n\n"
            f"Положительных: <b>{result['positives']}</b>\n"
            f"Отрицательных: <b>{result['negatives']}</b>\n"
            f"Обновлено лидов: <b>{result['updated']}</b>"
        )
    else:
        text = (
            "🧠 <b>Пока мало разметки</b>\n\n"
            f"Положительных: <b>{result['positives']}</b>\n"
            f"Отрицательных: <b>{result['negatives']}</b>\n"
            f"Нужно хотя бы по <b>{result['needed']}</b> каждого класса."
        )
    await _edit_panel(cb.message, text, back_kb())


@router.callback_query(F.data.startswith("st:"))
async def status_cb(cb: types.CallbackQuery):
    if not _allowed(cb.from_user.id):
        return
    _, status, lead_id = cb.data.split(":", 2)
    con = connect(); row = set_crm_status(con, int(lead_id), status, user_id=str(cb.from_user.id)); train_and_apply(con, user_id=str(cb.from_user.id)); con.close()
    if not row:
        await cb.answer("Лид не найден", show_alert=True)
        return
    await cb.answer(f"Статус: {status}")
    text = _detail_text(row)
    try:
        if cb.message.photo:
            await cb.message.edit_caption(caption=_detail_text(row, compact=True), parse_mode="HTML", reply_markup=detail_kb(int(lead_id)))
        else:
            await cb.message.edit_text(text, parse_mode="HTML", reply_markup=detail_kb(int(lead_id)), disable_web_page_preview=True)
    except TelegramBadRequest as exc:
        if "message is not modified" not in str(exc).lower():
            log.debug("could not refresh lead card: %r", exc)


@router.callback_query(F.data.startswith("concept:"))
async def concept_cb(cb: types.CallbackQuery):
    if not _allowed(cb.from_user.id):
        return
    lead_id = int(cb.data.split(":")[1])
    con = connect(); row = get_lead(con, lead_id); con.close()
    if not row:
        await cb.answer("Лид не найден", show_alert=True)
        return
    await cb.answer("Генерирую концепт")
    try:
        path = await generate_concept(row)
        con = connect(); con.execute("UPDATE leads SET concept_path=? WHERE domain=?", (str(path), row["domain"])); con.commit(); con.close()
        await cb.bot.send_photo(cb.message.chat.id, FSInputFile(path), caption=f"✨ Быстрый концепт первого экрана для {row['domain']}")
    except Exception as exc:
        await cb.bot.send_message(cb.message.chat.id, f"❌ Концепт не создан: {type(exc).__name__}: {exc}")



@router.callback_query(F.data == "analytics")
async def analytics_cb(cb: types.CallbackQuery):
    if not _allowed(cb.from_user.id): return
    con = connect(); a = analytics_summary(con); con.close()
    conv = (a["sold"] / a["called"] * 100) if a["called"] else 0
    text = (
        "📈 <b>Коммерческая воронка</b>\n\n"
        f"База: <b>{a['total']:,}</b> · живых: <b>{a['live']:,}</b>\n"
        f"С телефоном: <b>{a['with_phone']:,}</b> · сильных: <b>{a['strong']:,}</b>\n\n"
        f"📞 Был контакт/попытка: <b>{a['called']:,}</b>\n"
        f"⭐ В интересе/КП/переговорах: <b>{a['interested']:,}</b>\n"
        f"💰 Сделок: <b>{a['sold']:,}</b> · конверсия от звонков: <b>{conv:.1f}%</b>\n"
        f"💵 Зафиксированная выручка: <b>{float(a['revenue'] or 0):,.0f}</b>"
    )
    await cb.answer(); await _edit_panel(cb.message, text, back_kb())


@router.callback_query(F.data == "licenseinfo")
async def licenseinfo_cb(cb: types.CallbackQuery):
    if not _allowed(cb.from_user.id): return
    await cb.answer(); await _edit_panel(cb.message, "🔐 <b>Лицензия</b>\n\n" + html.escape(license_summary()), back_kb())


@router.callback_query(F.data == "updatecheck")
async def updatecheck_cb(cb: types.CallbackQuery):
    if not _allowed(cb.from_user.id): return
    await cb.answer("Проверяю обновления")
    try:
        m = await check_update()
        if not m.get("available") or not m.get("is_newer"):
            text = "⬆️ <b>Обновления</b>\n\nУстановлена актуальная версия."
            kb = back_kb()
        else:
            text = f"⬆️ <b>Доступна {html.escape(str(m.get('version')))}</b>\n\n{html.escape(str(m.get('notes') or ''))}"
            kb = InlineKeyboardMarkup(inline_keyboard=[[InlineKeyboardButton(text="⬇️ Скачать и установить", callback_data="updateinstall")],[InlineKeyboardButton(text="🏠 Главное меню",callback_data="menu")]])
        await _edit_panel(cb.message,text,kb)
    except Exception as exc:
        await _edit_panel(cb.message,"❌ Проверка обновления: "+html.escape(str(exc)),back_kb())


@router.callback_query(F.data == "updateinstall")
async def updateinstall_cb(cb: types.CallbackQuery):
    if not _allowed(cb.from_user.id): return
    await cb.answer("Скачиваю")
    try:
        m=await check_update(); path=await download_update(m); backup=launch_installer(path)
        await _edit_panel(cb.message,"✅ Установщик запущен. Перед обновлением создан backup: <code>"+html.escape(str(backup))+"</code>",back_kb())
    except Exception as exc:
        await _edit_panel(cb.message,"❌ "+html.escape(str(exc)),back_kb())


@router.callback_query(F.data == "diag")
async def diag_cb(cb: types.CallbackQuery):
    if not _allowed(cb.from_user.id): return
    await cb.answer("Проверяю")
    checks = await run_diagnostics()
    await _edit_panel(cb.message, html.escape(format_diagnostics(checks)).replace("\n", "<br>"), back_kb())


@router.callback_query(F.data == "searchhelp")
async def search_help_cb(cb: types.CallbackQuery):
    if not _allowed(cb.from_user.id): return
    await cb.answer()
    await _edit_panel(cb.message,
        "🔎 <b>Поиск по базе</b>\n\n"
        "Команда: <code>/search запрос</code>\n"
        "Примеры:\n<code>/search стоматология Москва</code>\n<code>/search +7999</code>\n\n"
        "Расширенный: <code>/searchf score=70;city=Москва;niche=стомат;phone=1</code>", back_kb())


@router.message(Command("search"))
async def search_cmd(message: types.Message):
    if not _allowed(message.from_user.id): return
    q = (message.text or "").partition(" ")[2].strip()
    con = connect(); rows = search_leads(con, q, limit=30); con.close()
    if not rows: await message.answer("Ничего не найдено"); return
    lines = [f"#{r['id']} · {r['rank_score']}/100 · {r['domain']} · {r['company'] or r['title'] or ''}" for r in rows]
    await message.answer("🔎 <b>Результаты</b>\n\n" + "\n".join(html.escape(x) for x in lines), parse_mode="HTML")


@router.message(Command("searchf"))
async def searchf_cmd(message: types.Message):
    if not _allowed(message.from_user.id): return
    raw = (message.text or "").partition(" ")[2]
    kv = {}
    for part in raw.split(";"):
        if "=" in part:
            k,v = part.split("=",1); kv[k.strip().lower()] = v.strip()
    con=connect(); rows=search_leads(con, min_score=int(kv.get("score",0) or 0), city=kv.get("city",""), niche=kv.get("niche",""), has_phone=(kv.get("phone") in {"1","yes","true"}) if "phone" in kv else None, limit=100); con.close()
    if not rows: await message.answer("Ничего не найдено"); return
    await message.answer("\n".join(f"#{r['id']} · {r['rank_score']} · {r['domain']} · {r['city'] or '—'} · {r['niche'] or '—'}" for r in rows[:100]))


@router.callback_query(F.data == "campaigns")
async def campaigns_cb(cb: types.CallbackQuery):
    if not _allowed(cb.from_user.id): return
    con=connect(); rows=list_campaigns(con); con.close()
    lines = [f"#{r['id']} · {r['name']} · лимит {r['target_limit']} · {r['status']}" for r in rows[:30]]
    text = "🎯 <b>Кампании</b>\n\n" + ("\n".join(html.escape(x) for x in lines) if lines else "Пока нет кампаний.") + "\n\nСоздать: <code>/campaign Название;city=Москва;niche=стоматология;score=65;limit=5000</code>"
    await cb.answer(); await _edit_panel(cb.message,text,back_kb())


@router.message(Command("campaign"))
async def campaign_cmd(message: types.Message):
    if not _allowed(message.from_user.id): return
    raw=(message.text or "").partition(" ")[2].strip()
    if not raw: await message.answer("/campaign Название;city=Москва;niche=окна;score=65;limit=5000"); return
    parts=[x.strip() for x in raw.split(";") if x.strip()]
    name=parts[0]; kv={}
    for part in parts[1:]:
        if "=" in part:
            k,v=part.split("=",1); kv[k.strip().lower()]=v.strip()
    def tri(name: str):
        if name not in kv: return None
        return kv[name].lower() in {"1","true","yes","да"}
    filters=CampaignFilters(
        cities=tuple(x.strip() for x in kv.get("city","").split(",") if x.strip()),
        niches=tuple(x.strip() for x in kv.get("niche","").split(",") if x.strip()),
        min_lead_score=int(kv.get("score",55) or 55),
        min_need_score=int(kv.get("need",35) or 35),
        min_money_score=int(kv.get("money",30) or 30),
        min_contact_score=int(kv.get("contact",40) or 40),
        min_alive_score=int(kv.get("alive",35) or 35),
        has_phone=kv.get("phone","1").lower() not in {"0","false","no","нет"},
        has_email=tri("email"),
        has_messenger=tri("messenger"),
        require_https=tri("https"),
        statuses=tuple(x.strip() for x in kv.get("status","new").split(",") if x.strip()),
        include_keywords=tuple(x.strip() for x in kv.get("include","").split(",") if x.strip()),
        exclude_keywords=tuple(x.strip() for x in kv.get("exclude","").split(",") if x.strip()),
    )
    con=connect(); cid=create_campaign(con,name,filters.to_dict(),str(message.from_user.id),int(kv.get("limit",settings.campaign_default_limit) or settings.campaign_default_limit)); con.close()
    await message.answer(f"✅ Кампания #{cid}: {html.escape(name)}",parse_mode="HTML")


@router.message(Command("campaign_run"))
async def campaign_run_cmd(message: types.Message):
    global _scan_task, _scan_cancel_event, _cc_cancel_event
    if not _allowed(message.from_user.id): return
    parts=(message.text or "").split()
    if len(parts)<2:
        await message.answer("/campaign_run ID [limit]")
        return
    if _scan_task and not _scan_task.done():
        await message.answer("Скан уже идёт. Сначала останови текущий.")
        return
    try: cid=int(parts[1])
    except ValueError: await message.answer("ID кампании должен быть числом"); return
    con=connect(); campaign=get_campaign(con,cid); con.close()
    if not campaign: await message.answer("Кампания не найдена"); return
    amount=int(parts[2]) if len(parts)>2 else int(campaign["target_limit"] or settings.campaign_default_limit)
    _scan_cancel_event=asyncio.Event(); _cc_cancel_event=threading.Event()
    _merge_scan_progress({"active":True,"phase":"commoncrawl_prepare","requested":amount,"campaign_id":cid,"pool_found":0,"read_bytes":0,"total_bytes":0,"error":None,"cancelled":False,"cancel_requested":False})
    await message.answer(f"🎯 Запустил кампанию #{cid} «{html.escape(campaign['name'])}» на {amount:,} доменов",parse_mode="HTML")
    _scan_task=asyncio.create_task(_scan_job(message.bot,message.chat.id,amount,_scan_cancel_event,_cc_cancel_event,campaign_id=cid,user_id=str(message.from_user.id)))


@router.message(Command("campaign_export"))
async def campaign_export_cmd(message: types.Message):
    if not _allowed(message.from_user.id): return
    parts=(message.text or "").split()
    if len(parts)<2: await message.answer("/campaign_export ID"); return
    try: cid=int(parts[1])
    except ValueError: await message.answer("ID кампании должен быть числом"); return
    from .db import campaign_leads
    con=connect(); campaign=get_campaign(con,cid); rows=campaign_leads(con,cid,100000) if campaign else []; con.close()
    if not campaign: await message.answer("Кампания не найдена"); return
    if not rows: await message.answer("В кампании пока нет лидов"); return
    path=export_xlsx(rows,settings.exports_dir / f"campaign_{cid}.xlsx")
    await message.answer_document(FSInputFile(path),caption=f"🎯 Кампания #{cid}: {campaign['name']} · {len(rows)} лидов")


@router.callback_query(F.data.startswith("outreach:"))
async def outreach_cb(cb: types.CallbackQuery):
    if not _allowed(cb.from_user.id): return
    lid=int(cb.data.split(":")[1]); con=connect(); row=get_lead(con,lid); con.close()
    if not row: await cb.answer("Лид не найден",show_alert=True); return
    await cb.answer()
    await cb.bot.send_message(cb.message.chat.id, "☎️ <b>Скрипт звонка</b>\n\n"+html.escape(build_call_script(row))+"\n\n💬 <b>Сообщение</b>\n\n"+html.escape(build_message(row)),parse_mode="HTML")


@router.callback_query(F.data.startswith("history:"))
async def history_cb(cb: types.CallbackQuery):
    if not _allowed(cb.from_user.id): return
    lid=int(cb.data.split(":")[1]); con=connect(); hist=lead_history(con,lid,10); con.close()
    if not hist: await cb.answer("Истории нет",show_alert=True); return
    lines=[f"{r['scanned_at']} · оценка {r['rank_score']} · потребность {r['need_score']} · бюджет {r['money_score']} · контакты {r['contact_score']} · активность {r['alive_score']}" for r in hist]
    await cb.answer(); await cb.bot.send_message(cb.message.chat.id,"🕘 <b>История</b>\n\n"+"\n".join(html.escape(x) for x in lines),parse_mode="HTML")


@router.callback_query(F.data.startswith("compare:"))
async def compare_cb(cb: types.CallbackQuery):
    if not _allowed(cb.from_user.id): return
    lid=int(cb.data.split(":")[1]); con=connect(); row=get_lead(con,lid); con.close()
    if not row: await cb.answer("Лид не найден",show_alert=True); return
    before=row['desktop_screenshot_path'] or row['mobile_screenshot_path']; after=row['concept_path']
    if not before or not Path(before).exists(): await cb.answer("Нет исходного скрина",show_alert=True); return
    if not after or not Path(after).exists():
        await cb.answer("Сначала создаю концепт")
        after=await generate_concept(row); con=connect(); con.execute("UPDATE leads SET concept_path=? WHERE domain=?",(str(after),row['domain'])); con.commit(); con.close()
    path=make_before_after(row['domain'],before,after)
    await cb.bot.send_photo(cb.message.chat.id,FSInputFile(path),caption=f"🌓 {row['domain']} — сейчас / вариант редизайна")


@router.message(Command("remind"))
async def remind_cmd(message: types.Message):
    if not _allowed(message.from_user.id): return
    parts=(message.text or "").split(maxsplit=3)
    if len(parts)<3: await message.answer("/remind ID 2026-08-20T15:00 текст"); return
    try: datetime.fromisoformat(parts[2])
    except Exception: await message.answer("Дата: YYYY-MM-DDTHH:MM"); return
    con=connect(); rid=add_reminder(con,int(parts[1]),parts[2],parts[3] if len(parts)>3 else "Перезвонить",str(message.from_user.id)); con.close()
    await message.answer(f"⏰ Напоминание #{rid} создано")


@router.message(Command("team_add"))
async def team_add_cmd(message: types.Message):
    if not _allowed(message.from_user.id): return
    parts=(message.text or "").split(maxsplit=2)
    if len(parts)<3: await message.answer("/team_add TELEGRAM_ID Имя"); return
    con=connect(); upsert_team_member(con,parts[1],parts[2]); con.close(); await message.answer("✅ Сотрудник добавлен")


@router.message(Command("team"))
async def team_cmd(message: types.Message):
    if not _allowed(message.from_user.id): return
    con=connect(); members=list_team(con); perf=team_performance(con); con.close()
    if not members and not perf:
        await message.answer("Команда пока пустая. Добавить: /team_add TELEGRAM_ID Имя")
        return
    lines=[]
    for r in perf:
        lines.append(f"{r['display_name']} · назначено {r['assigned']} · контакт {r['contacted']} · интерес {r['interested']} · сделки {r['sold']} · ₽{float(r['revenue'] or 0):,.0f}")
    known={str(r['user_id']) for r in perf}
    for m in members:
        if str(m['user_id']) not in known:
            lines.append(f"{m['display_name']} · {m['role']} · пока без назначенных лидов")
    await message.answer("👥 <b>Команда</b>\n\n" + "\n".join(html.escape(x) for x in lines), parse_mode="HTML")


@router.message(Command("mine"))
async def mine_cmd(message: types.Message):
    if not _allowed(message.from_user.id): return
    con=connect(); rows=con.execute("SELECT rowid AS id,* FROM leads WHERE assigned_to=? AND status NOT IN ('sold','rejected','junk') ORDER BY rank_score DESC LIMIT 100",(str(message.from_user.id),)).fetchall(); con.close()
    if not rows: await message.answer("У тебя нет активных назначенных лидов"); return
    await message.answer("👤 <b>Мои лиды</b>\n\n" + "\n".join(f"#{r['id']} · {r['rank_score']} · {html.escape(r['domain'])} · {html.escape(r['status'])}" for r in rows), parse_mode="HTML")


@router.message(Command("assign"))
async def assign_cmd(message: types.Message):
    if not _allowed(message.from_user.id): return
    parts=(message.text or "").split(maxsplit=2)
    if len(parts)<3: await message.answer("/assign LEAD_ID TELEGRAM_ID"); return
    con=connect(); row=assign_lead(con,int(parts[1]),parts[2]); con.close(); await message.answer("✅ Назначено" if row else "Лид не найден")


@router.message(Command("block"))
async def block_cmd(message: types.Message):
    if not _allowed(message.from_user.id): return
    parts=(message.text or "").split(maxsplit=2)
    if len(parts)<3: await message.answer("/block domain|niche|city значение"); return
    con=connect(); add_list_rule(con,parts[1],parts[2],"block"); con.close(); await message.answer("✅ Добавлено в blacklist")


@router.message(Command("allow"))
async def allow_cmd(message: types.Message):
    if not _allowed(message.from_user.id): return
    parts=(message.text or "").split(maxsplit=2)
    if len(parts)<3: await message.answer("/allow domain|niche|city значение"); return
    con=connect(); add_list_rule(con,parts[1],parts[2],"allow"); con.close(); await message.answer("✅ Добавлено в whitelist")


@router.message(Command("lists"))
async def lists_cmd(message: types.Message):
    if not _allowed(message.from_user.id): return
    con=connect(); rows=list_list_rules(con); con.close()
    if not rows: await message.answer("Whitelist/blacklist пусты"); return
    await message.answer("📋 <b>Правила</b>\n\n" + "\n".join(f"{'✅' if r['mode']=='allow' else '⛔'} {html.escape(r['kind'])}: {html.escape(r['value'])}" for r in rows), parse_mode="HTML")


@router.message(Command("unblock"))
async def unblock_cmd(message: types.Message):
    if not _allowed(message.from_user.id): return
    parts=(message.text or "").split(maxsplit=2)
    if len(parts)<3: await message.answer("/unblock domain|niche|city значение"); return
    con=connect(); remove_list_rule(con,parts[1],parts[2],"block"); con.close(); await message.answer("✅ Удалено из blacklist")


@router.message(Command("unallow"))
async def unallow_cmd(message: types.Message):
    if not _allowed(message.from_user.id): return
    parts=(message.text or "").split(maxsplit=2)
    if len(parts)<3: await message.answer("/unallow domain|niche|city значение"); return
    con=connect(); remove_list_rule(con,parts[1],parts[2],"allow"); con.close(); await message.answer("✅ Удалено из whitelist")


@router.message(Command("deal"))
async def deal_cmd(message: types.Message):
    if not _allowed(message.from_user.id): return
    parts=(message.text or "").split()
    if len(parts)<3: await message.answer("/deal ID 50000"); return
    try: amount=float(parts[2].replace(",","."))
    except ValueError: await message.answer("Сумма должна быть числом"); return
    con=connect(); row=set_deal_amount(con,int(parts[1]),amount,str(message.from_user.id)); con.close()
    await message.answer(f"💵 Сумма сделки сохранена: {amount:,.0f}" if row else "Лид не найден")


@router.message(Command("callback"))
async def callback_cmd(message: types.Message):
    if not _allowed(message.from_user.id): return
    parts=(message.text or "").split(maxsplit=3)
    if len(parts)<3: await message.answer("/callback ID 2026-08-20T15:00 комментарий"); return
    try: datetime.fromisoformat(parts[2]); lid=int(parts[1])
    except Exception: await message.answer("Формат: /callback ID YYYY-MM-DDTHH:MM комментарий"); return
    con=connect(); row=set_crm_status(con,lid,"callback",user_id=str(message.from_user.id)); rid=add_reminder(con,lid,parts[2],parts[3] if len(parts)>3 else "Перезвонить",str(message.from_user.id)) if row else None; con.close()
    await message.answer(f"⏰ Перезвонить сохранено, reminder #{rid}" if rid else "Лид не найден")


@router.message(Command("push"))
async def push_cmd(message: types.Message):
    if not _allowed(message.from_user.id): return
    parts=(message.text or "").split(maxsplit=2)
    if len(parts)<3: await message.answer("/push ID webhook|bitrix|amo"); return
    con=connect(); row=get_lead(con,int(parts[1])); con.close()
    if not row: await message.answer("Лид не найден"); return
    target=parts[2].lower()
    try:
        if target=="webhook": res=await push_generic(row)
        elif target=="bitrix": res=await push_bitrix(row)
        elif target=="amo": res=await push_amocrm(row)
        else: raise ValueError("target webhook|bitrix|amo")
        log_integration(row['domain'],target,'ok',res); await message.answer("✅ Отправлено в "+target)
    except Exception as exc:
        log_integration(row['domain'],target,'error',{'error':str(exc)}); await message.answer("❌ "+str(exc))


@router.message(Command("excel_import"))
async def excel_import_cmd(message: types.Message):
    if not _allowed(message.from_user.id): return
    if not message.document:
        await message.answer("Пришли экспортированный .xlsx как документ с подписью <code>/excel_import</code>. Импортируются только поля воронки: статус, заметка, ответственный, сумма и следующий контакт.",parse_mode="HTML")
        return
    name=(message.document.file_name or "").lower()
    if not name.endswith(".xlsx"):
        await message.answer("Нужен .xlsx"); return
    tmp=settings.data_dir / f"excel_import_{message.from_user.id}.xlsx"
    try:
        await message.bot.download(message.document,destination=tmp)
        result=await asyncio.to_thread(import_xlsx_crm,tmp,user_id=str(message.from_user.id))
        await message.answer(f"✅ Excel импортирован: изменено {result['changed']}, пропущено {result['skipped']}, ошибок {result['errors']}")
    except Exception as exc:
        await message.answer("❌ Ошибка импорта Excel: "+html.escape(str(exc)),parse_mode="HTML")
    finally:
        tmp.unlink(missing_ok=True)


@router.message(Command("license"))
async def license_cmd(message: types.Message):
    if not _allowed(message.from_user.id): return
    await message.answer("🔐 "+html.escape(license_summary()),parse_mode="HTML")


async def _reminder_loop(bot: Bot):
    while True:
        try:
            con=connect(); rows=due_reminders(con,datetime.now().isoformat(timespec="minutes"))
            for r in rows:
                target=int(r['user_id']) if r['user_id'] and str(r['user_id']).lstrip('-').isdigit() else int(settings.telegram_chat_id)
                phones=json_value(r,'phones_json',[])
                await bot.send_message(target,f"⏰ <b>Напоминание</b>\n#{r['lead_id']} · {html.escape(r['domain'])}\n☎️ {html.escape(', '.join(phones[:2]) or '—')}\n{html.escape(r['text'] or 'Перезвонить')}",parse_mode="HTML")
                mark_reminder_sent(con,int(r['id']))
            con.close()
        except Exception:
            log.exception("reminder loop")
        await asyncio.sleep(settings.reminder_poll_seconds)


async def run_bot():
    if not settings.telegram_bot_token or not settings.telegram_chat_id:
        raise RuntimeError("Set TELEGRAM_BOT_TOKEN and TELEGRAM_CHAT_ID in .env")
    await require_license("scanner")
    bot = Bot(settings.telegram_bot_token)
    dp = Dispatcher(); dp.include_router(router)
    reminder_task = asyncio.create_task(_reminder_loop(bot))
    bg_task = asyncio.create_task(run_background_refresh_forever()) if settings.background_refresh_enabled else None
    try:
        await dp.start_polling(bot)
    finally:
        reminder_task.cancel()
        if bg_task: bg_task.cancel()
        try: await reminder_task
        except BaseException: pass
        if bg_task:
            try: await bg_task
            except BaseException: pass
        await bot.session.close()
