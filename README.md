# WhatsApp Chat-to-Invoice

Built by [VisionQuantech](https://visionquantech.com) — AI agents, apps & tools for small businesses.

**B2B tool:** WhatsApp orders → auto-generated invoices → pushed to QuickBooks/Xero.

## What it does

1. Receives WhatsApp Business API webhook messages (customer order chats)
2. AI-parses chat text into line items (items, quantities, prices, customer name) via Groq free tier (regex fallback when no key)
3. Creates a professional PDF invoice + stores customer in auto-built CRM
4. Owner approves (dashboard or WhatsApp) → invoice PDF sent back to customer via WhatsApp
5. Pushes the invoice to **QuickBooks Online** and/or **Xero** via their official APIs
6. Dashboard: invoices, statuses, revenue, customers

## $0 stack

- Backend: FastAPI (this repo; deploy to Render free tier / Cloudflare Workers via adapter)
- DB: SQLite locally, Supabase Postgres in production (`DATABASE_URL`)
- AI parsing: Groq free tier (`GROQ_API_KEY`)
- Messaging: WhatsApp Cloud API free tier (`WHATSAPP_TOKEN`, `WHATSAPP_PHONE_NUMBER_ID`)
- PDF: reportlab (pure Python)

## Quick start (local)

```bash
cd ~/workspace/whatsapp-invoice
pip install -r requirements.txt
cp .env.example .env   # fill in keys
cd backend && python3 -m uvicorn app:app --port 8742
```

Open http://localhost:8742 — dashboard is served from `/`.

## WhatsApp webhook setup (Meta)

1. Create a Meta app → add WhatsApp product.
2. Callback URL: `https://<your-domain>/webhook`
3. Verify token: the value of `WHATSAPP_VERIFY_TOKEN` in `.env`.
4. Subscribe to `messages` field.

## API keys needed for full operation

| Key | Where | Used for |
|---|---|---|
| `GROQ_API_KEY` | groq.com | AI order parsing |
| `WHATSAPP_TOKEN` | Meta developers | Sending invoices back |
| `WHATSAPP_PHONE_NUMBER_ID` | Meta developers | Sender identity |
| `WHATSAPP_VERIFY_TOKEN` | You choose | Webhook verification |
| `QB_CLIENT_ID` / `QB_CLIENT_SECRET` | developer.intuit.com | QuickBooks push |
| `XERO_CLIENT_ID` / `XERO_CLIENT_SECRET` | developer.xero.com | Xero push |

Without keys, everything still runs: parsing falls back to the regex engine,
invoice PDFs generate locally, and accounting pushes are queued as
`pending_credentials` until credentials are configured.

## Endpoints

- `GET /webhook` — Meta verification handshake
- `POST /webhook` — incoming WhatsApp messages
- `POST /api/parse` — parse raw chat text into line items (testing)
- `GET /api/invoices` / `POST /api/invoices` / `GET /api/invoices/{id}`
- `GET /api/invoices/{id}/pdf` — download invoice PDF
- `POST /api/invoices/{id}/approve` — approve → WhatsApp send + QB/Xero push.
  Returns honest per-channel status: `sent` only when the PDF actually reached
  the customer on WhatsApp, otherwise `approved`; unconfigured channels report
  `pending_credentials` (never simulated).
- `GET /api/customers`, `GET /api/dashboard/stats`
- `GET /api/settings` — credential status (never echoes secrets)

## Tests

```bash
cd ~/workspace/whatsapp-invoice && python3 -m pytest tests/ -q
```

## Deploying the backend (Render / Railway)

The Python backend (`backend/`) is a standard FastAPI app — no build step, pure pip install.

**Render (free tier):**
1. Push this folder to a GitHub repo (private is fine).
2. Render → New → Web Service → select the repo.
3. Build command: `pip install -r requirements.txt` · Start command: `cd backend && uvicorn app:app --host 0.0.0.0 --port $PORT`
4. Add environment variables from `.env.example` (`GROQ_API_KEY`, `WHATSAPP_TOKEN`, `WHATSAPP_PHONE_NUMBER_ID`, `WHATSAPP_VERIFY_TOKEN`, `QB_CLIENT_ID`/`QB_CLIENT_SECRET`, `XERO_CLIENT_ID`/`XERO_CLIENT_SECRET`). All are optional — the app runs with graceful fallbacks without them.
5. For Postgres instead of SQLite, set `DATABASE_URL` to a free Supabase/Neon connection string.
6. Point your Meta WhatsApp webhook callback at `https://<your-render-url>/webhook`.

**Railway:** same flow — New Project → Deploy from repo, set the same start command and env vars. Railway provides the public URL automatically.

## Static frontend (`frontend/`)

`frontend/` is a **zero-build static site** (`index.html` + `styles.css` + `app.js`). It works fully offline:

- Invoices, customers, QuickBooks/Xero key fields and revenue stats are stored in the browser via **localStorage** — nothing is a mock; every button works.
- The WhatsApp chat parser runs 100% client-side (regex + lightweight NLP rules).
- Printable invoices use `window.print()` with a print-optimized invoice layout.

**Pointing the frontend at the deployed backend:** open **Settings → Backend URL**, paste your Render/Railway URL (e.g. `https://wa-invoice.onrender.com`), save, then **Check backend** to verify reachability. The dashboard uses this URL for live AI parsing and accounting-sync status; leave it empty for pure standalone mode.

Host the frontend anywhere static files are served: Cloudflare Pages, Netlify, GitHub Pages, or `python3 -m http.server` in `frontend/` for local use. (Open `index.html` directly also works, but some browsers restrict `localStorage` on `file://` — a local server is recommended.)