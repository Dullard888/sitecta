from __future__ import annotations

import asyncio
import subprocess
import sys
import time
from pathlib import Path
from typing import Awaitable, Callable

from playwright.async_api import async_playwright, Browser, Error as PlaywrightError, Page
from .config import settings
from .naming import site_slug

StatusCB = Callable[[dict], Awaitable[None]]


class RendererUnavailable(RuntimeError):
    pass


class Renderer:
    def __init__(self, status_cb: StatusCB | None = None, output_dir: str | Path | None = None):
        self.dir = Path(output_dir) if output_dir else settings.screenshots_dir
        self.dir.mkdir(parents=True, exist_ok=True)
        self._pw = None
        self.browser: Browser | None = None
        self.sem = asyncio.Semaphore(max(1, settings.render_concurrency))
        self.status_cb = status_cb

    async def _status(self, **payload):
        if self.status_cb:
            await self.status_cb(payload)

    @staticmethod
    def _install_chromium_sync() -> None:
        proc = subprocess.run(
            [sys.executable, "-m", "playwright", "install", "chromium"],
            check=False,
            capture_output=True,
            text=True,
        )
        if proc.returncode != 0:
            detail = (proc.stderr or proc.stdout or "unknown playwright install error").strip()
            raise RendererUnavailable(f"Playwright Chromium install failed: {detail[-1800:]}")

    async def __aenter__(self):
        await self._status(phase="browser_check")
        self._pw = await async_playwright().start()
        try:
            self.browser = await self._pw.chromium.launch(headless=True)
            return self
        except PlaywrightError as exc:
            text = str(exc).lower()
            needs_install = "executable doesn't exist" in text or "playwright install" in text
            if not needs_install:
                try:
                    await self._pw.stop()
                finally:
                    self._pw = None
                raise RendererUnavailable(str(exc)) from exc

        try:
            await self._status(phase="browser_install")
            await asyncio.to_thread(self._install_chromium_sync)
            await self._status(phase="browser_check", browser_installed=True)
            self.browser = await self._pw.chromium.launch(headless=True)
            return self
        except Exception as retry_exc:
            try:
                if self._pw:
                    await self._pw.stop()
            finally:
                self._pw = None
            if isinstance(retry_exc, RendererUnavailable):
                raise
            raise RendererUnavailable(str(retry_exc)) from retry_exc

    async def __aexit__(self, exc_type, exc, tb):
        if self.browser:
            await self.browser.close()
        if self._pw:
            await self._pw.stop()

    @staticmethod
    async def _wait_fonts(page: Page) -> None:
        try:
            await page.evaluate(
                """async () => {
                    if (document.fonts && document.fonts.ready) {
                        await Promise.race([
                            document.fonts.ready,
                            new Promise(resolve => setTimeout(resolve, 2500))
                        ]);
                    }
                }"""
            )
        except Exception:
            pass

    @staticmethod
    async def _wait_visible_images(page: Page) -> None:
        """Wait briefly for images that can actually affect the current viewport.

        Lazy images below the fold are deliberately ignored so a badly written site
        cannot block the scanner forever.
        """
        try:
            await page.evaluate(
                """async () => {
                    const imgs = [...document.images].filter(img => {
                        const r = img.getBoundingClientRect();
                        return r.bottom >= -200 && r.top <= innerHeight + 300 && r.right >= -100 && r.left <= innerWidth + 100;
                    });
                    const pending = imgs.filter(img => !img.complete).map(img => new Promise(resolve => {
                        const done = () => resolve();
                        img.addEventListener('load', done, {once:true});
                        img.addEventListener('error', done, {once:true});
                    }));
                    if (pending.length) {
                        await Promise.race([
                            Promise.allSettled(pending),
                            new Promise(resolve => setTimeout(resolve, 3000))
                        ]);
                    }
                }"""
            )
        except Exception:
            pass

    @staticmethod
    async def _layout_signature(page: Page) -> dict:
        try:
            return await page.evaluate(
                """() => {
                    const root = document.documentElement;
                    const body = document.body || root;
                    const hero = document.querySelector('main, header, [role="main"], body > div');
                    const r = hero ? hero.getBoundingClientRect() : body.getBoundingClientRect();
                    return {
                        w: Math.round(Math.max(root.scrollWidth, body.scrollWidth)),
                        h: Math.round(Math.max(root.scrollHeight, body.scrollHeight)),
                        x: Math.round(r.x), y: Math.round(r.y),
                        rw: Math.round(r.width), rh: Math.round(r.height),
                        nodes: document.getElementsByTagName('*').length,
                        text: Math.min(200000, (body.innerText || '').length)
                    };
                }"""
            )
        except Exception:
            return {}

    @staticmethod
    def _same_layout(a: dict, b: dict) -> bool:
        if not a or not b:
            return False
        # Small differences are common due to antialiasing/scrollbars; meaningful
        # async reflow normally changes several pixels, node count or text length.
        for key in ("w", "h", "x", "y", "rw", "rh"):
            if abs(int(a.get(key, 0)) - int(b.get(key, 0))) > 3:
                return False
        if abs(int(a.get("nodes", 0)) - int(b.get("nodes", 0))) > 2:
            return False
        if abs(int(a.get("text", 0)) - int(b.get("text", 0))) > 8:
            return False
        return True

    async def _wait_visual_stability(self, page: Page, *, include_network: bool = True) -> dict:
        """Best-effort settle phase for SPAs, font swaps and delayed layout shifts."""
        started = time.monotonic()
        max_seconds = max(1.0, settings.render_stability_timeout_ms / 1000)

        # `load` is useful for ordinary sites. `networkidle` is best-effort only:
        # analytics/chat widgets can keep connections alive forever.
        try:
            await page.wait_for_load_state("load", timeout=min(6000, settings.render_stability_timeout_ms))
        except Exception:
            pass
        if include_network:
            try:
                await page.wait_for_load_state("networkidle", timeout=min(3000, settings.render_stability_timeout_ms))
            except Exception:
                pass
        await self._wait_fonts(page)
        await self._wait_visible_images(page)

        interval = max(100, settings.render_stability_interval_ms) / 1000
        required = max(2, settings.render_stable_samples)
        previous: dict = {}
        stable = 0
        samples = 0
        while time.monotonic() - started < max_seconds:
            current = await self._layout_signature(page)
            samples += 1
            if self._same_layout(previous, current):
                stable += 1
                if stable >= required:
                    return {"layout_stable": True, "layout_samples": samples}
            else:
                stable = 0
            previous = current
            await asyncio.sleep(interval)
        return {"layout_stable": False, "layout_samples": samples}

    async def inspect(self, url: str, domain: str) -> dict:
        assert self.browser
        async with self.sem:
            context = await self.browser.new_context(
                viewport={"width": 390, "height": 844},
                device_scale_factor=1,
                user_agent=settings.user_agent,
                ignore_https_errors=True,
            )
            page = await context.new_page()
            try:
                await page.goto(
                    url,
                    wait_until="domcontentloaded",
                    timeout=settings.render_navigation_timeout_ms,
                )
                mobile_stability = await self._wait_visual_stability(page, include_network=True)
                if not mobile_stability.get("layout_stable"):
                    # One bounded retry catches late cookie banners, lazy hero
                    # images and SPA hydration without letting a broken site
                    # block the whole scan indefinitely.
                    await page.wait_for_timeout(900)
                    mobile_stability = await self._wait_visual_stability(page, include_network=False)
                metrics = await page.evaluate(
                    """
                    () => {
                      const root = document.documentElement;
                      const body = document.body || root;
                      const overflow = Math.max(root.scrollWidth, body.scrollWidth) > window.innerWidth + 8;
                      const width = Math.max(root.scrollWidth, body.scrollWidth);
                      const nodes = [...document.querySelectorAll('body *')].filter(el => {
                        const s = getComputedStyle(el);
                        return el.children.length === 0 && (el.textContent || '').trim().length > 2 && s.display !== 'none';
                      }).slice(0, 1200);
                      let tiny = 0, total = 0;
                      for (const el of nodes) {
                        const px = parseFloat(getComputedStyle(el).fontSize || '0');
                        if (px > 0) { total++; if (px < 12) tiny++; }
                      }
                      return {
                        horizontal_overflow: overflow,
                        tiny_text_ratio: total ? tiny / total : 0,
                        viewport_fit_ratio: width / window.innerWidth,
                      };
                    }
                    """
                )
                safe = site_slug(domain)
                mobile = self.dir / f"{safe}_mobile.png"
                await page.screenshot(path=str(mobile), full_page=False, animations="disabled")

                # A viewport switch can trigger an entirely different responsive
                # layout, lazy resources and a second font/image reflow. Settle again.
                await page.set_viewport_size({"width": 1440, "height": 1000})
                desktop_stability = await self._wait_visual_stability(page, include_network=False)
                if not desktop_stability.get("layout_stable"):
                    await page.wait_for_timeout(900)
                    desktop_stability = await self._wait_visual_stability(page, include_network=False)
                desktop = self.dir / f"{safe}_desktop.png"
                await page.screenshot(path=str(desktop), full_page=False, animations="disabled")

                metrics.update({
                    "mobile_screenshot_path": str(mobile),
                    "desktop_screenshot_path": str(desktop),
                    "rendered_url": page.url,
                    "mobile_layout_stable": bool(mobile_stability.get("layout_stable")),
                    "desktop_layout_stable": bool(desktop_stability.get("layout_stable")),
                    "render_layout_stable": bool(mobile_stability.get("layout_stable")) and bool(desktop_stability.get("layout_stable")),
                })
                return metrics
            finally:
                await context.close()
