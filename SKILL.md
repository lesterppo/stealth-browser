---
name: stealth-browser
description: Use when Claude Code needs to fetch web pages protected by Cloudflare, DataDome, or other anti-bot systems. Returns clean markdown optimized for AI consumption. Routes through the multi-engine stealth browser launcher shared with Hermes Agent.
---

# Stealth Browser v2 (Shared with Hermes Agent)

## Quick Reference

```bash
# Primary usage (AI agents — silent, JSON with ok discriminator)
python3 ~/.hermes/scripts/stealth-browser.py navigate <URL> --json

# With fingerprint rotation (batch fetches)
python3 ~/.hermes/scripts/stealth-browser.py navigate <URL> --json --fingerprint random

# Verbose diagnostics on stderr
python3 ~/.hermes/scripts/stealth-browser.py navigate <URL> --json --verbose

# Force specific engine (rarely needed; auto-detection handles this)
python3 ~/.hermes/scripts/stealth-browser.py --engine puppeteer navigate <URL> --json

# DataDome sites (ScienceDirect, Elsevier — needs cookies)
python3 ~/.hermes/scripts/stealth-browser.py navigate <DOI_URL> --json \
    --cookies ~/.hermes/cookies/elsevier.json

# Disable fallback (use only auto-detected engine)
python3 ~/.hermes/scripts/stealth-browser.py navigate <URL> --json --no-fallback
```

## When to Use

Use this launcher instead of Claude Code's built-in `web_fetch`/`web_search` when:
- The site has Cloudflare protection (returns 403, "Just a moment...", or cf-challenge)
- The site has DataDome protection (ScienceDirect, Elsevier)
- You need to bypass Google's bot detection
- The site requires JavaScript rendering
- The site returns empty or truncated content with standard fetch

## Engine Selection

The launcher auto-detects the best engine based on the site:

| Site Pattern | Auto Engine | Bypasses |
|-------------|-------------|----------|
| `sciencedirect.com` | datadome | Cloudflare + DataDome (two-phase, needs cookies) |
| `elsevier.com`, `linkinghub.elsevier.com` | datadome | Cloudflare + DataDome (two-phase, needs cookies) |
| `clinicalkey.com` | nodriver | Cloudflare + DataDome (needs cookies) |
| `journals.lww.com`, `nejm.org`, `thelancet.com`, `bmj.com`, `jamanetwork.com`, etc. | puppeteer | Cloudflare Tier-3 |
| `gastrojournal.org`, `mayoclinicproceedings.org`, `nature.com` | camofox | Cloudflare, Google |
| Everything else | camofox | General anti-detection |

**Fallback chain:** datadome → camofox → puppeteer → nodriver → agent

DOIs (`doi.org/...`) are auto-resolved to their final destination before engine detection.

## Output Format (v2)

**Success:**
```json
{
  "ok": true,
  "url": "https://example.com/page",
  "title": "Page Title",
  "markdown": "# Heading\n\nParagraph with [link](https://...)...",
  "chars": 2847,
  "links_count": 165,
  "links": [
    {"t": "World", "u": "https://www.reuters.com/world/"},
    {"t": "Business", "u": "https://www.reuters.com/business/"}
  ],
  "engine": "camofox",
  "fallback_from": null,
  "fallback_reason": null,
  "error": null,
  "engines_tried": null,
  "failures": null
}
```

**Error:**
```json
{
  "ok": false,
  "url": "https://example.com",
  "title": null,
  "markdown": null,
  "chars": 0,
  "links_count": 0,
  "links": null,
  "engine": null,
  "fallback_from": null,
  "fallback_reason": null,
  "error": {"code": "BLOCKED", "message": "Anti-bot challenge detected"},
  "engines_tried": ["camofox", "puppeteer"],
  "failures": {"camofox": "BLOCKED", "puppeteer": "TIMEOUT"}
}
```

`links` is an array of `{"t": text, "u": url}` — all navigable links on the page (up to 200,
deduplicated, http-only). AI agents use this to choose the next URL to fetch without re-parsing
the markdown.

All keys always present. Use `ok` as the discriminator — never check for the absence of keys.

## Key v2 Improvements

- **Clean markdown output** — headings, lists, links, tables preserved
- **Noise removal** — nav, footer, sidebar, ads, cookie banners stripped via JS extraction
- **Structured link list** — `links` array with all page URLs for AI crawl planning
- **Token-efficient links** — short keys (`t`, `u`), deduplicated, http-only, max 200
- **Silent by default** — no stderr output unless `--verbose`
- **Compact errors** — one-line error codes, full diagnostics only on failure
- **Predictable schema** — all keys always present, `ok: true/false` discriminator

## DataDome / ScienceDirect

**IMPORTANT: Automated login triggers an IP ban.** Cookies must be extracted from a real browser.

### Cookie Extraction (one-time, cookies last 8-12 hours)

1. Open **Windows Chrome** (not WSL, not automated) → `https://www.sciencedirect.com`
2. **Sign in** → Access through your institution → complete SSO
3. Verify the institution badge appears in the header
4. Press **F12** → **Console**, paste and run:
   ```js
   copy(JSON.stringify(Object.fromEntries(document.cookie.split('; ').map(s => s.split('=').map(decodeURIComponent)))))
   ```
5. In WSL terminal:
   ```bash
   cat > ~/.hermes/cookies/elsevier.json
   # Paste (Ctrl+Shift+V), Enter, Ctrl+D
   cp ~/.hermes/cookies/elsevier.json ~/.hermes/cookies/inst-elsevier.json
   ```

### Test
```bash
python3 ~/.hermes/scripts/stealth-browser.py navigate <DOI_URL> --json --cookies ~/.hermes/cookies/elsevier.json
```

### Why automated extraction fails
- Cloudflare Turnstile takes 2-5 minutes to resolve even with non-headless Chromium
- Cloudflare re-challenges idle browser sessions (no mouse movement = re-block)
- DataDome detects headless Chrome at JS execution/WebGL/font level
- `nodriver` CDP `network.get_cookies()` hangs due to bug in `Cookie.from_json()` (missing `sameParty` field) — use `document.cookie` via JS instead
- Xvfb must have proper resolution (1920x1080, not 1x1) for Turnstile bypass

## Camofox Server

The Camofox server (Firefox C++ anti-detection) must be running:
- Check: `curl -s http://localhost:9377/health`
- Start: `cd ~/camofox-browser && node server.js &`
- v2 auto-restarts camofox if down (watchdog)

## Memory Guard

Protects against WSL OOM crashes. Checks `/proc/meminfo` before launching heavy engines:

| Engine | RAM Required |
|--------|-------------|
| nodriver | 800MB |
| puppeteer | 600MB |
| datadome | 800MB |
| camofox | 100MB |
| agent | 100MB |

If memory is low, kills camofox first (~300-400MB freed). If still insufficient, returns `MEMORY_LOW` error and falls back to a lighter engine.

## v2 Confirmed Working (May 2026)

| Site | Engine | Status |
|------|--------|--------|
| reuters.com | camofox | ✅ |
| journals.lww.com | camofox (fallback from puppeteer) | ✅ |
| doi.org (resolves to final URL) | auto-detect | ✅ |
| sciencedirect.com (no cookies) | all engines | ❌ BLOCKED |
| sciencedirect.com (with cookies) | datadome | ⏳ needs valid cookies |

## Legacy Script

For advanced features (daemon mode, proxy support, browser pool, metrics, memory guard), use the archived legacy script:

```bash
python3 ~/.hermes/scripts/stealth-browser-legacy.py navigate <URL> --json
```
