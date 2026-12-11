"""
UMP Lock Announcement — Phase 1
Reads per-channel lock data from Google Sheets and posts draft UMP lock messages
to the Media Finance Slack channel for team review before sending to external channels.
"""

import os
import json
from datetime import date
from google.oauth2 import service_account
from googleapiclient.discovery import build
from slack_sdk import WebClient
from slack_sdk.errors import SlackApiError

# ── Config ────────────────────────────────────────────────────────────────────

SPREADSHEET_ID = "1Lx-4CoNRXpazJ5VtnslHO3P2TWlZ50VNM7IytBaAJ6c"
SHEET_TAB      = "UMP LOCK MESSAGE AUTOMATION_ASIN"
SLACK_TOKEN    = os.environ["SLACK_BOT_TOKEN"]
GOOGLE_CREDS   = os.environ["GOOGLE_CREDENTIALS"]
WORKFLOW_MODE  = os.environ.get("WORKFLOW_MODE", "test").strip().lower()
QUARTER        = os.environ.get("QUARTER", "Q4").strip().upper()
SEND_TO = os.environ.get("SEND_TO", "U07628FGAN9").strip()
if SEND_TO == "CHANNEL":
    SLACK_CHANNEL = os.environ.get("SLACK_CHANNEL_ID", "U07628FGAN9")
else:
    SLACK_CHANNEL = SEND_TO or "U07628FGAN9"

# ── Channel allowlist — fails closed ─────────────────────────────────────────
APPROVED_CHANNELS = {
    "C0721HF08ES",  # #media-finance-team-channel (internal)
    "C0BUK5NBC11",  # sandbox channel (testing only)
    "C0BPQEHNGUV",  # #mf-testing-ai-workflow (console default test destination)
    "D0BPD5H8N8H",  # Asin Zahir DM — Heroku external bot
    "U07628FGAN9",  # Asin Zahir — GitHub Actions internal bot
    "U06D4UX21U7",  # Rachel La
    "U072E5U4P6V",  # Asher Oosterbaan
    "U074S9XEE6L",  # Arslan Farooq
    "D075ZC50RP1",  # Andrea Li DM
    "C09BHTMPG1J",  # #ip-core-cloud-search-budget
    "C09BHTN4K7E",  # #ip-cloud-priorities-budget
    "C09AWF3BD0T",  # #ip-amer-field-budget
    "C09BFT2HNCW",  # #ip-emea-field-budget
    "C095L26C3GF",  # #ip-sf-apac-media-budget
    "C09D76FDW6B",  # #ip-latam-field-budget
    "C09THMZ4FEF",  # #ip-global-ou-field-budget
    "C08NCK7F5HD",  # #team-finance-iprospect
}
if SLACK_CHANNEL not in APPROVED_CHANNELS:
    raise SystemExit(f"Destination {SLACK_CHANNEL} is not on the approved list. Aborting.")

SLACK_IDS = {
    "Rachel La":        "U06D4UX21U7",
    "Asin Zahir":       "U07628FGAN9",
    "Arslan Farooq":    "U074S9XEE6L",
    "Andrea Li":        "U039M2ZENLE",
    "Asher Oosterbaan": "U072E5U4P6V",
}

GMT_OWNERS = {"Asin Zahir", "Arslan Farooq"}

# iPro POC Slack IDs by bucket — read from the POC table in the sheet (below the channel rows):
# col B = bucket, col C = names, col D = Slack IDs separated by "/". Filled in main().
IPRO_IDS = {}

def norm(text):
    return " ".join(text.split()).upper()

def load_ipro_ids(all_rows):
    for r in all_rows:
        bucket, ids = safe(r, 1), safe(r, 3)
        if bucket and not bucket.startswith("#") and ids.startswith("U"):
            IPRO_IDS[norm(bucket)] = [i.strip() for i in ids.split("/") if i.strip()]

def ipro_mentions(bucket):
    return " / ".join(f"<@{uid}>" for uid in IPRO_IDS[norm(bucket)])

# Each lock has its own section of columns in the sheet (June / September / December).
#   base       = column of Q1 in that section (0-indexed). Layout from base:
#                Q1-Q5, NEW ATB, blank, ATB#1-#6, TOTAL REVISED, CHECK
#   prev_issue = the ATB issue unchanged quarters are compared against (kept as Q3 wording)
#   prev_base  = Q1 column of the previous lock's section — used to spot POs with no change this lock
QUARTER_CONFIG = {
    "Q2": {"lock_date": "June 19, 2026",      "atb_deadline": "June 23, 2026",      "locked_q_num": 2,
           "base": 7,  "prev_issue": 2, "prev_base": None},
    "Q3": {"lock_date": "September 18, 2026", "atb_deadline": "September 22, 2026", "locked_q_num": 3,
           "base": 23, "prev_issue": 2, "prev_base": 7},
    "Q4": {"lock_date": "December 11, 2026",  "atb_deadline": "December 14, 2026",  "locked_q_num": 4,
           "base": 40, "prev_issue": 2, "prev_base": 23},
}

def cols(config):
    b = config["base"]
    return {
        "q":         {q: b + q - 1 for q in range(1, 6)},
        "total_atb": b + 5,
        "atb":       {n: b + 6 + n for n in range(1, 7)},
        "total_rev": b + 13,
        "check":     b + 14,
    }

def is_no_change(row, config):
    """True when Q1-Q5 and NEW ATB match the previous lock's section exactly (and that section is filled in)."""
    pb = config.get("prev_base")
    if pb is None:
        return False
    prev = [safe(row, pb + i) for i in range(6)]
    curr = [safe(row, config["base"] + i) for i in range(6)]
    return all(prev) and prev == curr

Q_LABELS = {1: "Q1 FY27", 2: "Q2 FY27", 3: "Q3 FY27", 4: "Q4 FY27", 5: "Q1 FY28 PRELIM"}
Q_EMOJIS = {1: ":1-blue:", 2: ":2-blue-9096:", 3: ":3-blue:", 4: ":4-blue:", 5: ":5-blue:"}
Q_DATES  = {
    1: ("2/1/2026",  "4/30/2026"),
    2: ("5/1/2026",  "7/31/2026"),
    3: ("8/1/2026",  "10/31/2026"),
    4: ("11/1/2026", "1/31/2027"),
    5: ("2/1/2027",  "4/30/2027"),
}

# ── Google Sheets ─────────────────────────────────────────────────────────────

def get_sheets_service():
    creds_dict = json.loads(GOOGLE_CREDS)
    creds = service_account.Credentials.from_service_account_info(
        creds_dict, scopes=["https://www.googleapis.com/auth/spreadsheets.readonly"]
    )
    return build("sheets", "v4", credentials=creds)

def read_sheet(service):
    result = service.spreadsheets().values().get(
        spreadsheetId=SPREADSHEET_ID,
        range=f"'{SHEET_TAB}'!A1:BE40"
    ).execute()
    return result.get("values", [])

# ── Helpers ───────────────────────────────────────────────────────────────────

def safe(row, idx):
    try: return str(row[idx]).strip()
    except IndexError: return ""

def mention(name):
    uid = SLACK_IDS.get(name)
    return f"<@{uid}>" if uid else f"*{name}*"

def timezone_for(owner):
    return "GMT" if owner in GMT_OWNERS else "PST"

def fmt_amount(raw):
    val = raw.strip().replace("$", "").replace(",", "")
    if val.startswith("(") and val.endswith(")"):
        val = val[1:-1]
    try:
        return f"${int(float(val)):,}"
    except ValueError:
        return raw

def fmt_atb(raw):
    val = raw.strip()
    if not val or val == "0":
        return "$0"
    if val.startswith("(") and val.endswith(")"):
        num = val[1:-1].replace(",", "")
        try:
            return f"${int(float(num)):,} decrease"
        except ValueError:
            return f"{val} decrease"
    try:
        return f"${int(float(val.replace(',', ''))):,} increase"
    except ValueError:
        return val

def section(text):
    return {"type": "section", "text": {"type": "mrkdwn", "text": text}}

def divider():
    return {"type": "divider"}

# ── Quarter section builder ───────────────────────────────────────────────────

def quarter_line(q_num, amount, locked_q_num, prev_issue, no_change=False):
    emoji        = Q_EMOJIS[q_num]
    label        = Q_LABELS[q_num]
    d_start, d_end = Q_DATES[q_num]

    if q_num == 5:
        note     = "(Change reflected by Media Finance)"
        amt_type = "Estimated Amount"
        extra    = (
            "\n\n\n:importantred: Please note that Media Finance reserves the rights to update Q1FY28 "
            "amount upon receiving the ATB from iPro and before final PR submission. Should the amount "
            "for Q1FY28 change, Media Finance will own adjusting the campaign detail table proportionally "
            "and will inform iPro on the changes."
        )
    elif q_num == locked_q_num:
        note     = "(No change / update)" if no_change else "(to be updated by iPro)"
        amt_type = "Final Amount"
        extra    = ""
    elif q_num < locked_q_num:
        note     = f"(No change from ATB issue {prev_issue})"
        amt_type = "Final Amount"
        extra    = ""
    else:
        note     = f"(No change from ATB issue {prev_issue})"
        amt_type = "Initial Amount"
        extra    = ""

    return f"{emoji} *{label}* {note}\n\n• {amt_type}: {fmt_amount(amount)}\n• Dates: {d_start}-{d_end}{extra}"

# ── Per-channel message blocks ────────────────────────────────────────────────

def build_channel_blocks(row, config):
    locked_q  = config["locked_q_num"]
    lock_date = config["lock_date"]
    atb_date  = config["atb_deadline"]

    channel  = safe(row, 1)
    bucket   = safe(row, 5)
    po       = safe(row, 6)
    sf_owner = safe(row, 3)
    ipro     = safe(row, 4)
    tz       = timezone_for(sf_owner)

    c         = cols(config)
    q_amounts = {q: safe(row, c["q"][q]) for q in range(1, 6)}
    total_atb = safe(row, c["total_atb"])
    atbs      = {n: safe(row, c["atb"][n]) for n in range(1, 7)}
    total_rev = safe(row, c["total_rev"])
    no_change = is_no_change(row, config)

    blocks = [
        divider(),
        section(f"*{channel}* | _{bucket}_ | {po}"),
        section(
            f":announce-2711:: <!here>\n\n"
            f":lock: The {QUARTER} FY27 *{bucket}* Strategy UMP is officially locked as of 5PM {tz} "
            f"on {lock_date}. Please provide ATB/Change form based on instructions provided below "
            f"by EOD {atb_date} {tz}."
        ),
        section(
            f":memo: *Amounts to be included on ATB*\n"
            f"Below are the details of what must be included on the Change Form for *{po}*, following "
            f"the established 5-qtr PR approach. You only need to complete the ATB for the final "
            f"{QUARTER} portion; all others have been completed by Media Finance. Please validate you "
            f"are aligned with all other quarters."
        ),
    ]

    # No-change POs: heading + banner only, no breakdown
    if no_change:
        return blocks[:2] + [section(
            f":large_green_circle: *NO CHANGE / UPDATE TO {po} FOR {QUARTER} FY27*. All amounts are "
            f"the same as the previous lock."
        )]

    # Each quarter in its own block to avoid Slack's 3000-char block limit
    for q in range(1, 6):
        blocks.append(section(quarter_line(q, q_amounts[q], locked_q, config["prev_issue"], no_change)))

    # Change summary: issues 1-4 always, 5 and 6 only if non-zero
    H = "＃"  # Unicode fullwidth # — prevents Slack parsing as a channel link
    atb_lines = []
    for n in range(1, 7):
        val = atbs[n]
        if n <= 4 or (val and val != "0"):
            label = f"ATB Issue {H}{n} Amount" if n == 1 else f"ATB Issue {H}{n}"
            atb_lines.append(f"{label}: {fmt_atb(val)}")
    blocks.append(section(
        f"*TOTAL ATB AMOUNT: {fmt_amount(total_atb)}*\n"
        f":channel_summary_alt: *Change Summary to be included in Change Form for PO {po}:*\n\n"
        + "\n".join(atb_lines) + "\n"
        f"Total Revised Cost: {fmt_amount(total_rev)}\n\n"
        f"Please acknowledge the message here with :eyes: and please do not hesitate to reach out "
        f"to me with any questions. Thanks!\n"
        f"CC: {mention(sf_owner)} / <@U039M2ZENLE> / <@U02RWMXJC72> / <@U09C1NRJ857> / {ipro_mentions(bucket)}"
    ))

    return blocks

# ── Intro message ─────────────────────────────────────────────────────────────

def build_intro_blocks(config, num_channels):
    today      = date.today().strftime("%A, %d %B %Y")
    lock_date  = config["lock_date"]
    atb_date   = config["atb_deadline"]
    mode_label = "🧪 _TEST RUN: this message is a test and was not sent to the team channel_\n" if WORKFLOW_MODE == "test" else ""

    return [
        section(
            f":lock: *UMP Lock Announcement | {QUARTER} FY27 | {today}*\n{mode_label}"
            f"<!here> Hi team! Please see below for the {QUARTER} UMP lock messages "
            f"({num_channels} POs). We will publish in our respective channels on "
            f"*{lock_date}* at 5pm local time.\n\n"
            f"Please remember to fill out the ATB for all Qs except *{QUARTER}* and include in your "
            f"publish message. ATB/Change form due by *{atb_date}*. "
            f"Please let me/Andrea know if any questions!"
        ),
        section(
            f":rotating_light: *ACTION REQUIRED: REVIEW YOUR NUMBERS BEFORE PUBLISHING* :rotating_light:\n"
            f"*Every MF owner must check each figure in their drafts below against the UMP before "
            f"posting to the iProspect channels. Do not publish until you have done this.*"
        ),
    ]

# ── Main ──────────────────────────────────────────────────────────────────────

def main():
    config = QUARTER_CONFIG.get(QUARTER)
    if not config:
        print(f"Unknown quarter: {QUARTER}. Must be Q2, Q3, or Q4.")
        raise SystemExit(1)

    print(f"Building UMP Lock digest for {QUARTER}...")

    service  = get_sheets_service()
    all_rows = read_sheet(service)

    # Data rows start at index 4 (row 5) — rows with a channel name in col B AND a PO in col G
    # (the PO check skips the #team-finance-iprospect row, which has no PO)
    data_rows = [r for r in all_rows[4:] if safe(r, 1).startswith("#") and safe(r, 6)]
    print(f"Found {len(data_rows)} channel rows.")

    # Stop if any row's CHECK column (ATB issues add up to NEW ATB) isn't TRUE
    check_col = cols(config)["check"]
    bad = [safe(r, 1) for r in data_rows if safe(r, check_col).upper() != "TRUE"]
    if bad:
        print(f"CHECK column is not TRUE for: {', '.join(bad)}. Fix the sheet and re-run.")
        raise SystemExit(1)

    # Stop if any bucket has no iPro POC in the sheet's POC table
    load_ipro_ids(all_rows)
    missing = sorted({safe(r, 5) for r in data_rows if norm(safe(r, 5)) not in IPRO_IDS})
    if missing:
        print(f"No iPro POC Slack IDs in the POC table for: {', '.join(missing)}. Fix the sheet and re-run.")
        raise SystemExit(1)
    for b, ids in IPRO_IDS.items():
        print(f"  POC {b}: {len(ids)} tag(s)")

    client = WebClient(token=SLACK_TOKEN)

    try:
        # Post intro to channel
        intro_blocks = build_intro_blocks(config, len(data_rows))
        resp = client.chat_postMessage(
            channel=SLACK_CHANNEL,
            text=f"UMP Lock Announcement | {QUARTER} FY27",
            blocks=intro_blocks,
        )
        thread_ts = resp["ts"]
        print(f"Intro posted. Posting {len(data_rows)} channel drafts in thread...")

        # Post each channel's draft as a thread reply
        for i, row in enumerate(data_rows):
            channel_name = safe(row, 1)
            print(f"  [{i+1}/{len(data_rows)}] {channel_name}{' (no change)' if is_no_change(row, config) else ''}")
            blocks = build_channel_blocks(row, config)
            client.chat_postMessage(
                channel=SLACK_CHANNEL,
                text=f"Draft: {channel_name}",
                blocks=blocks,
                thread_ts=thread_ts,
            )

        print(f"Done. {len(data_rows)} drafts posted in thread.")

    except SlackApiError as e:
        print(f"Slack error: {e.response['error']}")
        raise SystemExit(1)

if __name__ == "__main__":
    main()
