# Clari Copilot Call Downloader

A lightweight web app that lets you (or your customers) export call transcripts
from Clari Copilot with no technical knowledge required.

---

## What it does

| Export | Description |
|--------|-------------|
| **Recent Calls** | Last N calls, filtered by duration |
| **Calls by Rep** | All calls for a specific rep email |
| **Calls by Topic** | All calls where selected topics appeared |

Outputs: `.txt` (ready for Claude/ChatGPT analysis) + `.json` (raw data)

---

## Running locally (for testing)

```bash
pip install streamlit requests
streamlit run app.py
```

---

## Deploying for a customer (free, 5 minutes)

### Option A: Pre-load their credentials (non-technical customers)
1. Open `app.py` and fill in the top section:
```python
CUSTOMER_API_KEY      = "their-api-key"
CUSTOMER_API_PASSWORD = "their-api-password"
CUSTOMER_NAME         = "Acme Corp"
```
2. Push to GitHub and deploy via Streamlit Community Cloud (below)
3. Customer gets a URL — they just click Run and Download

### Option B: Self-service (customer enters their own key)
1. Leave the config values blank
2. Deploy as-is — customer enters credentials on first use

---

## Deploying to Streamlit Community Cloud (free)

1. Push this folder to a GitHub repo (public or private)
2. Go to [share.streamlit.io](https://share.streamlit.io)
3. Connect your GitHub account
4. Select repo → branch → `app.py` → Deploy
5. App is live at `https://yourapp.streamlit.app`

For customer-specific versions: create a branch per customer (e.g. `customer/franklin-covey`),
fill in their credentials, deploy that branch. Each gets their own URL.

---

## Large workspace notes (100k+ calls)

- Set **page size to 25** in Advanced Settings (or lower the default in app.py)
- Keep **Days Back ≤ 30** for topic/recent exports
- If 502 errors appear, run during off-peak hours

---

## Where customers find their API credentials

**Copilot Web App → Workspace Settings → Integrations → Copilot API**
