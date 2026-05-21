#!/usr/bin/env python3
"""
Stealth Browser v2 — AI-Native & Token-Efficient

Multi-engine anti-detection browser returning clean markdown.
Primary consumer: LLM agents. Output is structured, compact, and silent by default.

Engines: camofox, puppeteer, nodriver, agent, datadome
Fallback: datadome → camofox → puppeteer → nodriver → agent

Usage:
    python3 stealth-browser.py navigate <URL> --json
    python3 stealth-browser.py navigate <URL> --json --fingerprint random
    python3 stealth-browser.py navigate <URL> --json --verbose
    python3 stealth-browser.py --engine puppeteer navigate <URL> --json
    python3 stealth-browser.py navigate <DOI> --json --cookies ~/.hermes/cookies/elsevier.json

Legacy features in stealth-browser-legacy.py: proxy, keep-alive, daemon, status, metrics, memory guard.
"""

import argparse
import asyncio
import hashlib
import json
import os
import random
import re
import subprocess
import sys
import time
import uuid
import urllib.request
import urllib.error
from contextlib import redirect_stdout
from pathlib import Path
from urllib.parse import urljoin, urlparse

# ─── Path Constants ────────────────────────────────────────────────────────

HOME = Path(os.environ.get("HOME", str(Path.home())))
HERMES = HOME / ".hermes"
SCRIPTS = HERMES / "scripts"
COOKIE_DIR = HERMES / "cookies"

# ─── Engine Selection Map ──────────────────────────────────────────────────

SITE_ENGINE_MAP = {
    "sciencedirect.com": "datadome",
    "elsevier.com": "datadome",
    "clinicalkey.com": "nodriver",
    "journals.lww.com": "puppeteer",
    "wolterskluwer.com": "puppeteer",
    "nejm.org": "puppeteer",
    "thelancet.com": "puppeteer",
    "bmj.com": "puppeteer",
    "jamanetwork.com": "puppeteer",
    "cell.com": "puppeteer",
    "jacionline.org": "puppeteer",
    "annals.org": "puppeteer",
    "academic.oup.com": "puppeteer",
    "cloudflare.com": "camofox",
    "gastrojournal.org": "camofox",
    "mayoclinicproceedings.org": "camofox",
    "nature.com": "camofox",
    "openathens.net": "camofox",
    "pubmed.ncbi.nlm.nih.gov": "agent",
    "scholar.google.com": "camofox",
}

FALLBACK_CHAIN = ["camofox", "puppeteer", "nodriver", "agent"]

BLOCKED_MARKERS = [
    "cloudflare", "cf-browser-verification", "just a moment",
    "checking your browser", "please turn javascript on",
    "datadome", "ddtests", "captcha", "verify you are human",
    "access denied",
]

ENGINE_TIMEOUTS = {
    "camofox": 30, "puppeteer": 45, "nodriver": 60, "agent": 20, "datadome": 120,
}

# ─── Fingerprint Profiles ──────────────────────────────────────────────────

_HW_CONCURRENCY = [4, 8, 12, 16]
_PLUGINS_COUNT = [3, 4, 5]
_SCREEN_RESOLUTIONS = ["1920x1080", "2560x1440", "1680x1050", "1440x900"]
_TIMEZONES = [
    "America/New_York", "America/Chicago", "America/Los_Angeles",
    "Europe/London", "Europe/Berlin", "Asia/Tokyo", "Asia/Hong_Kong",
]
_TIMEZONE_VIEWPORTS = {
    "America/New_York":   ["1920x1080", "1680x1050", "1440x900"],
    "America/Chicago":    ["1920x1080", "1680x1050", "1440x900"],
    "America/Los_Angeles": ["2560x1440", "1920x1080", "1680x1050"],
    "Europe/London":      ["1920x1080", "2560x1440", "1680x1050"],
    "Europe/Berlin":      ["1920x1080", "2560x1440", "1680x1050"],
    "Asia/Tokyo":         ["1920x1080", "2560x1440", "1440x900"],
    "Asia/Hong_Kong":     ["1920x1080", "2560x1440", "1440x900"],
}

# ─── JS Content Extractor ──────────────────────────────────────────────────
# Injected via camofox /evaluate. Finds main content, strips noise, returns HTML.

JS_EXTRACTOR = r"""
(function() {
    function hasMinText(el, n) {
        return (el.textContent || '').replace(/\s+/g, ' ').trim().length >= n;
    }
    function removeNoise(container) {
        var selectors = [
            'nav', 'footer', 'header', 'aside',
            '[role="navigation"]', '[role="banner"]', '[role="contentinfo"]',
        ];
        var noiseClasses = /cookie|banner|advertisement|advert|sidebar|widget|comment|related|recommend|share|social|popup|modal|newsletter/i;
        // Remove elements by tag/role
        for (var i = 0; i < selectors.length; i++) {
            var els = container.querySelectorAll(selectors[i]);
            for (var j = 0; j < els.length; j++) els[j].remove();
        }
        // Remove elements by class/id noise pattern
        var all = container.querySelectorAll('*');
        for (var k = 0; k < all.length; k++) {
            var el = all[k];
            var id = (el.id || '').toLowerCase();
            var cls = ((el.getAttribute('class') || '') + ' ' + (el.getAttribute('data-module') || '')).toLowerCase();
            if (noiseClasses.test(id) || noiseClasses.test(cls)) {
                try { el.remove(); } catch(e) {}
            }
        }
        // Remove hidden elements
        var hidden = container.querySelectorAll('[aria-hidden="true"], [hidden], [style*="display: none"], [style*="display:none"]');
        for (var h = 0; h < hidden.length; h++) try { hidden[h].remove(); } catch(e) {}
    }
    function scoreElement(el) {
        var text = (el.textContent || '').replace(/\s+/g, ' ').trim();
        return text.length / ((el.querySelectorAll('*').length || 0) + 1);
    }
    // Phase 1: semantic match
    var semantic = [
        'article', 'main', '[role="main"]', '.post-content', '.article-body',
        '.entry-content', '#content', '.main-content', '[data-component="article-body"]',
    ];
    var best = null;
    for (var i = 0; i < semantic.length; i++) {
        try {
            var el = document.querySelector(semantic[i]);
            if (el && hasMinText(el, 100)) { best = el.cloneNode(true); break; }
        } catch(e) {}
    }
    // Phase 2: score-based fallback
    if (!best) {
        var candidates = document.querySelectorAll('div, section');
        var highScore = 0;
        for (var j = 0; j < candidates.length; j++) {
            if (hasMinText(candidates[j], 200)) {
                var s = scoreElement(candidates[j]);
                if (s > highScore) { highScore = s; best = candidates[j].cloneNode(true); }
            }
        }
    }
    // Phase 3: noise removal
    if (best) {
        removeNoise(best);
        var html = best.innerHTML || '';
    } else {
        // Fallback: full body as last resort
        var body = document.body.cloneNode(true);
        removeNoise(body);
        var html = body.innerHTML || '';
    }
    return JSON.stringify({
        title: document.title || '',
        html: html,
        url: window.location.href || ''
    });
})()
"""

# ─── Structured Error ──────────────────────────────────────────────────────

class EngineError:
    def __init__(self, code, message, engine="unknown", recoverable=True):
        self.code = code
        self.message = message
        self.engine = engine
        self.recoverable = recoverable

    def to_dict(self):
        return {"error": {"code": self.code, "message": self.message}}

# ─── Retry with Exponential Backoff ────────────────────────────────────────

RETRYABLE_CODES = {"NETWORK", "TIMEOUT"}
MAX_RETRIES = 3

def _retry_with_backoff(fn, engine_name, url, verbose=False):
    last_error = None
    for attempt in range(MAX_RETRIES):
        try:
            result = fn()
            if isinstance(result, EngineError) and result.code in RETRYABLE_CODES:
                last_error = result
                if attempt < MAX_RETRIES - 1:
                    delay = min(2 ** attempt, 8.0)
                    if verbose:
                        print(f"  [{engine_name} {result.code} — retry {attempt + 1}/{MAX_RETRIES - 1} in {delay:.0f}s]",
                              file=sys.stderr)
                    time.sleep(delay)
                    continue
                return (result, attempt > 0)
            return (result, attempt > 0)
        except Exception as e:
            last_error = EngineError("ENGINE_CRASH", str(e), engine_name, recoverable=True)
            if attempt < MAX_RETRIES - 1:
                delay = min(2 ** attempt, 8.0)
                if verbose:
                    print(f"  [{engine_name} crashed — retry {attempt + 1}/{MAX_RETRIES - 1} in {delay:.0f}s]",
                          file=sys.stderr)
                time.sleep(delay)
                continue
            return (last_error, attempt > 0)
    return (last_error, True)

# ─── Circuit Breaker ───────────────────────────────────────────────────────

class CircuitBreaker:
    FAIL_THRESHOLD = 3
    WINDOW_SECONDS = 60
    COOLDOWN_SECONDS = 300

    def __init__(self):
        self._failures = {}     # engine → [timestamps]
        self._open_until = {}   # engine → cooldown_end
        self._half_open_probe = {}

    def allow(self, engine_name, verbose=False):
        now = time.time()
        if engine_name in self._open_until:
            if now < self._open_until[engine_name]:
                if engine_name not in self._half_open_probe:
                    self._half_open_probe[engine_name] = True
                    if verbose:
                        print(f"  [circuit: {engine_name} HALF_OPEN — probing]", file=sys.stderr)
                    return True
                return False
            else:
                del self._open_until[engine_name]
                self._half_open_probe.pop(engine_name, None)
                self._failures.pop(engine_name, None)
                if verbose:
                    print(f"  [circuit: {engine_name} CLOSED — cooldown expired]", file=sys.stderr)
        return True

    def record_failure(self, engine_name, verbose=False):
        now = time.time()
        self._failures.setdefault(engine_name, []).append(now)
        cutoff = now - self.WINDOW_SECONDS
        self._failures[engine_name] = [t for t in self._failures[engine_name] if t > cutoff]
        if len(self._failures[engine_name]) >= self.FAIL_THRESHOLD:
            self._open_until[engine_name] = now + self.COOLDOWN_SECONDS
            if verbose:
                print(f"  [circuit: {engine_name} OPEN — {self.FAIL_THRESHOLD} failures in "
                      f"{self.WINDOW_SECONDS}s, cooldown {self.COOLDOWN_SECONDS}s]", file=sys.stderr)

    def record_success(self, engine_name):
        self._failures.pop(engine_name, None)
        self._open_until.pop(engine_name, None)
        self._half_open_probe.pop(engine_name, None)

_CIRCUIT_BREAKER = CircuitBreaker()

# ─── Markdown Converter ────────────────────────────────────────────────────

class MarkdownConverter:
    """Pure-Python HTML-to-Markdown via bs4 tree walk."""

    BLOCK_TAGS = {'p', 'div', 'section', 'article', 'main', 'blockquote', 'pre', 'hr',
                  'h1', 'h2', 'h3', 'h4', 'h5', 'h6', 'ul', 'ol', 'li', 'table', 'tr', 'br'}
    INLINE_TAGS = {'a', 'strong', 'b', 'em', 'i', 'code', 'span', 'img', 'sub', 'sup'}

    def __init__(self, base_url=""):
        self.base_url = base_url
        self._out = []
        self._list_depth = 0

    def convert(self, html):
        from bs4 import BeautifulSoup
        self._out = []
        soup = BeautifulSoup(html, 'lxml')
        self._convert_node(soup)
        # Collapse 3+ newlines to 2
        text = ''.join(self._out)
        text = re.sub(r'\n{3,}', '\n\n', text)
        return text.strip()

    def _convert_node(self, el):
        for child in el.children if hasattr(el, 'children') else []:
            name = getattr(child, 'name', None)

            if name is None:
                # Text node
                txt = str(child)
                if self._list_depth == 0 and not self._out:
                    txt = txt.lstrip()
                if txt:
                    self._out.append(txt)
                continue

            if name in ('h1', 'h2', 'h3', 'h4', 'h5', 'h6'):
                level = int(name[1])
                self._out.append(f"\n\n{'#' * level} ")
                self._inline_children(child)
                self._out.append('\n\n')

            elif name == 'p':
                self._out.append('\n\n')
                self._inline_children(child)
                self._out.append('\n\n')

            elif name == 'br':
                self._out.append('\n')

            elif name == 'hr':
                self._out.append('\n\n---\n\n')

            elif name == 'blockquote':
                self._out.append('\n\n')
                self._out.append('> ')
                self._convert_node(child)
                self._out.append('\n\n')

            elif name == 'pre':
                self._out.append('\n\n```\n')
                code = child.find('code')
                self._out.append(code.get_text() if code else child.get_text())
                self._out.append('\n```\n\n')

            elif name == 'ul':
                self._list_depth += 1
                self._out.append('\n')
                self._convert_node(child)
                self._list_depth -= 1
                self._out.append('\n')

            elif name == 'ol':
                self._list_depth += 1
                self._out.append('\n')
                # Numbered list items — we track index via the li handler
                self._li_counter = 0
                self._convert_node(child)
                self._list_depth -= 1
                self._out.append('\n')

            elif name == 'li':
                prefix = '  ' * (self._list_depth - 1)
                if hasattr(self, '_li_counter'):
                    self._li_counter += 1
                    self._out.append(f"{prefix}{self._li_counter}. ")
                else:
                    self._out.append(f"{prefix}- ")
                self._inline_children(child)
                self._out.append('\n')

            elif name == 'table':
                self._convert_table(child)

            elif name in ('div', 'section', 'article', 'main', 'span', 'figure', 'figcaption'):
                self._convert_node(child)

            elif name in self.INLINE_TAGS:
                self._inline_element(child)

            elif name in ('a',):
                self._inline_element(child)

            elif name == 'img':
                self._inline_element(child)

            elif name == 'strong' or name == 'b':
                pass  # handled in _inline_children

            else:
                # Unknown tag — recurse
                self._convert_node(child)

    def _inline_children(self, el):
        for child in el.children if hasattr(el, 'children') else []:
            name = getattr(child, 'name', None)
            if name is None:
                txt = str(child)
                if txt:
                    self._out.append(txt)
            elif name == 'a':
                href = child.get('href', '')
                if href:
                    resolved = urljoin(self.base_url, href) if self.base_url else href
                    self._out.append(f"[")
                    for c in child.children if hasattr(child, 'children') else []:
                        cn = getattr(c, 'name', None)
                        if cn is None:
                            self._out.append(str(c))
                        elif cn in ('strong', 'b'):
                            self._out.append('**')
                            self._inline_children(c)
                            self._out.append('**')
                        elif cn in ('em', 'i'):
                            self._out.append('*')
                            self._inline_children(c)
                            self._out.append('*')
                        elif cn == 'code':
                            self._out.append(f"`{c.get_text()}`")
                        elif cn == 'img':
                            self._out.append(self._img_md(c))
                        else:
                            self._inline_children(c)
                    self._out.append(f"]({resolved})")
                else:
                    self._inline_children(child)
            elif name in ('strong', 'b'):
                self._out.append('**')
                self._inline_children(child)
                self._out.append('**')
            elif name in ('em', 'i'):
                self._out.append('*')
                self._inline_children(child)
                self._out.append('*')
            elif name == 'code':
                self._out.append(f"`{child.get_text()}`")
            elif name == 'img':
                self._out.append(self._img_md(child))
            elif name == 'br':
                self._out.append('\n')
            elif name in ('sub', 'sup', 'span'):
                self._inline_children(child)
            else:
                self._inline_children(child)

    def _inline_element(self, el):
        name = getattr(el, 'name', '')
        if name == 'a':
            href = el.get('href', '')
            if href:
                resolved = urljoin(self.base_url, href) if self.base_url else href
                text = el.get_text().strip()
                if text:
                    self._out.append(f"[{text}]({resolved})")
                else:
                    self._out.append(f"[]( {resolved})")
            else:
                self._inline_children(el)
        elif name in ('strong', 'b'):
            self._out.append('**')
            self._inline_children(el)
            self._out.append('**')
        elif name in ('em', 'i'):
            self._out.append('*')
            self._inline_children(el)
            self._out.append('*')
        elif name == 'code':
            self._out.append(f"`{el.get_text()}`")
        elif name == 'img':
            self._out.append(self._img_md(el))
        else:
            self._inline_children(el)

    def _img_md(self, el):
        alt = el.get('alt', '') or ''
        src = el.get('src', '') or ''
        if src:
            resolved = urljoin(self.base_url, src) if self.base_url else src
        else:
            resolved = ''
        return f"![{alt}]({resolved})"

    def _convert_table(self, table):
        rows = table.find_all('tr')
        if not rows:
            return
        self._out.append('\n\n')
        # Header row
        headers = rows[0].find_all(['th', 'td'])
        col_count = len(headers) if headers else max(len(r.find_all(['td', 'th'])) for r in rows)
        if headers:
            cells = [h.get_text().strip() for h in headers]
            self._out.append('| ' + ' | '.join(cells) + ' |\n')
        else:
            # First row as cells
            cells = [c.get_text().strip() for c in rows[0].find_all('td')]
            self._out.append('| ' + ' | '.join(cells) + ' |\n')
            rows = rows[1:]
        self._out.append('| ' + ' | '.join(['---'] * col_count) + ' |\n')
        # Data rows (skip header if already printed)
        for row in (rows[1:] if headers else rows):
            cells = [c.get_text().strip() for c in row.find_all(['td', 'th'])]
            if cells:
                # Pad to match column count
                while len(cells) < col_count:
                    cells.append('')
                self._out.append('| ' + ' | '.join(cells[:col_count]) + ' |\n')
        self._out.append('\n\n')

# ─── Memory Guard ──────────────────────────────────────────────────────────

MEMORY_REQUIREMENTS_MB = {
    "nodriver": 800, "puppeteer": 600, "datadome": 800,
    "camofox": 100, "agent": 100,
}

def _check_memory_guard(engine_name, verbose=False):
    required = MEMORY_REQUIREMENTS_MB.get(engine_name, 300)
    try:
        with open("/proc/meminfo") as f:
            for line in f:
                if line.startswith("MemAvailable:"):
                    available = int(line.split()[1]) // 1024
                    break
            else:
                return  # can't read, skip guard
    except Exception:
        return

    if verbose:
        print(f"  [memory: {available}MB free, need {required}MB for {engine_name}]", file=sys.stderr)

    if available >= required:
        return

    # Try freeing camofox (~300-400MB)
    try:
        result = subprocess.run(["pgrep", "-f", "camoufox"], capture_output=True, text=True, timeout=5)
        if result.stdout.strip():
            subprocess.run(["kill", "-TERM"] + result.stdout.strip().split(), timeout=5)
            time.sleep(2)
            with open("/proc/meminfo") as f:
                for line in f:
                    if line.startswith("MemAvailable:"):
                        available = int(line.split()[1]) // 1024
                        break
    except Exception:
        pass

    if available >= required:
        if verbose:
            print(f"  [memory: {available}MB after cleanup — proceeding]", file=sys.stderr)
        return

    if verbose:
        print(f"  [memory: REFUSING {engine_name} — only {available}MB, need {required}MB]", file=sys.stderr)
    raise SystemExit(1)

# ─── Fingerprint Rotation ─────────────────────────────────────────────────

def _pick_fingerprint(seed=None, randomize=True):
    if seed is not None and not randomize:
        h = hashlib.sha256(seed.encode()).digest()
        tz = _TIMEZONES[h[0] % len(_TIMEZONES)]
        hw = _HW_CONCURRENCY[h[1] % len(_HW_CONCURRENCY)]
        pl = _PLUGINS_COUNT[h[2] % len(_PLUGINS_COUNT)]
        vp_pool = _TIMEZONE_VIEWPORTS.get(tz, _SCREEN_RESOLUTIONS)
        screen = vp_pool[h[3] % len(vp_pool)]
    else:
        tz = random.choice(_TIMEZONES)
        hw = random.choice(_HW_CONCURRENCY)
        pl = random.choice(_PLUGINS_COUNT)
        vp_pool = _TIMEZONE_VIEWPORTS.get(tz, _SCREEN_RESOLUTIONS)
        screen = random.choice(vp_pool)
    w, _, h = screen.partition("x")
    return {
        "hw_concurrency": hw, "plugins_count": pl, "screen": screen,
        "timezone": tz, "viewport_w": int(w), "viewport_h": int(h),
    }

# ─── Camofox Watchdog ──────────────────────────────────────────────────────

def _ensure_camofox_running(verbose=False):
    try:
        req = urllib.request.Request("http://localhost:9377/health")
        with urllib.request.urlopen(req, timeout=3) as r:
            if json.loads(r.read()).get("ok"):
                return True
    except Exception:
        pass

    if verbose:
        print("  [camofox: server DOWN — attempting restart...]", file=sys.stderr)
    try:
        subprocess.Popen(
            [str(HOME / ".local/bin/node"), "server.js"],
            cwd=str(HOME / "camofox-browser"),
            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
            start_new_session=True,
        )
        for i in range(10):
            time.sleep(1.5)
            try:
                req = urllib.request.Request("http://localhost:9377/health")
                with urllib.request.urlopen(req, timeout=3) as r:
                    if json.loads(r.read()).get("ok"):
                        if verbose:
                            print("  [camofox: server RESTARTED successfully]", file=sys.stderr)
                        return True
            except Exception:
                pass
        if verbose:
            print("  [camofox: restart TIMED OUT after 15s]", file=sys.stderr)
    except Exception as e:
        if verbose:
            print(f"  [camofox: restart FAILED: {e}]", file=sys.stderr)
    return False

# ─── Cookie Helpers ────────────────────────────────────────────────────────

def _validate_cookies(cookies_file, verbose=False):
    """Check cookie file exists and looks valid. Returns valid path or None."""
    cf = Path(cookies_file)
    if not cf.exists():
        if verbose:
            print(f"  [cookies: file not found: {cookies_file}]", file=sys.stderr)
        return None
    try:
        data = json.loads(cf.read_text())
        if not isinstance(data, dict) or len(data) == 0:
            if verbose:
                print(f"  [cookies: empty or invalid format in {cookies_file}]", file=sys.stderr)
            return None
    except Exception:
        if verbose:
            print(f"  [cookies: invalid JSON in {cookies_file}]", file=sys.stderr)
        return None
    return str(cf)

# ─── Content Validation ────────────────────────────────────────────────────

def _validate_content(result, verbose=False):
    """Check result for anti-bot blocks, empty content, or JS shells."""
    text = result.get("text", "") or result.get("markdown", "")
    if not text or len(text) < 50:
        return EngineError("EMPTY_CONTENT", "Page returned insufficient content", result.get("engine", "unknown"))
    body_lower = text.lower()
    for marker in BLOCKED_MARKERS:
        if marker in body_lower:
            return EngineError("BLOCKED", "Anti-bot challenge detected", result.get("engine", "unknown"))
    return None

def _detect_js_rendering(html_snapshot):
    """Check if a page is an SPA shell (needs JS to render real content)."""
    if not html_snapshot:
        return False
    markers = ['id="root"', 'id="app"', 'ng-app', 'data-reactroot', '__NEXT_DATA__', 'v-cloak']
    return any(m in html_snapshot for m in markers)

# ─── Cloudflare Challenge Wait ───────────────────────────────────────────────

def _wait_for_challenge_resolve(engine, tab_id, uid, max_wait=30):
    """Poll page title until Cloudflare/Turnstile challenge resolves."""
    challenge_titles = ["just a moment", "checking your browser",
                        "please turn javascript", "attention required"]
    for _ in range(max_wait // 2):
        time.sleep(2)
        try:
            body = json.dumps({"userId": uid, "expression": "document.title"}).encode()
            req = urllib.request.Request(f"{engine.BASE}/tabs/{tab_id}/evaluate",
                                         data=body,
                                         headers={"Content-Type": "application/json"})
            with urllib.request.urlopen(req, timeout=5) as r:
                title = json.loads(r.read()).get("result", "")
            if not any(m in title.lower() for m in challenge_titles):
                return
        except Exception:
            return  # can't check, proceed

# ─── Camofox Engine ────────────────────────────────────────────────────────

class CamofoxEngine:
    BASE = "http://localhost:9377"

    def __init__(self, fingerprint_mode="random", fingerprint_seed=None, timeout=None, verbose=False):
        self.fingerprint_mode = fingerprint_mode
        self.fingerprint_seed = fingerprint_seed
        self._timeout = timeout or ENGINE_TIMEOUTS.get("camofox", 30)
        self.verbose = verbose

    def _apply_fingerprint(self, tab_id, uid):
        if self.fingerprint_mode == "none":
            return None
        randomize = (self.fingerprint_mode != "consistent")
        seed = self.fingerprint_seed if self.fingerprint_mode == "consistent" else None
        fp = _pick_fingerprint(seed=seed, randomize=randomize)
        try:
            vp_body = json.dumps({"userId": uid, "width": fp["viewport_w"], "height": fp["viewport_h"]}).encode()
            vp_req = urllib.request.Request(f"{self.BASE}/tabs/{tab_id}/viewport", data=vp_body,
                                             headers={"Content-Type": "application/json"})
            urllib.request.urlopen(vp_req, timeout=10)
        except Exception:
            pass
        return fp

    def _get(self, path):
        with urllib.request.urlopen(f"{self.BASE}{path}", timeout=self._timeout) as r:
            return json.loads(r.read())

    def _post(self, path, body):
        data = json.dumps(body).encode()
        req = urllib.request.Request(f"{self.BASE}{path}", data=data,
                                     headers={"Content-Type": "application/json"})
        with urllib.request.urlopen(req, timeout=self._timeout) as r:
            return json.loads(r.read())

    def navigate(self, url, cookies_file=None, extra_cookies=None):
        try:
            parsed = urlparse(url)
            if not parsed.scheme or not parsed.hostname:
                return EngineError("INVALID_URL", f"Invalid URL: {url}", "camofox", recoverable=False)
        except Exception:
            return EngineError("INVALID_URL", f"Bad URL format: {url}", "camofox", recoverable=False)

        if not _ensure_camofox_running(verbose=self.verbose):
            return EngineError("ENGINE_DOWN", "Camofox server unreachable at localhost:9377", "camofox")

        if self.fingerprint_mode == "consistent" and self.fingerprint_seed:
            uid = f"sb2_{hashlib.sha256(self.fingerprint_seed.encode()).hexdigest()[:12]}"
        else:
            uid = f"sb2_{uuid.uuid4().hex[:8]}"

        try:
            tab = self._post("/tabs", {"userId": uid, "sessionKey": "stealth", "url": url})
            tab_id = tab["tabId"]

            fp_profile = self._apply_fingerprint(tab_id, uid)

            # Wait for Cloudflare/Turnstile challenges to resolve
            # (camofox is a real browser — JS challenges need 5-10s to auto-solve)
            _wait_for_challenge_resolve(self, tab_id, uid)

            # Get accessibility snapshot (for BLOCKED detection)
            snap = self._get(f"/tabs/{tab_id}/snapshot?userId={uid}")
            snap_text = snap.get("snapshot", "") or ""

            # Run JS content extractor
            try:
                eval_body = json.dumps({"userId": uid, "expression": JS_EXTRACTOR}).encode()
                eval_req = urllib.request.Request(f"{self.BASE}/tabs/{tab_id}/evaluate",
                                                   data=eval_body,
                                                   headers={"Content-Type": "application/json"})
                with urllib.request.urlopen(eval_req, timeout=15) as r:
                    raw = json.loads(r.read()).get("result", "{}")
                    extracted = json.loads(raw)
            except Exception:
                # Fallback: raw innerText
                extracted = {"title": "", "html": "", "url": url}
                try:
                    fb_body = json.dumps({"userId": uid, "expression": "document.title"}).encode()
                    fb_req = urllib.request.Request(f"{self.BASE}/tabs/{tab_id}/evaluate",
                                                     data=fb_body,
                                                     headers={"Content-Type": "application/json"})
                    with urllib.request.urlopen(fb_req, timeout=10) as r:
                        extracted["title"] = json.loads(r.read()).get("result", "")
                except Exception:
                    pass
                if not extracted["html"]:
                    extracted["html"] = f"<div>{snap_text}</div>"

            # Get all page links for AI agent crawl planning
            all_links = []
            try:
                links_data = self._get(f"/tabs/{tab_id}/links?userId={uid}&limit=200")
                raw_links = links_data.get("links", [])
                seen = set()
                for l in raw_links:
                    u = l.get("url", "")
                    # Dedupe and filter noise
                    if u and u not in seen and u.startswith("http"):
                        seen.add(u)
                        t = (l.get("text", "") or "").strip()[:120]
                        all_links.append({"t": t, "u": u})
            except Exception:
                pass

            # Close tab
            try:
                del_req = urllib.request.Request(f"{self.BASE}/tabs/{tab_id}?userId={uid}", method="DELETE")
                urllib.request.urlopen(del_req, timeout=5)
            except Exception:
                pass

            # Check for BLOCKED
            body_or_snapshot = (snap_text or extracted.get("html", ""))
            body_lower = body_or_snapshot.lower()
            for marker in BLOCKED_MARKERS:
                if marker in body_lower:
                    return EngineError("BLOCKED", "Anti-bot challenge detected (Cloudflare/DataDome/captcha)",
                                       "camofox", recoverable=True)

            # Convert to markdown
            page_url = tab.get("url", url) or url
            title = extracted.get("title", "")
            md = MarkdownConverter(base_url=page_url).convert(extracted.get("html", ""))

            return {
                "engine": "camofox",
                "url": page_url,
                "title": title,
                "markdown": md,
                "chars": len(md),
                "links_count": len(all_links),
                "links": all_links,
                "fallback_from": None,
                "fingerprint": fp_profile,
            }

        except urllib.error.HTTPError as e:
            return EngineError("ENGINE_DOWN", f"Camofox HTTP {e.code}", "camofox")
        except urllib.error.URLError as e:
            return EngineError("NETWORK", f"Camofox connection failed: {e.reason}", "camofox")
        except TimeoutError:
            return EngineError("TIMEOUT", "Camofox request timed out", "camofox")
        except Exception as e:
            return EngineError("ENGINE_DOWN", f"Camofox error: {e}", "camofox")

    def get_cookies(self, url):
        uid = f"sb2_{uuid.uuid4().hex[:8]}"
        tab = self._post("/tabs", {"userId": uid, "sessionKey": "stealth", "url": url})
        tab_id = tab["tabId"]
        time.sleep(5)
        try:
            cookie_body = json.dumps({"userId": uid, "expression": "document.cookie"}).encode()
            cookie_req = urllib.request.Request(f"{self.BASE}/tabs/{tab_id}/evaluate",
                                                 data=cookie_body,
                                                 headers={"Content-Type": "application/json"})
            with urllib.request.urlopen(cookie_req, timeout=10) as r:
                cookie_str = json.loads(r.read()).get("result", "")
        except Exception:
            cookie_str = ""
        cookies = {}
        for pair in cookie_str.split(";"):
            pair = pair.strip()
            if "=" in pair:
                k, _, v = pair.partition("=")
                cookies[k.strip()] = v.strip()
        try:
            del_req = urllib.request.Request(f"{self.BASE}/tabs/{tab_id}?userId={uid}", method="DELETE")
            urllib.request.urlopen(del_req, timeout=5)
        except Exception:
            pass
        return cookies

    def close(self):
        pass

# ─── Puppeteer Engine ──────────────────────────────────────────────────────

class PuppeteerEngine:
    SCRIPT = str(SCRIPTS / "extract-article.mjs")
    TIMEOUT = 45

    def __init__(self, verbose=False):
        self.verbose = verbose

    def navigate(self, url, cookies_file=None, extra_cookies=None):
        try:
            parsed = urlparse(url)
            if not parsed.scheme or not parsed.hostname:
                return EngineError("INVALID_URL", f"Invalid URL: {url}", "puppeteer", recoverable=False)
        except Exception:
            return EngineError("INVALID_URL", f"Bad URL format: {url}", "puppeteer", recoverable=False)

        cmd = ["node", self.SCRIPT, url, "--json-only"]
        try:
            result = subprocess.run(cmd, capture_output=True, text=True,
                                    timeout=self.TIMEOUT, cwd=str(HOME))
        except subprocess.TimeoutExpired:
            return EngineError("TIMEOUT", f"Puppeteer timeout after {self.TIMEOUT}s", "puppeteer")
        except Exception as e:
            return EngineError("ENGINE_DOWN", f"Puppeteer process error: {e}", "puppeteer")

        if result.stdout.strip():
            try:
                data = json.loads(result.stdout)
                # Build markdown from fulltext
                fulltext = data.get("fulltext", "")
                title = data.get("title", "")
                final_url = data.get("finalUrl", url)
                md = f"# {title}\n\n" if title else ""
                # Wrap fulltext in markdown (it's plain text from extract-article.mjs)
                md += fulltext
                link_count = len(re.findall(r'\[([^\]]*)\]\(([^)]*)\)', md))
                return {
                    "engine": "puppeteer",
                    "url": final_url,
                    "title": title,
                    "markdown": md,
                    "chars": len(md),
                    "links_count": link_count,
                    "fallback_from": None,
                    "doi": data.get("doi", ""),
                }
            except json.JSONDecodeError:
                pass

        if result.returncode != 0 or not result.stdout.strip():
            return EngineError("PARSE", f"Puppeteer exited {result.returncode}: {result.stderr.strip() or 'No output'}",
                               "puppeteer")
        return EngineError("PARSE", "Unexpected puppeteer output", "puppeteer")

    def close(self):
        pass

# ─── Nodriver Engine ───────────────────────────────────────────────────────

class NodriverEngine:
    CHROMIUM = str(HOME / ".cache/puppeteer/chrome/linux-148.0.7778.97/chrome-linux64/chrome")

    def __init__(self, verbose=False):
        self.display = os.environ.get("DISPLAY", ":99")
        if "DISPLAY" not in os.environ:
            os.environ["DISPLAY"] = self.display
        import nodriver
        self.nd = nodriver
        self.verbose = verbose

    async def _navigate(self, url, cookies_file=None, extra_cookies=None):
        nd = self.nd
        browser = await nd.start(headless=False, browser_executable_path=self.CHROMIUM,
                                 no_sandbox=True, browser_args=[])
        try:
            tab = await browser.get(url)
            await tab.sleep(3)

            host = urlparse(url).hostname
            domain = "." + ".".join(host.split(".")[-2:])
            has_cookies = False

            if cookies_file and Path(cookies_file).exists():
                cookies = json.loads(Path(cookies_file).read_text())
                for name, value in cookies.items():
                    try:
                        await tab.send(nd.cdp.network.set_cookie(
                            name=name, value=str(value), domain=domain, path="/",
                            secure=True, same_site="Lax"))
                        has_cookies = True
                    except Exception:
                        pass

            if extra_cookies:
                for name, value in extra_cookies.items():
                    try:
                        await tab.send(nd.cdp.network.set_cookie(
                            name=name, value=str(value), domain=domain, path="/",
                            secure=True, same_site="Lax"))
                        has_cookies = True
                    except Exception:
                        pass

            if has_cookies:
                tab = await browser.get(url)
                await tab.sleep(3)

            # Run JS extractor
            try:
                raw = await tab.evaluate(JS_EXTRACTOR)
                if hasattr(raw, '__class__') and raw.__class__.__name__ == 'ExceptionDetails':
                    extracted = {"title": "", "html": "", "url": url}
                else:
                    extracted = json.loads(str(raw)) if raw else {"title": "", "html": "", "url": url}
            except Exception:
                extracted = {"title": "", "html": "", "url": url}

            # Fallback: raw innerText
            if not extracted.get("html"):
                try:
                    raw = await tab.evaluate("document.body?.innerText || ''")
                    body = str(raw) if raw and not hasattr(raw, '__class__') else ""
                    extracted["html"] = f"<div>{body}</div>"
                except Exception:
                    extracted["html"] = ""

            try:
                raw = await tab.evaluate("document.title || ''")
                extracted["title"] = str(raw) if raw and not hasattr(raw, '__class__') else ""
            except Exception:
                pass

            try:
                raw = await tab.evaluate("location.href || ''")
                final_url = str(raw) if raw and not hasattr(raw, '__class__') else url
            except Exception:
                final_url = url

            # Convert to markdown
            title = extracted.get("title", "")
            md = MarkdownConverter(base_url=final_url).convert(extracted.get("html", ""))
            link_count = len(re.findall(r'\[([^\]]*)\]\(([^)]*)\)', md))

            return {
                "engine": "nodriver",
                "url": final_url,
                "title": title,
                "markdown": md,
                "chars": len(md),
                "links_count": link_count,
                "fallback_from": None,
            }
        finally:
            browser.stop()

    def navigate(self, url, cookies_file=None, extra_cookies=None):
        try:
            parsed = urlparse(url)
            if not parsed.scheme or not parsed.hostname:
                return EngineError("INVALID_URL", f"Invalid URL: {url}", "nodriver", recoverable=False)
        except Exception:
            return EngineError("INVALID_URL", f"Bad URL format: {url}", "nodriver", recoverable=False)

        try:
            # Nodriver prints cleanup messages to stdout — suppress them
            with redirect_stdout(None):
                result = asyncio.run(self._navigate(url, cookies_file, extra_cookies))
            body = result.get("markdown", "")
            body_lower = body.lower()
            for marker in BLOCKED_MARKERS:
                if marker in body_lower:
                    return EngineError("BLOCKED", "Anti-bot challenge detected", "nodriver")
            return result
        except asyncio.TimeoutError:
            return EngineError("TIMEOUT", "nodriver request timed out", "nodriver")
        except ConnectionRefusedError:
            return EngineError("NETWORK", "nodriver connection refused", "nodriver")
        except Exception as e:
            return EngineError("ENGINE_DOWN", f"nodriver error: {e}", "nodriver")

    def close(self):
        pass

# ─── Agent-Browser Engine ──────────────────────────────────────────────────

class AgentBrowserEngine:
    def __init__(self, verbose=False):
        self.verbose = verbose

    def navigate(self, url, cookies_file=None, extra_cookies=None):
        try:
            parsed = urlparse(url)
            if not parsed.scheme or not parsed.hostname:
                return EngineError("INVALID_URL", f"Invalid URL: {url}", "agent", recoverable=False)
        except Exception:
            return EngineError("INVALID_URL", f"Bad URL format: {url}", "agent", recoverable=False)

        try:
            result = subprocess.run(["agent-browser", "navigate", url, "--json"],
                                    capture_output=True, text=True, timeout=30)
        except subprocess.TimeoutExpired:
            return EngineError("TIMEOUT", "agent-browser timed out", "agent")
        except Exception as e:
            return EngineError("ENGINE_DOWN", f"agent-browser error: {e}", "agent")

        if result.returncode != 0:
            return EngineError("PARSE", result.stderr.strip() or "agent-browser non-zero exit", "agent")

        try:
            data = json.loads(result.stdout)
            text = data.get("text", "") or data.get("content", "")
            title = data.get("title", "")
            final_url = data.get("url", url)

            # Wrap as markdown (agent-browser returns plain text)
            md = text
            if title and not md.startswith(f"# {title}"):
                md = f"# {title}\n\n{text}"

            link_count = len(re.findall(r'\[([^\]]*)\]\(([^)]*)\)', md))
            return {
                "engine": "agent",
                "url": final_url,
                "title": title,
                "markdown": md,
                "chars": len(md),
                "links_count": link_count,
                "fallback_from": None,
            }
        except json.JSONDecodeError:
            return EngineError("PARSE", "agent-browser invalid JSON", "agent")

    def close(self):
        pass

# ─── DataDome Two-Phase Engine ─────────────────────────────────────────────

class DataDomeTwoPhaseEngine:
    _COOKIE_CANDIDATES = ["inst-elsevier.json", "elsevier.json", "sciencedirect.json"]

    def __init__(self, verbose=False):
        self.verbose = verbose

    @classmethod
    def _detect_cookies(cls):
        for name in cls._COOKIE_CANDIDATES:
            path = COOKIE_DIR / name
            if path.exists():
                return str(path)
        return str(COOKIE_DIR / "elsevier.json")

    def navigate(self, url, cookies_file=None, extra_cookies=None):
        try:
            parsed = urlparse(url)
            if not parsed.scheme or not parsed.hostname:
                return EngineError("INVALID_URL", f"Invalid URL: {url}", "datadome", recoverable=False)
        except Exception:
            return EngineError("INVALID_URL", f"Bad URL format: {url}", "datadome", recoverable=False)

        inst_cookies_file = cookies_file or self._detect_cookies()
        if not Path(inst_cookies_file).exists():
            if self.verbose:
                print(f"  [datadome: no institutional cookies at {inst_cookies_file}]", file=sys.stderr)

        # Phase 1: Camofox gets Cloudflare clearance
        try:
            camofox = CamofoxEngine(verbose=self.verbose)
            cf_result = camofox.navigate(url)
            if isinstance(cf_result, EngineError):
                cf_result.engine = "datadome"
                return cf_result
            cf_cookies = camofox.get_cookies(url)
        except Exception as e:
            return EngineError("ENGINE_DOWN", f"Camofox Phase 1 failed: {e}", "datadome")

        # Phase 2: nodriver with combined cookies
        try:
            nodriver = NodriverEngine(verbose=self.verbose)
            result = nodriver.navigate(url, cookies_file=inst_cookies_file, extra_cookies=cf_cookies)
            if isinstance(result, EngineError):
                return EngineError("ENGINE_DOWN", f"nodriver Phase 2 failed: {result.message}", "datadome")
            result["engine"] = "datadome"
            return result
        except Exception as e:
            # Fallback: return Phase 1 result
            cf_result["engine"] = "datadome"
            return cf_result

    def close(self):
        pass

# ─── Engine Factory ────────────────────────────────────────────────────────

def _run_engine(engine_name, url, cookies_file=None, fingerprint_mode="random",
                fingerprint_seed=None, verbose=False):
    try:
        _check_memory_guard(engine_name, verbose=verbose)
    except SystemExit:
        return EngineError("MEMORY_LOW", f"Not enough memory for {engine_name}", engine_name, recoverable=True)
    if engine_name == "camofox":
        eng = CamofoxEngine(fingerprint_mode=fingerprint_mode, fingerprint_seed=fingerprint_seed, verbose=verbose)
    elif engine_name == "puppeteer":
        eng = PuppeteerEngine(verbose=verbose)
    elif engine_name == "nodriver":
        eng = NodriverEngine(verbose=verbose)
    elif engine_name == "agent":
        eng = AgentBrowserEngine(verbose=verbose)
    elif engine_name == "datadome":
        eng = DataDomeTwoPhaseEngine(verbose=verbose)
    else:
        return EngineError("ENGINE_DOWN", f"Unknown engine: {engine_name}", engine_name, recoverable=False)
    try:
        return eng.navigate(url, cookies_file=cookies_file)
    finally:
        eng.close()

# ─── Engine Detection ──────────────────────────────────────────────────────

def _resolve_doi_url(url):
    """Resolve a DOI URL to its final destination. Returns original URL on failure."""
    if "doi.org/" not in url:
        return url
    try:
        from urllib.request import Request, urlopen
        req = Request(url, headers={"User-Agent": "curl/8.0"})
        resp = urlopen(req, timeout=10)
        final = resp.geturl()
        if final != url and final != "https://doi.org/":
            return final
    except Exception:
        pass
    return url

def detect_engine(url):
    host = urlparse(url).hostname or ""
    for domain, engine in SITE_ENGINE_MAP.items():
        if domain in host:
            return engine
    return "camofox"

def _is_datadome_site(url):
    host = urlparse(url).hostname or ""
    for d in ["sciencedirect.com", "elsevier.com", "clinicalkey.com"]:
        if d in host:
            return True
    return False

# ─── Main Orchestrator ─────────────────────────────────────────────────────

def fetch_page(url, engine="auto", cookies_file=None, fingerprint_mode="random",
               fingerprint_seed=None, no_fallback=False, verbose=False):
    """Fetch a URL through the stealth browser pipeline. Returns a dict with 'ok' key."""

    # Resolve DOI redirects before engine detection
    resolved_url = _resolve_doi_url(url) if engine == "auto" else url

    host = urlparse(resolved_url).hostname or "unknown"

    # Determine engine based on resolved URL
    preferred = detect_engine(resolved_url) if engine == "auto" else engine
    engines_to_try = [preferred]
    if not no_fallback and preferred != "datadome":
        engines_to_try += [e for e in FALLBACK_CHAIN if e != preferred]

    last_error = None
    engine_failures = {}
    engines_skipped = []

    for engine_name in engines_to_try:
        # Circuit breaker gate
        if not _CIRCUIT_BREAKER.allow(engine_name, verbose=verbose):
            if verbose:
                print(f"  [circuit: {engine_name} OPEN — skipping]", file=sys.stderr)
            engines_skipped.append(engine_name)
            engine_failures[engine_name] = "CIRCUIT_OPEN"
            continue

        # Run engine with retry
        result, did_retry = _retry_with_backoff(
            lambda eng=engine_name: _run_engine(eng, url, cookies_file=cookies_file,
                                                 fingerprint_mode=fingerprint_mode,
                                                 fingerprint_seed=fingerprint_seed,
                                                 verbose=verbose),
            engine_name, url, verbose=verbose,
        )

        if isinstance(result, EngineError):
            # BLOCKED → recoverable (try next engine)
            if result.code == "BLOCKED":
                result.recoverable = True

            _CIRCUIT_BREAKER.record_failure(engine_name, verbose=verbose)
            engine_failures[engine_name] = result.code

            if not result.recoverable:
                return _make_error_response(result.code, str(result.message),
                                            engine_failures, engines_skipped, url)

            last_error = result
            remaining = [e for e in engines_to_try[engines_to_try.index(engine_name)+1:]]
            if remaining and verbose:
                print(f"  [{engine_name} failed: {result.code} — trying next engine]", file=sys.stderr)
            continue

        # Validate content
        validation_error = _validate_content(result, verbose=verbose)
        if validation_error is not None:
            validation_error.recoverable = True
            _CIRCUIT_BREAKER.record_failure(engine_name, verbose=verbose)
            engine_failures[engine_name] = validation_error.code
            last_error = validation_error
            remaining = [e for e in engines_to_try[engines_to_try.index(engine_name)+1:]]
            if remaining and verbose:
                print(f"  [{engine_name} validation: {validation_error.code} — trying next]", file=sys.stderr)
            continue

        # Success
        _CIRCUIT_BREAKER.record_success(engine_name)
        if engine_name != preferred:
            result["fallback_from"] = preferred
            result["fallback_reason"] = last_error.code if last_error else "unavailable"

        return _make_success_response(result)

    # All engines failed
    err_code = last_error.code if last_error else "ALL_FAILED"
    err_msg = last_error.message if last_error else "All engines failed"
    return _make_error_response(err_code, err_msg, engine_failures, engines_skipped, url)

# ─── Response Builders ─────────────────────────────────────────────────────

def _make_success_response(data):
    r = {
        "ok": True,
        "url": data.get("url", ""),
        "title": data.get("title", ""),
        "markdown": data.get("markdown", ""),
        "chars": data.get("chars", 0),
        "links_count": data.get("links_count", 0),
        "engine": data.get("engine", "unknown"),
        "fallback_from": data.get("fallback_from"),
        "fallback_reason": data.get("fallback_reason"),
        "error": None,
        "engines_tried": None,
        "failures": None,
    }
    # Passthrough optional fields from engine results
    for k in ("links", "fingerprint", "doi"):
        if data.get(k) is not None:
            r[k] = data[k]
    return r

def _make_error_response(code, message, engine_failures, engines_skipped, url):
    engines_tried = [e for e in engine_failures if engine_failures[e] != "CIRCUIT_OPEN"] or list(engine_failures.keys())
    return {
        "ok": False,
        "url": url,
        "title": None,
        "markdown": None,
        "chars": 0,
        "links_count": 0,
        "links": None,
        "links_count": 0,
        "engine": None,
        "fallback_from": None,
        "fallback_reason": None,
        "error": {"code": code, "message": message},
        "engines_tried": engines_tried,
        "failures": engine_failures,
    }

# ─── CLI ───────────────────────────────────────────────────────────────────

def main():
    parser = argparse.ArgumentParser(description="Stealth Browser v2 — AI-Native Web Fetcher")
    parser.add_argument("action", choices=["navigate", "get"], help="Action (navigate/get are synonyms)")
    parser.add_argument("url", help="Target URL")
    parser.add_argument("--engine", choices=["camofox", "puppeteer", "nodriver", "agent", "datadome", "auto"],
                        default="auto", help="Browser engine (default: auto-detect)")
    parser.add_argument("--cookies", help="Path to cookies JSON file")
    parser.add_argument("--json", action="store_true", help="Output as JSON")
    parser.add_argument("--no-fallback", action="store_true", help="Disable engine fallback chain")
    parser.add_argument("--verbose", action="store_true", help="Enable diagnostic output on stderr")
    parser.add_argument("--fingerprint", choices=["random", "consistent", "none"],
                        default="random", help="Fingerprint rotation mode (default: random)")
    parser.add_argument("--fingerprint-seed", help="Seed for consistent fingerprint mode")
    parser.add_argument("--timeout", type=int, default=None, help="Override default timeout (seconds)")
    args = parser.parse_args()

    # Validate cookies
    cookies_file = None
    if args.cookies:
        cookies_file = _validate_cookies(args.cookies, verbose=args.verbose)

    result = fetch_page(
        url=args.url,
        engine=args.engine,
        cookies_file=cookies_file,
        fingerprint_mode=args.fingerprint,
        fingerprint_seed=args.fingerprint_seed,
        no_fallback=args.no_fallback,
        verbose=args.verbose,
    )

    if args.json:
        print(json.dumps(result, ensure_ascii=False))
    else:
        if result["ok"]:
            print(result["markdown"])
        else:
            print(f"Error [{result['error']['code']}]: {result['error']['message']}", file=sys.stderr)
            sys.exit(1)


if __name__ == "__main__":
    main()
