from __future__ import annotations

from dataclasses import dataclass
import os
from pathlib import Path
from dotenv import load_dotenv
from .build_flags import COMMERCIAL_BUILD
from .product_defaults import (DEFAULT_LICENSE_SERVER_URL, DEFAULT_UPDATE_CHANNEL, DEFAULT_PRODUCT_NAME, DEFAULT_PRODUCT_TAGLINE, DEFAULT_PUBLISHER)

_LEGACY_PRODUCT = "lead" + "forge"

ROOT = Path(__file__).resolve().parent.parent
# Commercial installer can bundle Playwright browsers next to the executable.
_bundled_browsers = ROOT / "browsers"
if _bundled_browsers.exists():
    os.environ.setdefault("PLAYWRIGHT_BROWSERS_PATH", str(_bundled_browsers))
load_dotenv(ROOT / ".env")


def _bool(name: str, default: bool = False) -> bool:
    raw = os.getenv(name)
    if raw is None:
        return default
    return raw.strip().lower() in {"1", "true", "yes", "on", "y"}


def _int(name: str, default: int) -> int:
    try:
        return int(os.getenv(name, str(default)))
    except Exception:
        return default


def _float(name: str, default: float) -> float:
    try:
        return float(os.getenv(name, str(default)))
    except Exception:
        return default


def _csv(name: str, default: str = "") -> tuple[str, ...]:
    raw = os.getenv(name, default)
    return tuple(x.strip() for x in raw.split(",") if x.strip())


def _domain_pool_path() -> Path:
    """Resolve the candidate pool without orphaning 3.0.x user data.

    Older installations stored the ranked pool as ``domains_ru_priority.txt``.
    The 3.1 rebrand changed the default filename, but an in-place upgrade must keep
    using the already downloaded pool until a new multi-market pool exists.
    """
    raw = os.getenv("DOMAIN_POOL_FILE", "").strip().replace("\\", "/")
    legacy_names = {"data/domains_ru.txt", "data/domains_ru_priority.txt"}
    modern = ROOT / "data" / "domains_priority.txt"

    if not raw:
        return modern

    raw_path = Path(raw)
    configured = raw_path if raw_path.is_absolute() else ROOT / raw_path
    if raw in legacy_names:
        if modern.exists() and modern.stat().st_size > 0:
            return modern
        if configured.exists() and configured.stat().st_size > 0:
            return configured
        return modern
    return configured



_DEFAULT_TARGET_TLDS = "ru,рф,su,kz,by,uz,kg,am,com,net,org"

def _target_tlds() -> tuple[str, ...]:
    raw = os.getenv("TARGET_TLDS", "").strip()
    # 3.0.x shipped with TARGET_TLDS=ru in the generated .env. Treat that exact
    # value as the legacy default so an in-place rebrand gains multi-market
    # support without rewriting the user's .env. A campaign can still select
    # Russia-only explicitly.
    if not raw or raw.casefold() == "ru":
        raw = _DEFAULT_TARGET_TLDS
    return tuple(x.strip() for x in raw.split(",") if x.strip())


def _product_tagline() -> str:
    raw = os.getenv("PRODUCT_TAGLINE", DEFAULT_PRODUCT_TAGLINE).strip()
    if not raw or raw == "Разведка рынка для веб-продаж" or _LEGACY_PRODUCT in raw.casefold():
        return DEFAULT_PRODUCT_TAGLINE
    return raw

RESOURCE_PROFILES = {
    "eco": {"concurrency": 6, "render_concurrency": 1, "request_timeout": 16.0},
    "normal": {"concurrency": 16, "render_concurrency": 2, "request_timeout": 13.0},
    "fast": {"concurrency": 28, "render_concurrency": 4, "request_timeout": 11.0},
    "server": {"concurrency": 48, "render_concurrency": 6, "request_timeout": 10.0},
}


INVESTOR_DEMO = _bool('SITECTA_INVESTOR_DEMO', False)
WORKSPACE = ROOT / 'investor_demo' if INVESTOR_DEMO else ROOT

@dataclass(frozen=True)
class Settings:
    investor_demo: bool = INVESTOR_DEMO
    root: Path = ROOT
    data_dir: Path = WORKSPACE / "data"
    screenshots_dir: Path = WORKSPACE / "screenshots"
    concepts_dir: Path = WORKSPACE / "concepts"
    exports_dir: Path = WORKSPACE / "exports"
    backups_dir: Path = WORKSPACE / "backups"
    logs_dir: Path = WORKSPACE / "logs"
    updates_dir: Path = WORKSPACE / "updates"
    db_path: Path = WORKSPACE / "data" / "leads.sqlite3"

    product_name: str = (DEFAULT_PRODUCT_NAME if os.getenv("PRODUCT_NAME", DEFAULT_PRODUCT_NAME).strip().casefold() == _LEGACY_PRODUCT else os.getenv("PRODUCT_NAME", DEFAULT_PRODUCT_NAME).strip())
    product_tagline: str = _product_tagline()
    publisher: str = (DEFAULT_PUBLISHER if os.getenv("PUBLISHER", DEFAULT_PUBLISHER).strip().casefold() == _LEGACY_PRODUCT else os.getenv("PUBLISHER", DEFAULT_PUBLISHER).strip())
    white_label_company: str = os.getenv("WHITE_LABEL_COMPANY", "").strip()
    support_contact: str = os.getenv("SUPPORT_CONTACT", "").strip()
    logo_path: str = os.getenv("LOGO_PATH", "").strip()

    resource_profile: str = os.getenv("RESOURCE_PROFILE", "normal").strip().lower()
    concurrency: int = _int("CONCURRENCY", RESOURCE_PROFILES.get(os.getenv("RESOURCE_PROFILE", "normal").strip().lower(), RESOURCE_PROFILES["normal"])["concurrency"])
    render_concurrency: int = _int("RENDER_CONCURRENCY", RESOURCE_PROFILES.get(os.getenv("RESOURCE_PROFILE", "normal").strip().lower(), RESOURCE_PROFILES["normal"])["render_concurrency"])
    request_timeout: float = _float("REQUEST_TIMEOUT", RESOURCE_PROFILES.get(os.getenv("RESOURCE_PROFILE", "normal").strip().lower(), RESOURCE_PROFILES["normal"])["request_timeout"])
    per_host_delay: float = _float("PER_HOST_DELAY", 0.20)
    rescan_after_days: int = _int("RESCAN_AFTER_DAYS", 21)
    user_agent: str = os.getenv("USER_AGENT", "Mozilla/5.0 (compatible; Sitecta/3.1; +business-prospect-research)").strip()
    max_html_bytes: int = _int("MAX_HTML_BYTES", 3_000_000)
    contact_pages_limit: int = _int("CONTACT_PAGES_LIMIT", 6)
    render_threshold: int = _int("RENDER_THRESHOLD", 22)
    # Browser screenshots must represent the settled page, not the first
    # DOMContentLoaded frame. These caps keep slow/SPA sites useful without
    # allowing one domain to stall a whole scan indefinitely.
    render_navigation_timeout_ms: int = _int("RENDER_NAVIGATION_TIMEOUT_MS", 25_000)
    render_stability_timeout_ms: int = _int("RENDER_STABILITY_TIMEOUT_MS", 7_000)
    render_stability_interval_ms: int = _int("RENDER_STABILITY_INTERVAL_MS", 300)
    render_stable_samples: int = _int("RENDER_STABLE_SAMPLES", 3)
    skip_already_scanned: bool = _bool("SKIP_ALREADY_SCANNED", True)

    target_tlds: tuple[str, ...] = _target_tlds()
    target_countries: tuple[str, ...] = _csv("TARGET_COUNTRIES", "RU,KZ,BY,UZ,KG,AM")
    campaign_default_limit: int = _int("CAMPAIGN_DEFAULT_LIMIT", 5_000)

    # Business discovery sources. External providers are optional: the product
    # remains fully usable with domain, CSV and manual imports only.
    dgis_enabled: bool = _bool("DGIS_ENABLED", False)
    dgis_api_key: str = os.getenv("DGIS_API_KEY", "").strip()
    dgis_locale: str = os.getenv("DGIS_LOCALE", "ru_RU").strip()
    dgis_page_size: int = _int("DGIS_PAGE_SIZE", 50)
    dgis_max_pages: int = _int("DGIS_MAX_PAGES", 10)
    dgis_timeout: float = _float("DGIS_TIMEOUT", 15.0)
    yandex_org_enabled: bool = _bool("YANDEX_ORG_ENABLED", False)
    yandex_org_api_key: str = os.getenv("YANDEX_ORG_API_KEY", "").strip()
    yandex_org_timeout: float = _float("YANDEX_ORG_TIMEOUT", 15.0)
    api_cache_ttl_hours: int = _int("API_CACHE_TTL_HOURS", 168)

    # Safe-by-default sales workflow. Sitecta prepares drafts; a person sends
    # them after reviewing the evidence attached to every claim.
    auto_send: bool = _bool("AUTO_SEND", False)
    outreach_default_tone: str = os.getenv("OUTREACH_DEFAULT_TONE", "деловой").strip()
    outreach_default_cta: str = os.getenv("OUTREACH_DEFAULT_CTA", "Показать короткий разбор?").strip()
    demo_export_zip: bool = _bool("DEMO_EXPORT_ZIP", True)
    intelligence_provider: str = os.getenv("INTELLIGENCE_PROVIDER", "rules").strip().lower()

    batch_min_score: int = _int("BATCH_MIN_SCORE", 55)
    batch_size: int = _int("BATCH_SIZE", 50)
    batch_preview_photos: int = _int("BATCH_PREVIEW_PHOTOS", 10)

    telegram_bot_token: str = os.getenv("TELEGRAM_BOT_TOKEN", "").strip()
    telegram_chat_id: str = os.getenv("TELEGRAM_CHAT_ID", "").strip()
    telegram_allowed_user_ids: tuple[str, ...] = _csv("TELEGRAM_ALLOWED_USER_IDS", os.getenv("TELEGRAM_CHAT_ID", ""))
    reminder_poll_seconds: int = _int("REMINDER_POLL_SECONDS", 30)

    commoncrawl_graphinfo: str = os.getenv("COMMONCRAWL_GRAPHINFO", "https://index.commoncrawl.org/graphinfo.json").strip()
    # Stable fallback release bundled with 3.1.5. It is used only when graphinfo
    # cannot be reached; the URL remains immutable even after newer graphs appear.
    commoncrawl_fallback_release: str = os.getenv("COMMONCRAWL_FALLBACK_RELEASE", "cc-main-2026-may-jun-jul").strip()
    commoncrawl_connect_timeout: float = _float("COMMONCRAWL_CONNECT_TIMEOUT", 20.0)
    commoncrawl_stream_timeout: float = _float("COMMONCRAWL_STREAM_TIMEOUT", 60.0)
    commoncrawl_retries: int = _int("COMMONCRAWL_RETRIES", 2)
    domain_pool_file: Path = WORKSPACE / 'data' / 'demo_domains.txt' if INVESTOR_DEMO else _domain_pool_path()
    default_domain_pool_size: int = _int("DEFAULT_DOMAIN_POOL_SIZE", 50_000)
    min_domain_pool_size: int = _int("MIN_DOMAIN_POOL_SIZE", 25_000)
    priority_min_harmonic_rank: int = _int("PRIORITY_MIN_HARMONIC_RANK", 100_000)
    priority_max_harmonic_rank: int = _int("PRIORITY_MAX_HARMONIC_RANK", 8_000_000)
    priority_min_name_quality: int = _int("PRIORITY_MIN_NAME_QUALITY", 58)
    priority_max_hosts: int = _int("PRIORITY_MAX_HOSTS", 250)

    # Commercial builds should use license_cloud so candidate acquisition is server-authoritative.
    pool_provider: str = ("license_cloud" if COMMERCIAL_BUILD else os.getenv("POOL_PROVIDER", "local_commoncrawl").strip().lower())
    cloud_pool_chunk_size: int = _int("CLOUD_POOL_CHUNK_SIZE", 2_000)

    pagespeed_enabled: bool = _bool("PAGESPEED_ENABLED", False)
    pagespeed_api_key: str = os.getenv("PAGESPEED_API_KEY", "").strip()
    pagespeed_threshold: int = _int("PAGESPEED_THRESHOLD", 58)
    pagespeed_max_per_run: int = _int("PAGESPEED_MAX_PER_RUN", 100)

    openai_api_key: str = os.getenv("OPENAI_API_KEY", "").strip()
    openai_vision_model: str = os.getenv("OPENAI_VISION_MODEL", "gpt-5.6").strip()
    vision_enabled: bool = _bool("VISION_ENABLED", False)
    vision_threshold: int = _int("VISION_THRESHOLD", 45)
    vision_max_per_run: int = _int("VISION_MAX_PER_RUN", 100)
    concept_enabled: bool = _bool("CONCEPT_ENABLED", True)
    ai_qualification_enabled: bool = _bool("AI_QUALIFICATION_ENABLED", False)
    ai_qualification_threshold: int = _int("AI_QUALIFICATION_THRESHOLD", 68)
    ai_qualification_max_per_run: int = _int("AI_QUALIFICATION_MAX_PER_RUN", 80)

    proxy_urls: tuple[str, ...] = _csv("PROXY_URLS", "")
    proxy_healthcheck_url: str = os.getenv("PROXY_HEALTHCHECK_URL", "https://example.com/").strip()
    proxy_failure_cooldown_seconds: int = _int("PROXY_FAILURE_COOLDOWN_SECONDS", 300)

    bitrix_webhook_url: str = os.getenv("BITRIX_WEBHOOK_URL", "").strip()
    amocrm_base_url: str = os.getenv("AMOCRM_BASE_URL", "").strip().rstrip("/")
    amocrm_access_token: str = os.getenv("AMOCRM_ACCESS_TOKEN", "").strip()
    generic_webhook_url: str = os.getenv("GENERIC_WEBHOOK_URL", "").strip()

    # Licensing. No client-side bypass is supported in commercial mode.
    licensing_required: bool = (True if COMMERCIAL_BUILD else _bool("LICENSING_REQUIRED", True))
    license_server_url: str = os.getenv("LICENSE_SERVER_URL", DEFAULT_LICENSE_SERVER_URL).strip().rstrip("/")
    license_public_key_file: Path = ROOT / os.getenv("LICENSE_PUBLIC_KEY_FILE", "app/license_public.pem")
    license_lease_cache: Path = ROOT / "data" / "license_lease.json"
    license_device_key: Path = ROOT / "data" / "device_ed25519_private.pem"
    license_installation_file: Path = ROOT / "data" / "installation.json"
    license_refresh_before_minutes: int = _int("LICENSE_REFRESH_BEFORE_MINUTES", 60)
    license_offline_grace_hours: int = _int("LICENSE_OFFLINE_GRACE_HOURS", 72)
    license_request_timeout: float = _float("LICENSE_REQUEST_TIMEOUT", 12.0)

    update_channel: str = os.getenv("UPDATE_CHANNEL", DEFAULT_UPDATE_CHANNEL).strip()
    auto_update_check: bool = _bool("AUTO_UPDATE_CHECK", True)

    background_refresh_enabled: bool = _bool("BACKGROUND_REFRESH_ENABLED", False)
    background_refresh_hour: int = _int("BACKGROUND_REFRESH_HOUR", 4)
    background_refresh_limit: int = _int("BACKGROUND_REFRESH_LIMIT", 1_000)

    log_level: str = os.getenv("LOG_LEVEL", "INFO").upper()

    def ensure_dirs(self) -> None:
        for p in (
            self.data_dir, self.screenshots_dir, self.concepts_dir, self.exports_dir,
            self.backups_dir, self.logs_dir, self.updates_dir,
        ):
            p.mkdir(parents=True, exist_ok=True)


settings = Settings()
settings.ensure_dirs()
