"""
Clari Copilot Call Downloader
------------------------------
A simple web app to export call transcripts from Clari Copilot.

TO DEPLOY FOR A SPECIFIC CUSTOMER:
    1. Fill in CUSTOMER_API_KEY and CUSTOMER_API_PASSWORD below
    2. The customer will see fields pre-filled — they just click Run
    3. Leave both blank to let the customer enter their own credentials

TO RUN LOCALLY:
    pip install streamlit requests
    streamlit run app.py

TO DEPLOY FREE (Streamlit Community Cloud):
    1. Push this file to a GitHub repo
    2. Go to share.streamlit.io → Connect repo → Deploy
    Done. Share the URL with your customer.
"""

import streamlit as st
import requests
import json
import time
from datetime import datetime, timedelta, timezone
from io import StringIO

# ============================================================
# CUSTOMER CONFIG — fill in to pre-load credentials
# ============================================================
CUSTOMER_API_KEY      = ""   # e.g. "find this in Copilot Studio → Workspace Settings → Integrations → Copilot API scroll to the bottom"
CUSTOMER_API_PASSWORD = ""   # e.g. "find this in Copilot Studio → Workspace Settings → Integrations → Copilot API scroll to the bottom"
CUSTOMER_NAME         = ""   # e.g. "Acme Corp" — shown in the page title
# ============================================================

BASE_URL = "https://rest-api.copilot.clari.com"


# --- Helpers ---

def get_headers(api_key, api_password):
    return {"X-Api-Key": api_key, "X-Api-Password": api_password}


def derive_duration(detail):
    """3-tier duration fallback — same logic across all scripts."""
    transcript = detail.get("transcript") or []
    duration_sec = 0
    if transcript:
        try:
            duration_sec = int(transcript[-1].get("end", 0) or 0)
        except Exception:
            pass
    if duration_sec == 0:
        duration_sec = detail.get("duration", 0) or 0
    if duration_sec == 0:
        metrics = detail.get("metrics") or {}
        if isinstance(metrics, dict):
            duration_sec = metrics.get("duration", 0) or 0
    return duration_sec


def format_transcript_to_text(calls, header_title, date_label):
    """Convert a list of call dicts into the clean .txt format."""
    lines = []
    lines.append("=" * 60)
    lines.append(header_title)
    lines.append(f"{date_label}  |  Total calls: {len(calls)}")
    lines.append("=" * 60 + "\n")

    for i, call in enumerate(calls):
        lines.append("=" * 60)
        lines.append(f"CALL {i+1}: {call['title']}")
        lines.append(f"Date:     {call['date'][:10] if call['date'] else 'Unknown'}")
        lines.append(f"Type:     {call['type']}")
        lines.append(f"Duration: {call['duration_min']} min")
        lines.append(f"Account:  {call['account']}")
        lines.append(f"Deal:     {call['deal_name']}  |  Stage: {call['deal_stage']}")
        if call.get("matched_topics"):
            lines.append(f"Topics:   {', '.join(call['matched_topics'])}")
        lines.append("")

        summary = call.get("summary", {})
        if summary.get("full_summary"):
            lines.append(f"SUMMARY:\n{summary['full_summary']}\n")
        if summary.get("key_takeaways"):
            lines.append("KEY TAKEAWAYS:")
            takeaways = summary["key_takeaways"]
            for t in (takeaways if isinstance(takeaways, list) else [takeaways]):
                lines.append(f"  - {t}")
            lines.append("")
        if summary.get("key_action_items"):
            lines.append("ACTION ITEMS:")
            items = summary["key_action_items"]
            for a in (items if isinstance(items, list) else [items]):
                if isinstance(a, dict):
                    text = a.get("action_item", "").strip()
                    owner = a.get("owner_name", "").strip()
                    timeline = a.get("timeline", "").strip()
                    suffix = f" [{owner} — {timeline}]" if owner or timeline else ""
                    lines.append(f"  - {text}{suffix}")
                else:
                    lines.append(f"  - {a}")
            lines.append("")

        transcript = call.get("transcript", [])
        if transcript:
            speaker_ids = []
            for turn in transcript:
                pid = turn.get("personId")
                if pid not in speaker_ids:
                    speaker_ids.append(pid)
            speaker_labels = {pid: f"Speaker {chr(65+idx)}" for idx, pid in enumerate(speaker_ids)}
            lines.append("TRANSCRIPT:")
            for turn in transcript:
                text = turn.get("text", "").strip()
                if text:
                    speaker = speaker_labels.get(turn.get("personId"), "Unknown")
                    lines.append(f"{speaker}: {text}")
            lines.append("")

    return "\n".join(lines)


def fetch_call_detail(call_id, headers, log_fn):
    """Fetch /call-details with retry on 502."""
    for attempt in range(2):
        r = requests.get(f"{BASE_URL}/call-details", headers=headers, params={"id": call_id})
        if r.status_code == 200:
            return r.json().get("call", {})
        if r.status_code == 502 and attempt == 0:
            log_fn(f"  ⚠️ 502 on call {call_id} — retrying in 1s...")
            time.sleep(1.0)
            continue
        log_fn(f"  ❌ Skipped call {call_id} (status {r.status_code})")
        return None
    return None


# --- Export functions ---

def export_recent_calls(headers, max_calls, since, until, min_minutes, page_size, log_fn):
    min_sec = min_minutes * 60
    now = until

    log_fn(f"📡 Fetching calls from {since[:10]} to {until[:10]}...")
    candidate_calls = []

    for call_type in ["ZOOM", "MS_TEAMS", "GOOGLE_MEET"]:
        skip = 0
        type_count = 0
        log_fn(f"  Searching {call_type}...")

        while type_count < max_calls:
            r = requests.get(f"{BASE_URL}/calls", headers=headers, params={
                "filterTimeGt": since, "filterTimeLt": until,
                "filterStatus": "POST_PROCESSING_DONE",
                "filterType": call_type,
                "sortTime": "desc",
                "limit": page_size, "skip": skip,
                "includePagination": "false"
            })
            if r.status_code != 200:
                if r.status_code == 502:
                    log_fn(f"  ⚠️ 502 on {call_type} at skip={skip} — moving on")
                break
            calls = r.json().get("calls", [])
            if not calls:
                break
            candidate_calls.extend(calls)
            type_count += len(calls)
            skip += page_size
            time.sleep(0.2)

        log_fn(f"  → {type_count} {call_type} calls found")

    log_fn(f"\n✅ {len(candidate_calls)} total candidate calls. Fetching details...")

    results = []
    for i, call in enumerate(candidate_calls):
        if len(results) >= max_calls:
            break
        detail = fetch_call_detail(call["id"], headers, log_fn)
        if not detail:
            continue
        duration_sec = derive_duration(detail)
        duration_min = round(duration_sec / 60, 1)
        if duration_sec < min_sec:
            continue
        log_fn(f"  [{i+1}/{len(candidate_calls)}] ✓ {call.get('title','?')[:50]} ({duration_min} min)")
        results.append({
            "call_id": call["id"],
            "title": call.get("title", "Untitled"),
            "type": call.get("type", "?"),
            "date": call.get("time", ""),
            "duration_min": duration_min,
            "account": detail.get("account_name", "Unknown"),
            "deal_name": detail.get("deal_name", ""),
            "deal_stage": detail.get("deal_stage_live", ""),
            "matched_topics": [],
            "summary": detail.get("summary", {}),
            "transcript": detail.get("transcript") or [],
        })
        time.sleep(0.2)

    return results


def export_by_rep(headers, rep_email, max_calls, since, until, min_minutes, page_size, log_fn):
    min_sec = min_minutes * 60

    log_fn(f"📡 Fetching calls for rep: {rep_email} ({since[:10]} to {until[:10]})")
    candidate_calls = []
    skip = 0

    while len(candidate_calls) < max_calls * 2:
        r = requests.get(f"{BASE_URL}/calls", headers=headers, params={
            "filterTimeGt": since, "filterTimeLt": until,
            "filterStatus": "POST_PROCESSING_DONE",
            "filterUser": rep_email,
            "sortTime": "desc",
            "limit": page_size, "skip": skip,
            "includePagination": "false"
        })
        if r.status_code != 200:
            if r.status_code == 502:
                log_fn(f"  ⚠️ 502 at skip={skip} — stopping fetch")
            break
        calls = r.json().get("calls", [])
        if not calls:
            break
        candidate_calls.extend(calls)
        skip += page_size
        log_fn(f"  {len(candidate_calls)} candidate calls found...")
        time.sleep(0.2)

    log_fn(f"\n✅ {len(candidate_calls)} candidates. Fetching details...")
    results = []

    for i, call in enumerate(candidate_calls):
        if len(results) >= max_calls:
            break
        detail = fetch_call_detail(call["id"], headers, log_fn)
        if not detail:
            continue
        duration_sec = derive_duration(detail)
        duration_min = round(duration_sec / 60, 1)
        if duration_sec < min_sec:
            continue
        log_fn(f"  [{i+1}/{len(candidate_calls)}] ✓ {call.get('title','?')[:50]} ({duration_min} min)")
        results.append({
            "call_id": call["id"],
            "title": call.get("title", "Untitled"),
            "type": call.get("type", "?"),
            "date": call.get("time", ""),
            "duration_min": duration_min,
            "account": detail.get("account_name", "Unknown"),
            "deal_name": detail.get("deal_name", ""),
            "deal_stage": detail.get("deal_stage_live", ""),
            "matched_topics": [],
            "summary": detail.get("summary", {}),
            "transcript": detail.get("transcript") or [],
        })
        time.sleep(0.2)

    return results


def export_by_topic(headers, topics, max_per_topic, since, until, page_size, log_fn):
    log_fn(f"📡 Fetching calls for topics: {topics} ({since[:10]} to {until[:10]})")
    all_candidate_calls = []

    for topic in topics:
        log_fn(f"\n  Topic: '{topic}'")
        skip = 0
        topic_count = 0

        while topic_count < max_per_topic:
            r = requests.get(f"{BASE_URL}/calls", headers=headers, params={
                "filterTimeGt": since, "filterTimeLt": until,
                "filterStatus": "POST_PROCESSING_DONE",
                "filterTopics": topic,
                "sortTime": "desc",
                "limit": page_size, "skip": skip,
                "includePagination": "false"
            })
            if r.status_code == 502:
                log_fn(f"    ⚠️ 502 at skip={skip} — stopping this topic")
                break
            if r.status_code != 200:
                log_fn(f"    ❌ Error {r.status_code}")
                break
            calls = r.json().get("calls", [])
            if not calls:
                break
            all_candidate_calls.extend(calls)
            topic_count += len(calls)
            skip += page_size
            log_fn(f"    {topic_count} '{topic}' calls so far...")
            time.sleep(0.2)

        log_fn(f"  → {topic_count} '{topic}' calls collected")

    # Dedup
    seen = set()
    candidate_calls = []
    for call in all_candidate_calls:
        if call["id"] not in seen:
            seen.add(call["id"])
            candidate_calls.append(call)

    log_fn(f"\n✅ {len(candidate_calls)} unique calls after dedup. Fetching details...")
    results = []

    for i, call in enumerate(candidate_calls):
        detail = fetch_call_detail(call["id"], headers, log_fn)
        if not detail:
            continue
        duration_sec = derive_duration(detail)
        duration_min = round(duration_sec / 60, 1)
        call_topics    = detail.get("topics", []) or []
        matched_topics = [t for t in topics if t in call_topics] or topics
        log_fn(f"  [{i+1}/{len(candidate_calls)}] ✓ {call.get('title','?')[:50]} ({duration_min} min)")
        results.append({
            "call_id": call["id"],
            "title": call.get("title", "Untitled"),
            "type": call.get("type", "?"),
            "date": call.get("time", ""),
            "duration_min": duration_min,
            "account": detail.get("account_name", "Unknown"),
            "deal_name": detail.get("deal_name", ""),
            "deal_stage": detail.get("deal_stage_live", ""),
            "matched_topics": matched_topics,
            "summary": detail.get("summary", {}),
            "transcript": detail.get("transcript") or [],
        })
        time.sleep(0.2)

    return results


def export_by_account(headers, account_name, rep_email, max_candidates, since, until, page_size, log_fn):
    log_fn(f"📡 Searching for calls from account: '{account_name}'")
    if rep_email:
        log_fn(f"   Narrowing pool by rep: {rep_email}")
    else:
        log_fn(f"   ⚠️ No rep email set — searching all reps (slower)")

    # Step 1: Fetch candidate calls (filtered by rep if provided)
    candidate_calls = []
    skip = 0

    while len(candidate_calls) < max_candidates:
        params = {
            "filterTimeGt": since, "filterTimeLt": until,
            "filterStatus": "POST_PROCESSING_DONE",
            "sortTime": "desc",
            "limit": page_size, "skip": skip,
            "includePagination": "false"
        }
        if rep_email:
            params["filterUser"] = rep_email

        r = requests.get(f"{BASE_URL}/calls", headers=headers, params=params)

        if r.status_code == 502:
            log_fn(f"  ⚠️ 502 at skip={skip} — stopping candidate fetch")
            break
        if r.status_code != 200:
            log_fn(f"  ❌ Error {r.status_code}")
            break

        calls = r.json().get("calls", [])
        if not calls:
            break

        candidate_calls.extend(calls)
        skip += page_size
        log_fn(f"  {len(candidate_calls)} candidate calls fetched...")
        time.sleep(0.2)

    log_fn(f"\n✅ {len(candidate_calls)} candidates. Now checking each for account match...")
    log_fn(f"   This may take a while — checking one call at a time.\n")

    # Step 2: Fetch details and match on account_name
    results = []
    checked = 0
    skipped_account = 0

    for call in candidate_calls:
        checked += 1
        detail = fetch_call_detail(call["id"], headers, log_fn)
        if not detail:
            continue

        call_account = detail.get("account_name", "") or ""
        if account_name.lower() not in call_account.lower():
            skipped_account += 1
            time.sleep(0.1)
            continue

        duration_sec = derive_duration(detail)
        duration_min = round(duration_sec / 60, 1)

        log_fn(f"  ✓ [{checked}/{len(candidate_calls)}] {call.get('title','?')[:45]} | {call_account} | {duration_min} min")

        results.append({
            "call_id": call["id"],
            "title": call.get("title", "Untitled"),
            "type": call.get("type", "?"),
            "date": call.get("time", ""),
            "duration_min": duration_min,
            "account": call_account,
            "deal_name": detail.get("deal_name", ""),
            "deal_stage": detail.get("deal_stage_live", ""),
            "matched_topics": detail.get("topics", []),
            "summary": detail.get("summary", {}),
            "transcript": detail.get("transcript") or [],
        })
        time.sleep(0.2)

    log_fn(f"\n  Checked: {checked} | Matched: {len(results)} | Skipped (wrong account): {skipped_account}")
    return results


def fetch_users(headers):
    """Fetch all users from the workspace. Returns list of user dicts."""
    try:
        r = requests.get(f"{BASE_URL}/users", headers=headers, timeout=10)
        if r.status_code == 200:
            return r.json().get("users", [])
    except Exception:
        pass
    return []


def export_by_team(headers, manager_id, manager_name, max_calls_per_rep, since, until, page_size, log_fn):
    """Fetch calls for all reps reporting to a given manager."""

    # Step 1: Get all users and find reps under this manager
    all_users = fetch_users(headers)
    team_reps = [u for u in all_users if u.get("manager_id") == manager_id and u.get("role") == "REP"]

    if not team_reps:
        log_fn(f"⚠️ No reps found reporting to this manager. They may only have sub-managers.")
        # Fallback: include anyone with this manager_id regardless of role
        team_reps = [u for u in all_users if u.get("manager_id") == manager_id]

    log_fn(f"📡 Found {len(team_reps)} reps on {manager_name}'s team:")
    for rep in team_reps:
        log_fn(f"   - {rep.get('name', rep.get('email', '?'))}")
    log_fn("")

    # Step 2: Pull calls for each rep and combine
    all_results = []
    seen_ids = set()

    for rep in team_reps:
        rep_email = rep.get("email", "")
        rep_name  = rep.get("name", rep_email)
        if not rep_email:
            continue

        log_fn(f"\n  Fetching calls for {rep_name}...")
        candidate_calls = []
        skip = 0

        while len(candidate_calls) < max_calls_per_rep:
            r = requests.get(f"{BASE_URL}/calls", headers=headers, params={
                "filterTimeGt": since, "filterTimeLt": until,
                "filterStatus": "POST_PROCESSING_DONE",
                "filterUser": rep_email,
                "sortTime": "desc",
                "limit": page_size, "skip": skip,
                "includePagination": "false"
            })
            if r.status_code != 200:
                if r.status_code == 502:
                    log_fn(f"    ⚠️ 502 — stopping for this rep")
                break
            calls = r.json().get("calls", [])
            if not calls:
                break
            candidate_calls.extend(calls)
            skip += page_size
            time.sleep(0.2)

        log_fn(f"  → {len(candidate_calls)} candidate calls for {rep_name}")

        for call in candidate_calls:
            if len(all_results) >= max_calls_per_rep * len(team_reps):
                break
            if call["id"] in seen_ids:
                continue
            seen_ids.add(call["id"])

            detail = fetch_call_detail(call["id"], headers, log_fn)
            if not detail:
                continue

            duration_sec = derive_duration(detail)
            duration_min = round(duration_sec / 60, 1)

            log_fn(f"    ✓ {call.get('title','?')[:45]} ({duration_min} min)")

            all_results.append({
                "call_id": call["id"],
                "title": call.get("title", "Untitled"),
                "type": call.get("type", "?"),
                "date": call.get("time", ""),
                "duration_min": duration_min,
                "account": detail.get("account_name", "Unknown"),
                "deal_name": detail.get("deal_name", ""),
                "deal_stage": detail.get("deal_stage_live", ""),
                "rep": rep_name,
                "matched_topics": detail.get("topics", []),
                "summary": detail.get("summary", {}),
                "transcript": detail.get("transcript") or [],
            })
            time.sleep(0.2)

    log_fn(f"\n✅ Total calls across team: {len(all_results)}")
    return all_results


# ============================================================
# UI
# ============================================================

st.set_page_config(
    page_title=f"{'Copilot' if not CUSTOMER_NAME else CUSTOMER_NAME} Call Downloader",
    page_icon="📞",
    layout="centered"
)

title = f"📞 {CUSTOMER_NAME + ' — ' if CUSTOMER_NAME else ''}Copilot Call Downloader"
st.title(title)
st.caption("Export your call transcripts for analysis. Pick an export type, enter your settings, and hit Run.")

# --- Credentials ---
st.subheader("1. API Credentials")
col1, col2 = st.columns(2)
with col1:
    api_key = st.text_input("API Key", value=CUSTOMER_API_KEY, type="password", placeholder="Your Copilot API key")
with col2:
    api_password = st.text_input("API Password", value=CUSTOMER_API_PASSWORD, type="password", placeholder="Your Copilot API password")

if not CUSTOMER_API_KEY:
    st.caption("📍 Find these in Copilot → Workspace Settings → Integrations → Copilot API")

st.divider()

# --- Export type ---
st.subheader("2. What do you want to download?")

export_type = st.radio(
    "Export type",
    options=["Recent Calls", "Calls by Rep", "Calls by Topic", "Calls by Account", "Calls by Team"],
    horizontal=True
)

st.divider()

# --- Date range (applies to all export types) ---
st.subheader("3. Date Range")
col1, col2 = st.columns(2)
with col1:
    date_start = st.date_input(
        "From",
        value=datetime.now(timezone.utc).date() - timedelta(days=30),
        max_value=datetime.now(timezone.utc).date()
    )
with col2:
    date_end = st.date_input(
        "To",
        value=datetime.now(timezone.utc).date(),
        max_value=datetime.now(timezone.utc).date()
    )

since = datetime(date_start.year, date_start.month, date_start.day, tzinfo=timezone.utc).strftime("%Y-%m-%dT00:00:00Z")
until = datetime(date_end.year, date_end.month, date_end.day, 23, 59, 59, tzinfo=timezone.utc).strftime("%Y-%m-%dT23:59:59Z")
date_label = f"{date_start.strftime('%b %d, %Y')} → {date_end.strftime('%b %d, %Y')}"

st.divider()

# --- Settings per export type ---
st.subheader("4. Settings")

if export_type == "Recent Calls":
    col1, col2 = st.columns(2)
    with col1:
        max_calls = st.number_input("Max calls", min_value=10, max_value=500, value=100, step=10)
    with col2:
        min_minutes = st.number_input("Min duration (min)", min_value=0, max_value=60, value=15, step=5)
    output_filename = "recent_calls.txt"
    header_title    = f"RECENT CALLS — {date_label}"

elif export_type == "Calls by Rep":
    rep_email = st.text_input("Rep email address", placeholder="rep@yourcompany.com")
    col1, col2 = st.columns(2)
    with col1:
        max_calls = st.number_input("Max calls", min_value=10, max_value=500, value=50, step=10)
    with col2:
        min_minutes = st.number_input("Min duration (min)", min_value=0, max_value=60, value=0, step=5)
    output_filename = f"calls_{rep_email.split('@')[0] if rep_email else 'rep'}.txt"
    header_title    = f"CALLS FOR REP: {rep_email if 'rep_email' in dir() else ''} — {date_label}"

elif export_type == "Calls by Topic":
    # Fetch topics dynamically if credentials are present
    topic_options = []
    if api_key and api_password:
        try:
            r = requests.get(f"{BASE_URL}/topics", headers=get_headers(api_key, api_password), timeout=5)
            if r.status_code == 200:
                topic_options = r.json().get("topics", [])
        except Exception:
            pass

    if topic_options:
        selected_topics = st.multiselect(
            "Select topics (from your Copilot workspace)",
            options=topic_options,
            help="Topics are pulled live from your workspace"
        )
    else:
        topics_raw = st.text_input(
            "Topics (comma-separated)",
            placeholder="Pricing, Competition, Renewal",
            help="Must match topic names exactly as shown in Copilot"
        )
        selected_topics = [t.strip() for t in topics_raw.split(",") if t.strip()]

    max_per_topic = st.number_input("Max calls per topic", min_value=10, max_value=200, value=50, step=10)
    output_filename = "calls_by_topic.txt"
    header_title    = f"CALLS MENTIONING: {', '.join(selected_topics) if 'selected_topics' in dir() and selected_topics else '[topics]'} — {date_label}"

elif export_type == "Calls by Account":
    account_name = st.text_input(
        "Account name",
        placeholder="Acme Corp",
        help="Partial match — 'Acme' will match 'Acme Corp' and 'Acme Inc'"
    )
    rep_email_acct = st.text_input(
        "Rep email (strongly recommended)",
        placeholder="rep@yourcompany.com",
        help="Strongly recommended — narrows the search pool and runs much faster. Leave blank to search all reps."
    )
    if not rep_email_acct:
        st.warning("⚠️ Without a rep email this will check every call in the date range one by one — it will be slow on large workspaces.")

    max_candidates = st.number_input(
        "Max candidates to check",
        min_value=25, max_value=500, value=200, step=25,
        help="The app checks this many calls looking for your account. Raise it if you're not finding enough matches."
    )
    output_filename = f"calls_{account_name.replace(' ', '_') if account_name else 'account'}.txt"
    header_title    = f"CALLS FOR ACCOUNT: {account_name.upper() if account_name else ''} — {date_label}"

elif export_type == "Calls by Team":
    # Fetch users live if credentials are present
    manager_options = {}  # display name → user dict
    if api_key and api_password:
        try:
            all_users = fetch_users(get_headers(api_key, api_password))
            managers  = [u for u in all_users if u.get("role") == "MANAGER"]
            for m in sorted(managers, key=lambda u: u.get("name", u.get("email", ""))):
                label = m.get("name") or m.get("email", "Unknown")
                manager_options[label] = m
        except Exception:
            pass

    if manager_options:
        selected_manager_name = st.selectbox(
            "Select a manager",
            options=list(manager_options.keys()),
            help="Shows all managers in your Copilot workspace"
        )
        selected_manager = manager_options[selected_manager_name]
        st.caption(f"📧 {selected_manager.get('email', '')}  |  ID: {selected_manager.get('id', '')[:8]}...")
    else:
        st.warning("Enter your API credentials above to load the manager list.")
        selected_manager_name = None
        selected_manager      = None

    max_calls_per_rep = st.number_input(
        "Max calls per rep",
        min_value=10, max_value=200, value=25, step=10,
        help="The app pulls this many calls per rep on the team, then combines them."
    )
    output_filename = f"calls_team_{selected_manager_name.replace(' ', '_') if selected_manager_name else 'team'}.txt"
    header_title    = f"TEAM CALLS — {selected_manager_name or 'Team'} — {date_label}"

# --- Advanced settings ---
with st.expander("⚙️ Advanced settings (large workspaces)"):
    page_size = st.slider(
        "Page size per API request",
        min_value=10, max_value=100, value=25, step=5,
        help="Use 25 for large workspaces (100k+ calls). Only raise if your workspace is small."
    )
    st.caption("If you're getting timeout errors, try reducing page size to 10–25.")

st.divider()

# --- Run ---
st.subheader("5. Run")

if st.button("▶️ Run Export", type="primary", use_container_width=True):
    # Validate
    if not api_key or not api_password:
        st.error("Please enter your API key and password above.")
        st.stop()

    if export_type == "Calls by Rep" and not rep_email:
        st.error("Please enter a rep email address.")
        st.stop()

    if export_type == "Calls by Topic" and (not selected_topics):
        st.error("Please select or enter at least one topic.")
        st.stop()

    if export_type == "Calls by Account" and not account_name:
        st.error("Please enter an account name.")
        st.stop()

    if export_type == "Calls by Team" and not selected_manager:
        st.error("Please select a manager.")
        st.stop()

    headers = get_headers(api_key, api_password)

    # Progress log
    log_container = st.empty()
    log_lines = []

    def log(msg):
        log_lines.append(msg)
        log_container.code("\n".join(log_lines[-40:]))  # show last 40 lines

    log("Starting export...\n")

    try:
        with st.spinner("Fetching calls from Copilot API..."):
            if export_type == "Recent Calls":
                results = export_recent_calls(headers, max_calls, since, until, min_minutes, page_size, log)
            elif export_type == "Calls by Rep":
                results = export_by_rep(headers, rep_email, max_calls, since, until, min_minutes, page_size, log)
            elif export_type == "Calls by Topic":
                results = export_by_topic(headers, selected_topics, max_per_topic, since, until, page_size, log)
            elif export_type == "Calls by Account":
                results = export_by_account(headers, account_name, rep_email_acct, max_candidates, since, until, page_size, log)
            elif export_type == "Calls by Team":
                results = export_by_team(headers, selected_manager["id"], selected_manager_name, max_calls_per_rep, since, until, page_size, log)

        if not results:
            st.warning("No calls found matching your criteria. Try expanding the date range or adjusting filters.")
            st.stop()

        log(f"\n✅ Done — {len(results)} calls exported.")

        # Format output
        text_output = format_transcript_to_text(results, header_title, date_label)

        st.success(f"✅ **{len(results)} calls exported** — ready to download.")

        st.download_button(
            label="⬇️ Download .txt file",
            data=text_output,
            file_name=output_filename,
            mime="text/plain",
            use_container_width=True
        )

        # Also offer JSON
        json_output = json.dumps(results, indent=2)
        st.download_button(
            label="⬇️ Download .json file (raw data)",
            data=json_output,
            file_name=output_filename.replace(".txt", ".json"),
            mime="application/json",
            use_container_width=True
        )

        st.caption("💡 Drop the .txt file into Claude to analyze themes, coaching opportunities, or account context.")

    except Exception as e:
        st.error(f"Something went wrong: {e}")
        log(f"\n❌ Error: {e}")
