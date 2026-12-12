from __future__ import annotations
from .db import connect
from .privacy import redact

def _connection():
    con = connect()
    con.execute('''CREATE TABLE IF NOT EXISTS notifications (
        id INTEGER PRIMARY KEY, body TEXT NOT NULL, kind TEXT NOT NULL DEFAULT 'info',
        page TEXT, is_read INTEGER NOT NULL DEFAULT 0, created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP)''')
    return con

def record(body: str, kind: str = 'info', page: str = '') -> None:
    con = _connection()
    try:
        con.execute('INSERT INTO notifications(body,kind,page) VALUES(?,?,?)', (redact(body), kind, page))
        con.commit()
    finally: con.close()

def recent(limit: int = 50) -> list[dict]:
    con = _connection()
    try: return [dict(x) for x in con.execute('SELECT * FROM notifications ORDER BY id DESC LIMIT ?', (limit,))]
    finally: con.close()

def unread_count() -> int:
    con = _connection()
    try: return int(con.execute('SELECT COUNT(*) FROM notifications WHERE is_read=0').fetchone()[0])
    finally: con.close()

def mark_all_read() -> None:
    con = _connection()
    try:
        con.execute('UPDATE notifications SET is_read=1 WHERE is_read=0'); con.commit()
    finally: con.close()
