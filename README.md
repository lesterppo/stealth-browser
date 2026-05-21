# Stealth Browser

Multi-engine anti-bot browser launcher returning AI-optimized clean markdown. Bypasses Cloudflare, DataDome, and Turnstile protection for programmatic access to protected web content.

## Quick start

```bash
python3 stealth-browser.py navigate <URL> --json
```

## Engines

| Engine | Bypasses |
|--------|----------|
| camofox | Cloudflare, Google (Firefox-based) |
| puppeteer | Cloudflare Tier-3 |
| nodriver | Turnstile Managed (non-headless Chrome) |
| datadome | Cloudflare + DataDome (two-phase, needs cookies) |
| agent | Basic sites (fast, no anti-bot) |

## Requirements

- Python 3.10+, `bs4` (BeautifulSoup), `nodriver`
- camofox browser server for camofox engine
- Chromium for puppeteer engine
- Chrome + Xvfb for nodriver/datadome engines

## License

MIT
