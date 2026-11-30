"""
ATB Builder
Reads figures from the Paid Media 5-qtr PR sheet (PR View tab) and fills the
cost table of a Salesforce ATB Template Google Sheet: one line per OU per quarter,
grouped by quarter (same layout as the iProspect Change Order ATBs).

Test mode = preview only (posts what would be written, sheet is NOT changed).
Live mode = writes to the ATB sheet (adds rows above SUM if needed), then posts a confirmation.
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
QUARTER     = os.environ.get("QUARTER", "ALL").strip().upper() or "ALL"   # ALL, Q1-Q4, Q5 (= next FY Q1)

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

# ── Region → lines (name as in PR View) + Salesforce Business Owner ──────────
# Field regions read the "OU Detail" section (col B = Field Priorities, col C = OU).
# Cloud Priorities / Core Cloud Search read the bucket total line (col B = bucket name).

FIELD_REGIONS = {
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
BUCKET_REGIONS = {
    "Cloud Priorities":  [("Cloud Priorities",  "")],
    "Core Cloud Search": [("Core Cloud Search", "")],
}
ALL_REGIONS = {**FIELD_REGIONS, **BUCKET_REGIONS}

# FY28 Media Finance owner per region (FY27 ownership lives in the other workflows, unchanged)
MF_OWNER_FY28 = {
    "Core Cloud Search": ("Asher Oosterbaan", "U072E5U4P6V"),
    "Cloud Priorities":  ("Asher Oosterbaan", "U072E5U4P6V"),
    "AMER Field":        ("Rachel La",        "U06D4UX21U7"),
    "EMEA Field":        ("Asin Zahir",       "U07628FGAN9"),
    "APAC Field":        ("Rachel La",        "U06D4UX21U7"),
    "LATAM Field":       ("Arslan Farooq",    "U074S9XEE6L"),
    "Global OU Field":   ("Rachel La",        "U06D4UX21U7"),
}

DELIVERABLES = "Paid Media; Content Syndication, Paid Social, Display, TPE"
FEE_TYPE     = "Media + Tech"
RESTRICTED   = "N/A"

ATB_TAB      = "Salesforce ATB Template"
FIRST_ROW    = 17          # first cost-table row
PR_TAB       = "PR View"
PR_RANGE     = "A1:K60"
COL_BUCKET   = 1           # B
COL_OU       = 2           # C
QUARTER_COLS = {"Q1": 3, "Q2": 4, "Q3": 5, "Q4": 6, "Q5": 8}   # D, E, F, G, I
QUARTER_ORDER = ["Q1", "Q2", "Q3", "Q4", "Q5"]

# ── Helpers ───────────────────────────────────────────────────────────────────

def sheet_id_from(value):
    m = re.search(r"/d/([a-zA-Z0-9_-]+)", value)
    return m.group(1) if m else value

def flight_dates(fy, quarter):
    """Salesforce FY starts 1 Feb. FY28 Q1 = 2/1/2027-4/30/2027 ... Q5 (FY29 Q1) = 2/1/2028-4/30/2028."""
    y = 2000 + int(fy.replace("FY", "")) - 1
    return {
        "Q1": (f"2/1/{y}",      f"4/30/{y}"),
        "Q2": (f"5/1/{y}",      f"7/31/{y}"),
        "Q3": (f"8/1/{y}",      f"10/31/{y}"),
        "Q4": (f"11/1/{y}",     f"1/31/{y + 1}"),
        "Q5": (f"2/1/{y + 1}",  f"4/30/{y + 1}"),
    }[quarter]

def quarter_name(q):
    return f"FY{int(FISCAL_YEAR[2:]) + 1} Q1" if q == "Q5" else f"{FISCAL_YEAR} {q}"

def quarter_label():
    return "All 5 quarters" if QUARTER == "ALL" else quarter_name(QUARTER)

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

# ── Build lines ───────────────────────────────────────────────────────────────

def build_lines(service):
    if REGION not in ALL_REGIONS:
        raise SystemExit(f"Unknown region '{REGION}'. Choose one of: {', '.join(ALL_REGIONS)}")
    if QUARTER != "ALL" and QUARTER not in QUARTER_COLS:
        raise SystemExit(f"Unknown quarter '{QUARTER}'. Choose ALL, Q1, Q2, Q3, Q4 or Q5.")

    pr = service.spreadsheets().values().get(
        spreadsheetId=PR_SHEET, range=f"'{PR_TAB}'!{PR_RANGE}"
    ).execute().get("values", [])

    # name → PR row
    source = {}
    for row in pr:
        if REGION in FIELD_REGIONS:
            if safe(row, COL_BUCKET) == "Field Priorities" and safe(row, COL_OU):
                source[safe(row, COL_OU)] = row
        elif safe(row, COL_BUCKET) and safe(row, COL_BUCKET) not in source:
            source[safe(row, COL_BUCKET)] = row

    names = ALL_REGIONS[REGION]
    missing = [n for n, _ in names if n not in source]
    if missing:
        raise SystemExit(f"Not found in PR View: {', '.join(missing)}")

    quarters = QUARTER_ORDER if QUARTER == "ALL" else [QUARTER]
    lines = []
    for q in quarters:                       # grouped by quarter, like the Change Order ATBs
        start, end = flight_dates(FISCAL_YEAR, q)
        for name, owner in names:
            lines.append({
                "quarter": q, "name": name, "owner": owner, "start": start, "end": end,
                "cost": to_float(safe(source[name], QUARTER_COLS[q])),
            })
    return lines

# ── Write to ATB ──────────────────────────────────────────────────────────────

def find_sum_row(service, sheet_id):
    col_a = service.spreadsheets().values().get(
        spreadsheetId=sheet_id, range=f"'{ATB_TAB}'!A1:A300"
    ).execute().get("values", [])
    for i, row in enumerate(col_a, start=1):
        if i > FIRST_ROW and row and str(row[0]).strip().upper() == "SUM":
            return i
    raise SystemExit("Could not find the SUM row in the ATB cost table.")

def tab_gid(service, sheet_id):
    meta = service.spreadsheets().get(spreadsheetId=sheet_id, fields="sheets.properties").execute()
    for s in meta["sheets"]:
        if s["properties"]["title"] == ATB_TAB:
            return s["properties"]["sheetId"]
    raise SystemExit(f"Tab '{ATB_TAB}' not found in the ATB sheet.")

def write_lines(service, sheet_id, lines):
    sum_row   = find_sum_row(service, sheet_id)
    available = sum_row - FIRST_ROW
    needed    = len(lines)

    # Add rows inside the table (copying format from the row above) if there isn't room
    if needed > available:
        extra = needed - available
        service.spreadsheets().batchUpdate(
            spreadsheetId=sheet_id,
            body={"requests": [{"insertDimension": {
                "range": {"sheetId": tab_gid(service, sheet_id), "dimension": "ROWS",
                          "startIndex": FIRST_ROW, "endIndex": FIRST_ROW + extra},
                "inheritFromBefore": True,
            }}]},
        ).execute()
        sum_row += extra
        available = needed

    last_row = FIRST_ROW + available - 1
    blanks = available - needed
    a_to_f = [[l["start"], l["end"], l["owner"], RESTRICTED, l["name"], DELIVERABLES] for l in lines]
    a_to_f += [[""] * 6] * blanks
    j_to_k = [[FEE_TYPE, l["cost"]] for l in lines] + [["", ""]] * blanks

    service.spreadsheets().values().batchUpdate(
        spreadsheetId=sheet_id,
        body={
            "valueInputOption": "USER_ENTERED",
            "data": [
                {"range": f"'{ATB_TAB}'!A{FIRST_ROW}:F{last_row}", "values": a_to_f},
                {"range": f"'{ATB_TAB}'!J{FIRST_ROW}:K{last_row}", "values": j_to_k},
                {"range": f"'{ATB_TAB}'!K{sum_row}", "values": [[f"=SUM(K{FIRST_ROW}:K{last_row})"]]},
            ],
        },
    ).execute()
    return FIRST_ROW, last_row

# ── Slack message ─────────────────────────────────────────────────────────────

def build_blocks(lines, sheet_id, written_range):
    today = date.today().strftime("%A, %d %B %Y")
    header = f":page_facing_up: *ATB Builder | {REGION} | {quarter_label()} | {today}*"
    if WORKFLOW_MODE == "test":
        header += "\n🧪 _TEST RUN: preview only, the ATB sheet has NOT been changed_"
    blocks = [section(header)]
    owner = MF_OWNER_FY28.get(REGION) if FISCAL_YEAR == "FY28" else None
    if owner:
        blocks.append(section(f"MF Owner: <@{owner[1]}>"))

    if written_range:
        blocks.append(section(f":white_check_mark: {len(lines)} lines written to rows {written_range[0]}-{written_range[1]}. SUM row updated."))
    else:
        blocks.append(section(f":eyes: {len(lines)} lines will be written, starting at row {FIRST_ROW}. Fee Type: *{FEE_TYPE}*"))

    c_n = max(max(len(l["name"]) for l in lines), len("Market"))
    c_o = max(max(len(l["owner"] or "-") for l in lines), len("Business Owner"))
    c_d = max(len(f"{l['start']} - {l['end']}") for l in lines)
    width = c_n + c_o + c_d + 22
    for q in QUARTER_ORDER:
        q_lines = [l for l in lines if l["quarter"] == q]
        if not q_lines:
            continue
        rows = [f"{'Flight':<{c_d}}  {'Market':<{c_n}}  {'Business Owner':<{c_o}}  Total Cost", "-" * width]
        for l in q_lines:
            rows.append(f"{l['start'] + ' - ' + l['end']:<{c_d}}  {l['name']:<{c_n}}  {(l['owner'] or '-'):<{c_o}}  ${l['cost']:,.0f}")
        sub = sum(l["cost"] for l in q_lines)
        blocks.append(section(f"*{quarter_name(q)}*  _(subtotal ${sub:,.0f})_\n```" + "\n".join(rows) + "```"))

    total = sum(l["cost"] for l in lines)
    blocks.append(section(f":moneybag: *Total: ${total:,.0f}*"))
    blank_owners = sorted({l["name"] for l in lines if not l["owner"]})
    if blank_owners:
        blocks.append(section(f":warning: No Salesforce Business Owner on file for: {', '.join(blank_owners)}. Please fill in manually."))
    blocks.append(divider())
    blocks.append(section(f":spreadsheet: *<https://docs.google.com/spreadsheets/d/{sheet_id}|Open ATB>*"))
    return blocks

# ── Main ──────────────────────────────────────────────────────────────────────

def main():
    if not ATB_SHEET:
        raise SystemExit("No ATB sheet link provided.")
    sheet_id = sheet_id_from(ATB_SHEET)
    print(f"ATB Builder: {REGION} {FISCAL_YEAR} {QUARTER} → {sheet_id} ({WORKFLOW_MODE})")

    service = get_sheets_service()
    lines = build_lines(service)

    written_range = None
    if WORKFLOW_MODE == "live":
        written_range = write_lines(service, sheet_id, lines)
        print(f"Written rows {written_range[0]}-{written_range[1]}.")

    client = WebClient(token=SLACK_TOKEN)
    try:
        client.chat_postMessage(
            channel=SLACK_CHANNEL,
            text=f"ATB Builder: {REGION} {quarter_label()}",
            blocks=build_blocks(lines, sheet_id, written_range),
        )
        print(f"Summary sent to {SLACK_CHANNEL}.")
    except SlackApiError as e:
        print(f"Slack error: {e.response['error']}")
        raise SystemExit(1)

if __name__ == "__main__":
    main()
