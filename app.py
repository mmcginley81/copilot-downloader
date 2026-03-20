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
CUSTOMER_API_KEY      = ""   # e.g. "To find this go to Copilot → Workspace Settings → Integrations → Copilot API (near the bottom) Copy that wholes string and paste it here"
CUSTOMER_API_PASSWORD = ""   # e.g. "This is just below the API key in the same place"
CUSTOMER_NAME         = ""   # e.g. "Customer Name" — shown in the page title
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


def format_transcript_to_text(calls, header_title, days_back):
    """Convert a list of call dicts into the clean .txt format."""
    lines = []
    lines.append("=" * 60)
    lines.append(header_title)
    lines.append(f"Last {days_back} days  |  Total calls: {len(calls)}")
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

def export_recent_calls(headers, max_calls, days_back, min_minutes, page_size, log_fn):
    since = (datetime.now(timezone.utc) - timedelta(days=days_back)).strftime("%Y-%m-%dT00:00:00Z")
    now   = datetime.now(timezone.utc).strftime("%Y-%m-%dT00:00:00Z")
    min_sec = min_minutes * 60

    log_fn(f"📡 Fetching calls from the last {days_back} days...")
    candidate_calls = []

    for call_type in ["ZOOM", "MS_TEAMS", "GOOGLE_MEET"]:
        skip = 0
        type_count = 0
        log_fn(f"  Searching {call_type}...")

        while type_count < max_calls:
            r = requests.get(f"{BASE_URL}/calls", headers=headers, params={
                "filterTimeGt": since, "filterTimeLt": now,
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


def export_by_rep(headers, rep_email, max_calls, days_back, min_minutes, page_size, log_fn):
    since = (datetime.now(timezone.utc) - timedelta(days=days_back)).strftime("%Y-%m-%dT00:00:00Z")
    now   = datetime.now(timezone.utc).strftime("%Y-%m-%dT00:00:00Z")
    min_sec = min_minutes * 60

    log_fn(f"📡 Fetching calls for rep: {rep_email}")
    candidate_calls = []
    skip = 0

    while len(candidate_calls) < max_calls * 2:
        r = requests.get(f"{BASE_URL}/calls", headers=headers, params={
            "filterTimeGt": since, "filterTimeLt": now,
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


def export_by_topic(headers, topics, max_per_topic, days_back, page_size, log_fn):
    since = (datetime.now(timezone.utc) - timedelta(days=days_back)).strftime("%Y-%m-%dT00:00:00Z")
    now   = datetime.now(timezone.utc).strftime("%Y-%m-%dT00:00:00Z")

    log_fn(f"📡 Fetching calls for topics: {topics}")
    all_candidate_calls = []

    for topic in topics:
        log_fn(f"\n  Topic: '{topic}'")
        skip = 0
        topic_count = 0

        while topic_count < max_per_topic:
            r = requests.get(f"{BASE_URL}/calls", headers=headers, params={
                "filterTimeGt": since, "filterTimeLt": now,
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
    options=["Recent Calls", "Calls by Rep", "Calls by Topic"],
    horizontal=True
)

st.divider()

# --- Settings per export type ---
st.subheader("3. Settings")

if export_type == "Recent Calls":
    col1, col2, col3 = st.columns(3)
    with col1:
        max_calls = st.number_input("Max calls", min_value=10, max_value=500, value=100, step=10)
    with col2:
        days_back = st.number_input("Days back", min_value=1, max_value=90, value=30, step=1)
    with col3:
        min_minutes = st.number_input("Min duration (min)", min_value=0, max_value=60, value=15, step=5)
    output_filename = "recent_calls.txt"
    header_title    = f"RECENT CALLS — Last {days_back} days"

elif export_type == "Calls by Rep":
    rep_email = st.text_input("Rep email address", placeholder="rep@yourcompany.com")
    col1, col2, col3 = st.columns(3)
    with col1:
        max_calls = st.number_input("Max calls", min_value=10, max_value=500, value=50, step=10)
    with col2:
        days_back = st.number_input("Days back", min_value=1, max_value=90, value=30, step=1)
    with col3:
        min_minutes = st.number_input("Min duration (min)", min_value=0, max_value=60, value=0, step=5)
    output_filename = f"calls_{rep_email.split('@')[0] if rep_email else 'rep'}.txt"
    header_title    = f"CALLS FOR REP: {rep_email if 'rep_email' in dir() else ''}"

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

    col1, col2 = st.columns(2)
    with col1:
        max_per_topic = st.number_input("Max calls per topic", min_value=10, max_value=200, value=50, step=10)
    with col2:
        days_back = st.number_input("Days back", min_value=1, max_value=90, value=30, step=1)
    output_filename = "calls_by_topic.txt"
    header_title    = f"CALLS MENTIONING: {', '.join(selected_topics) if 'selected_topics' in dir() and selected_topics else '[topics]'}"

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
st.subheader("4. Run")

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
                results = export_recent_calls(headers, max_calls, days_back, min_minutes, page_size, log)
            elif export_type == "Calls by Rep":
                results = export_by_rep(headers, rep_email, max_calls, days_back, min_minutes, page_size, log)
            elif export_type == "Calls by Topic":
                results = export_by_topic(headers, selected_topics, max_per_topic, days_back, page_size, log)

        if not results:
            st.warning("No calls found matching your criteria. Try expanding the date range or adjusting filters.")
            st.stop()

        log(f"\n✅ Done — {len(results)} calls exported.")

        # Format output
        text_output = format_transcript_to_text(results, header_title, days_back)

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
