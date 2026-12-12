from __future__ import annotations

import asyncio
import threading
import json
from pathlib import Path

from PySide6.QtCore import QObject, Signal

from app.config import settings
from app.license_client import require_license
from app.scanner import run_scan
from .workers import run_async




def _campaign_tlds(campaign_id: int | None) -> tuple[str, ...]:
    if campaign_id is None:
        return tuple(settings.target_tlds)
    values = _campaign_config(campaign_id).get('tlds') or settings.target_tlds
    return tuple(str(x).strip().lower().lstrip('.') for x in values if str(x).strip())


def _campaign_config(campaign_id: int | None) -> dict:
    if campaign_id is None:
        return {}
    try:
        from app.db import connect
        con=connect()
        try: row=con.execute("SELECT filters_json FROM campaigns WHERE id=?",(int(campaign_id),)).fetchone()
        finally: con.close()
        return json.loads(row[0] or "{}") if row else {}
    except Exception:
        return {}


def _filter_pool_for_tlds(source: Path, tlds: tuple[str, ...], campaign_id: int | None) -> Path:
    if not tlds:
        return source
    normalized = []
    for raw in tlds:
        tld = str(raw).lower().lstrip(".")
        try:
            tld = tld.encode("idna").decode("ascii")
        except Exception:
            pass
        if tld:
            normalized.append(tld)
    out = settings.data_dir / f"campaign_pool_{campaign_id or 'default'}_{'_'.join(sorted(normalized))}.txt"
    with source.open("r", encoding="utf-8", errors="ignore") as src, out.open("w", encoding="utf-8") as dst:
        for line in src:
            domain = line.strip().lower()
            if domain and any(domain.endswith("." + tld) for tld in normalized):
                dst.write(domain + "\n")
    return out

class ScanController(QObject):
    started = Signal(int, object)
    progress = Signal(dict)
    finished = Signal(dict)
    failed = Signal(str)
    stopped = Signal()

    def __init__(self, parent=None):
        super().__init__(parent)
        self._cancel = threading.Event()
        self._running = False
        self._worker = None
        self.last_progress: dict = {}

    @property
    def running(self) -> bool:
        return self._running

    def start(self, amount: int, campaign_id: int | None = None):
        if self._running:
            return False
        self._cancel = threading.Event()
        self._running = True
        self.started.emit(int(amount), campaign_id)
        self._worker = run_async(
            self._run,
            int(amount), campaign_id,
            on_result=self._done,
            on_error=self._error,
        )
        return True

    def stop(self):
        if self._running:
            self._cancel.set()
            p = dict(self.last_progress)
            p.update({"phase": "stopping", "cancel_requested": True, "active": True})
            self.last_progress = p
            self.progress.emit(p)

    async def _run(self, amount: int, campaign_id: int | None):
        await require_license("scanner")
        if settings.investor_demo:
            from app.investor_demo import replay_scan
            return await replay_scan(amount,campaign_id,self._emit,self._cancel)
        campaign_config=_campaign_config(campaign_id)
        requested_sources=set(campaign_config.get("sources") or [])

        # Provider discovery is the primary Growth Engine flow when an official
        # business source is selected and configured. The legacy domain scanner
        # remains the local fallback and is still available in every installation.
        if campaign_id is not None and requested_sources.intersection({"2gis","yandex"}):
            from app.growth_engine import GrowthEngine
            from sources import DiscoveryQuery, TwoGISSource, YandexOrganizationSource
            selected=[]
            if "2gis" in requested_sources:
                selected.append(TwoGISSource())
            if "yandex" in requested_sources:
                selected.append(YandexOrganizationSource())
            selected=[x for x in selected if x.is_available()]
            if not selected and 'domain' not in requested_sources:
                raise RuntimeError('Выбранные источники не настроены. Откройте «Интеграции» и добавьте ключ API или включите пул доменов в кампании.')
            if selected:
                niche=", ".join(str(x) for x in campaign_config.get("niches") or [])
                geo=", ".join(str(x) for x in (campaign_config.get("cities") or []) + (campaign_config.get("regions") or []))
                query=DiscoveryQuery(niche=niche,geography=geo,limit=amount,campaign_id=int(campaign_id),locale=settings.dgis_locale)
                async def growth_progress(payload:dict):
                    d=dict(payload); d["active"]=d.get("phase") not in {"complete","error","cancelled"}; d.setdefault("requested",amount); self._emit(d)
                return await GrowthEngine().run_campaign(int(campaign_id),query,selected,progress_cb=growth_progress,cancel_event=self._cancel)

        scan_input = settings.domain_pool_file
        campaign_tlds = _campaign_tlds(campaign_id)

        if settings.pool_provider == "license_cloud":
            from app.cloud_pool import prepare_cloud_pool_file
            self._emit({"phase": "cloud_pool", "requested": amount, "active": True, "done": 0})
            scan_input = await prepare_cloud_pool_file(max(amount, settings.cloud_pool_chunk_size), reuse_pending=True, tlds=campaign_tlds)
        else:
            from app import commoncrawl_domains as cc
            cached = cc.count_matching(settings.domain_pool_file, campaign_tlds)
            self._emit({
                "phase": "commoncrawl_prepare", "requested": amount, "active": True,
                "pool_target": amount, "pool_found": cached, "done": 0,
            })
            loop = asyncio.get_running_loop()

            def cc_progress(payload: dict):
                d = dict(payload)
                d.update({"active": True, "requested": amount})
                if self._cancel.is_set():
                    d.update({"phase": "stopping", "cancel_requested": True})
                loop.call_soon_threadsafe(self._emit, d)

            await asyncio.to_thread(
                cc.prepare_local_pool,
                amount,
                tlds=campaign_tlds,
                progress_cb=cc_progress,
                cancel_event=self._cancel,
            )
            scan_input = await asyncio.to_thread(_filter_pool_for_tlds, settings.domain_pool_file, campaign_tlds, campaign_id)
            if cc.count_existing(scan_input) <= 0:
                raise RuntimeError("Для выбранного рынка в пуле нет доменов. Измени зоны кампании или обнови серверный пул.")

        if self._cancel.is_set():
            return {
                "cancelled": True, "run_id": None, "done": 0, "ok": 0,
                "failed": 0, "strong": 0, "phase": "cancelled",
            }

        async def progress_cb(payload: dict):
            d = dict(payload)
            d.setdefault("phase", "scan_sites")
            d["active"] = not bool(d.get("finished"))
            self._emit(d)

        result = await run_scan(
            Path(scan_input), amount, force=False, progress_cb=progress_cb,
            auto_batch=True, cancel_event=self._cancel,
            campaign_id=campaign_id, user_id="desktop",
        )
        return result

    def _emit(self, payload: dict):
        self.last_progress = dict(payload)
        self.progress.emit(dict(payload))

    def _done(self, result):
        self._running = False
        result = dict(result or {})
        self.last_progress = {**self.last_progress, **result, "active": False}
        self.finished.emit(result)

    def _error(self, message: str):
        self._running = False
        friendly = str(message or "Ошибка сканирования").strip()
        # Worker errors are prefixed with the Python exception type. Raw urllib/SSL
        # internals are useless to a desktop user; the full cause remains chained in
        # the worker/logs while the UI gets an actionable message.
        low = friendly.lower()
        if "handshake operation timed out" in low or "urlopen error" in low or "poolnetworkerror" in low:
            if ":" in friendly:
                friendly = friendly.split(":", 1)[1].strip()
            if "не удалось" not in friendly.lower():
                friendly = "Не удалось обновить пул доменов по сети. Проверь подключение или используй локальный/серверный кэш."
        self.last_progress = {**self.last_progress, "active": False, "phase": "error", "error": friendly}
        self.failed.emit(friendly)
