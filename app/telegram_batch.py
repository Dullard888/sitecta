from __future__ import annotations

import html
from pathlib import Path
from aiogram import Bot
from aiogram.types import FSInputFile, InputMediaPhoto

from .config import settings
from .db import connect, get_batch, json_value
from .exporter import export_xlsx


def enabled() -> bool:
    return bool(settings.telegram_bot_token and settings.telegram_chat_id)


def _h(value) -> str:
    return html.escape(str(value or ""))


def _line(row) -> str:
    phones = json_value(row, "phones_json", [])
    company = row["company"] or row["title"] or row["domain"]
    pos = row["position"] if "position" in row.keys() else "—"
    bits = [f"<b>{pos}.</b> <b>#{row['id']}</b> 🔥{row['rank_score']} — <a href=\"{_h(row['final_url'])}\">{_h(row['domain'])}</a>"]
    bits.append(_h(company[:70]))
    meta = " · ".join(x for x in (row["niche"], row["city"]) if x)
    if meta:
        bits.append(_h(meta))
    if phones:
        bits.append("☎️ " + _h(", ".join(phones[:2])))
    return "\n".join(bits)


async def send_batch(bot: Bot, chat_id: int | str, batch_id: int) -> None:
    con = connect()
    rows = get_batch(con, batch_id)
    if not rows:
        await bot.send_message(chat_id, f"Пачка #{batch_id} пустая.")
        con.close()
        return
    batch = con.execute("SELECT * FROM batches WHERE id=?", (batch_id,)).fetchone()
    title = batch["title"] if batch else f"Пачка #{batch_id}"
    await bot.send_message(
        chat_id,
        f"📦 <b>{_h(title)}</b>\nЛидов: <b>{len(rows)}</b>\n\n"
        "Лиды уже отсортированы от лучшего к худшему. Для конкретного сайта: <code>/lid ID</code>.\n"
        "Повторы из старых пачек сюда не попадают.",
        parse_mode="HTML",
    )

    chunk_size = 10
    for i in range(0, len(rows), chunk_size):
        chunk = rows[i:i + chunk_size]
        body = "\n\n".join(_line(r) for r in chunk)
        await bot.send_message(chat_id, body[:4090], parse_mode="HTML", disable_web_page_preview=True)

    preview_rows = []
    for row in rows[: min(10, settings.batch_preview_photos)]:
        p = row["desktop_screenshot_path"] or row["mobile_screenshot_path"]
        if p and Path(p).exists():
            preview_rows.append((row, p))
    if len(preview_rows) >= 2:
        media = [InputMediaPhoto(media=FSInputFile(p), caption=f"#{row['id']} · {row['rank_score']}/100 · {row['domain']}") for row, p in preview_rows]
        await bot.send_media_group(chat_id, media=media)
    elif len(preview_rows) == 1:
        row, p = preview_rows[0]
        await bot.send_photo(chat_id, FSInputFile(p), caption=f"#{row['id']} · {row['rank_score']}/100 · {row['domain']}")

    xlsx = export_xlsx(rows, settings.exports_dir / f"batch_{batch_id}.xlsx")
    await bot.send_document(chat_id, FSInputFile(xlsx), caption=f"📊 Пачка #{batch_id} в Excel")
    con.close()


async def send_batch_by_id(batch_id: int) -> None:
    if not enabled():
        return
    bot = Bot(settings.telegram_bot_token)
    try:
        await send_batch(bot, settings.telegram_chat_id, batch_id)
    finally:
        await bot.session.close()
