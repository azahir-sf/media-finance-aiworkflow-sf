"""
ATB Builder
Reads OU-level Total PR figures from the Paid Media 5-qtr PR sheet (PR View tab)
and fills the cost table (rows 17-26) of a Salesforce ATB Template Google Sheet
for the chosen Field region. Posts a summary to Slack.

Test mode = preview only (posts what would be written, sheet is NOT changed).
Live mode = writes to the ATB sheet, then posts a confirmation.
"""

import os
import re
import json
from datetime import date
from google.oauth2 import service_account
from googleapiclient.discovery import build
from slack_sdk import WebClient
from slack_sdk.errors import SlackApiError

# ── Config ────────────────────────────────────────────────────────────────────

SLACK_TOKEN   = os.environ["SLACK_BOT_TOKEN"]
GOOGLE_CREDS  = os.environ["GOOGLE_CREDENTIALS"]
WORKFLOW_MODE = os.environ.get("WORKFLOW_MODE", "test").strip().lower()

REGION      = os.environ.get("REGION", "EMEA Field").strip()
ATB_SHEET   = os.environ.get("ATB_SHEET", "").strip()
PR_SHEET    = os.environ.get("PR_SHEET", "").strip() or "18DR8BzTQn-FTPnkpaljVLcYs8pk0j-6lN2xUz8YxLqk"
FISCAL_YEAR = os.environ.get("FISCAL_YEAR", "FY28").strip().upper()

SEND_TO = os.environ.get("SEND_TO", "U07628FGAN9").strip()
if SEND_TO == "CHANNEL":
    SLACK_CHANNEL = os.environ.get("SLACK_CHANNEL_ID", "U07628FGAN9")
else:
    SLACK_CHANNEL = SEND_TO or "U07628FGAN9"

# ── Channel allowlist — fails closed ─────────────────────────────────────────
APPROVED_CHANNELS = {
    "C0721HF08ES",  # #media-finance-team-channel (internal)
    "C0BPQEHNGUV",  # #mf-testing-ai-workflow
    "C0BUK5NBC11",  # sandbox channel (testing only)
    "D0BPD5H8N8H",  # Asin Zahir DM — Heroku external bot
    "U07628FGAN9",  # Asin Zahir — GitHub Actions internal bot
    "U06D4UX21U7",  # Rachel La
    "U072E5U4P6V",  # Asher Oosterbaan
    "U074S9XEE6L",  # Arslan Farooq
    "D075ZC50RP1",  # Andrea Li DM
}
if SLACK_CHANNEL not in APPROVED_CHANNELS:
    raise SystemExit(f"Destination {SLACK_CHANNEL} is not on the approved list. Aborting.")

# ── Region → OU rows (as named in PR View column C) + Business Owner ─────────

REGIONS = {
    "AMER Field": [
        ("AMER REG",           "Kait Callahan"),
        ("AMER TMT",           "Victoria Mioduszewski"),
        ("AMER CBS",           "Victoria Mioduszewski"),
        ("AMER PACE & AFD360", "Zee Khetani"),
    ],
    "EMEA Field": [
        ("UKI",          "Veronica Gota"),
        ("France",       "Alida Dubner"),
        ("EMEA Central", "Luke Holland"),
        ("EMEA South",   "Giulia Duminuco"),
        ("EMEA North",   "Mary Cole"),
    ],
    "APAC Field": [
        ("ANZ",        "Scarlett Shing"),
        ("South Asia", "Ayush Chaddha"),
    ],
    "LATAM Field": [
        ("LATAM", "Henrique Sá"),
    ],
    "Global OU Field": [
        ("Global SMB",      "Justin Myong"),
        ("Data Foundation", ""),
        ("GPS/.Org",        "Vikram Kakaria"),
    ],
}

# FY28 Media Finance owner per region (FY27 ownership lives in the other workflows, unchanged)
MF_OWNER_FY28 = {
    "AMER Field":      ("Rachel La",     "U06D4UX21U7"),
    "EMEA Field":      ("Asin Zahir",    "U07628FGAN9"),
    "APAC Field":      ("Rachel La",     "U06D4UX21U7"),
    "LATAM Field":     ("Arslan Farooq", "U074S9XEE6L"),
    "Global OU Field": ("Rachel La",     "U06D4UX21U7"),
}

DELIVERABLES ="Paid Media; Content Syndication, Paid Social, Display, TPE"
FEE_TYPE     = "Media + Tech"
RESTRICTED   = "N/A"

ATB_TAB       = "Salesforce ATB Template"
FIRST_ROW     = 17
LAST_ROW      = 26
PR_TAB        = "PR View"
PR_RANGE      = "A12:K60"   # OU Detail section
COL_BUCKET    = 1           # B
COL_OU        = 2           # C
COL_TOTAL_PR  = 10          # K — Total PR (5 quarters)

# ── Helpers ───────────────────────────────────────────────────────────────────

def sheet_id_from(value):
    m = re.search(r"/d/([a-zA-Z0-9_-]+)", value)
    return m.group(1) if m else value

def flight_dates(fy):
    """5-quarter PR: FYxx Q1-Q4 + next FY Q1. FY28 → 2/1/2027 to 4/30/2028."""
    n = int(fy.replace("FY", ""))
    start_year = 2000 + n - 1
    return f"2/1/{start_year}", f"4/30/{start_year + 1}"

def to_float(raw):
    try: return float(str(raw).replace("$", "").replace(",", "").strip())
    except ValueError: return 0.0

def safe(row, idx):
    try: return str(row[idx]).strip()
    except IndexError: return ""

def get_sheets_service():
    creds = service_account.Credentials.from_service_account_info(
        json.loads(GOOGLE_CREDS),
        scopes=["https://www.googleapis.com/auth/spreadsheets"],
    )
    return build("sheets", "v4", credentials=creds)

def section(text):
    return {"type": "section", "text": {"type": "mrkdwn", "text": text}}

def divider():
    return {"type": "divider"}

# ── Build rows ────────────────────────────────────────────────────────────────

def build_rows(service):
    if REGION not in REGIONS:
        raise SystemExit(f"Unknown region '{REGION}'. Choose one of: {', '.join(REGIONS)}")
    ous = REGIONS[REGION]
    if len(ous) > LAST_ROW - FIRST_ROW + 1:
        raise SystemExit("Too many OUs for rows 17-26.")

    pr = service.spreadsheets().values().get(
        spreadsheetId=PR_SHEET, range=f"'{PR_TAB}'!{PR_RANGE}"
    ).execute().get("values", [])

    totals = {}
    for row in pr:
        if safe(row, COL_BUCKET) == "Field Priorities" and safe(row, COL_OU):
            totals[safe(row, COL_OU)] = to_float(safe(row, COL_TOTAL_PR))

    missing = [ou for ou, _ in ous if ou not in totals]
    if missing:
        raise SystemExit(f"OUs not found in PR View: {', '.join(missing)}")

    start, end = flight_dates(FISCAL_YEAR)
    rows = []
    for ou, owner in ous:
        rows.append({"ou": ou, "owner": owner, "start": start, "end": end, "cost": totals[ou]})
    return rows

def write_rows(service, sheet_id, rows):
    # A-D, F, J, K for rows 17-26; unused rows are cleared
    blank_rows = (LAST_ROW - FIRST_ROW + 1) - len(rows)
    a_to_f = [[r["start"], r["end"], r["owner"], RESTRICTED, r["ou"], DELIVERABLES] for r in rows]
    a_to_f += [[""] * 6] * blank_rows
    j_to_k = [[FEE_TYPE, r["cost"]] for r in rows] + [["", ""]] * blank_rows

    service.spreadsheets().values().batchUpdate(
        spreadsheetId=sheet_id,
        body={
            "valueInputOption": "USER_ENTERED",
            "data": [
                {"range": f"'{ATB_TAB}'!A{FIRST_ROW}:F{LAST_ROW}", "values": a_to_f},
                {"range": f"'{ATB_TAB}'!J{FIRST_ROW}:K{LAST_ROW}", "values": j_to_k},
            ],
        },
    ).execute()

# ── Slack message ─────────────────────────────────────────────────────────────

def build_blocks(rows, sheet_id, written):
    today = date.today().strftime("%A, %d %B %Y")
    header = f":page_facing_up: *ATB Builder | {REGION} {FISCAL_YEAR} | {today}*"
    if WORKFLOW_MODE == "test":
        header += "\n🧪 _TEST RUN: preview only, the ATB sheet has NOT been changed_"
    blocks = [section(header)]
    owner = MF_OWNER_FY28.get(REGION) if FISCAL_YEAR == "FY28" else None
    if owner:
        blocks.append(section(f"MF Owner: <@{owner[1]}>"))

    start, end = rows[0]["start"], rows[0]["end"]
    col_ou = max(max(len(r["ou"]) for r in rows), len("OU"))
    col_ow = max(max(len(r["owner"] or "-") for r in rows), len("Business Owner"))
    lines = [f"{'OU':<{col_ou}}  {'Business Owner':<{col_ow}}  Total Cost (USD)",
             "-" * (col_ou + col_ow + 20)]
    for r in rows:
        lines.append(f"{r['ou']:<{col_ou}}  {(r['owner'] or '-'):<{col_ow}}  ${r['cost']:,.0f}")
    total = sum(r["cost"] for r in rows)
    lines.append("-" * (col_ou + col_ow + 20))
    lines.append(f"{'TOTAL':<{col_ou}}  {'':<{col_ow}}  ${total:,.0f}")

    status = ":white_check_mark: Rows 17-26 written to the ATB." if written else ":eyes: This is what will be written to rows 17-26."
    blocks.append(section(status))
    blocks.append(section(f"Flight dates: *{start} to {end}* | Fee Type: *{FEE_TYPE}*"))
    blocks.append(section("```" + "\n".join(lines) + "```"))
    blank_owners = [r["ou"] for r in rows if not r["owner"]]
    if blank_owners:
        blocks.append(section(f":warning: No Business Owner on file for: {', '.join(blank_owners)}. Please fill in manually."))
    blocks.append(divider())
    blocks.append(section(f":spreadsheet: *<https://docs.google.com/spreadsheets/d/{sheet_id}|Open ATB>*"))
    return blocks

# ── Main ──────────────────────────────────────────────────────────────────────

def main():
    if not ATB_SHEET:
        raise SystemExit("No ATB sheet link provided.")
    sheet_id = sheet_id_from(ATB_SHEET)
    print(f"ATB Builder: {REGION} {FISCAL_YEAR} → {sheet_id} ({WORKFLOW_MODE})")

    service = get_sheets_service()
    rows = build_rows(service)

    written = False
    if WORKFLOW_MODE == "live":
        write_rows(service, sheet_id, rows)
        written = True
        print("Rows written.")

    client = WebClient(token=SLACK_TOKEN)
    try:
        client.chat_postMessage(
            channel=SLACK_CHANNEL,
            text=f"ATB Builder: {REGION} {FISCAL_YEAR}",
            blocks=build_blocks(rows, sheet_id, written),
        )
        print(f"Summary sent to {SLACK_CHANNEL}.")
    except SlackApiError as e:
        print(f"Slack error: {e.response['error']}")
        raise SystemExit(1)

if __name__ == "__main__":
    main()
