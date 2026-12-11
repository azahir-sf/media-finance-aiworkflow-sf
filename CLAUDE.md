# Media Finance AI Workflow — Project Context

## What this project is

A set of automated Slack workflows for the Paid Media Finance team at Salesforce, triggered via GitHub Actions and managed through a web console hosted on GitHub Pages.

**Repo:** `azahir-sf/media-finance-aiworkflow-sf` (private)
**Console (live):** `https://azahir-sf.github.io/media-finance-aiworkflow-sf/`
**Local path:** `/Users/azahir/claude/media-finance-aiworkflow-sf/`

---

## File structure

```
index.html                          Web console (all UI in one file)
logo.png                            Salesforce cloud logo for header
workflows/
  budget_transfer_digest.py         Budget Transfer Digest workflow
  ump_lock.py                       UMP Lock Announcement workflow
  ipro_sync_reminder.py             iProspect Finance Sync Reminder workflow
  edit_message.py                   One-off utility to edit a bot message
.github/workflows/
  budget-transfer.yml               GitHub Actions for Budget Transfer
  ump-lock.yml                      GitHub Actions for UMP Lock
  ipro-sync-reminder.yml            GitHub Actions for iPro Reminder
  edit-message.yml                  GitHub Actions for edit utility
  keepalive.yml                     Daily no-op to prevent GitHub disabling scheduled workflows
```

---

## Workflows built

### 1. Budget Transfer Digest (`budget_transfer_digest.py`)
- Reads FY27 Paid Media Budget Transfer Google Sheet (ID: `1zr_aKPzHIlYhbO4V7DUR24CsQC1ICsBeMWB6dIikI1A`)
- Filters pending TRX submissions from Internal and External Transfer tabs
- Groups by MF owner, shows actionable vs. awaiting sign-off rows
- Posts formatted Slack Block Kit message
- **Schedule:** Tuesday & Thursday, tries every hour at :17 from 5am-12pm UTC. A guard step skips if a `[team]` run already succeeded that day, so only one post goes out. (GitHub delays/drops on-the-hour crons — don't revert to a single `0 5` slot.) Same pattern on the iPro reminder (Wed 10am-3pm UTC).
- **Current quarter:** Q4 — tabs read: `FY27Q4 Internal Transfers` and `FY27Q4 External Transfers`
- **Quarter control:** Set via `QUARTER` input in yml (default Q4). Update default when quarter changes.
- When 0 actionable rows, posts a single "all caught up" line with excluded row count (listing all rows caused `invalid_blocks` error — do not revert this)

### 2. UMP Lock Announcement (`ump_lock.py`)
- Reads per-channel lock data from UMP Lock Sheet (ID: `1Lx-4CoNRXpazJ5VtnslHO3P2TWlZ50VNM7IytBaAJ6c`)
- Tab: `UMP LOCK MESSAGE AUTOMATION_ASIN`
- Posts intro message to MF channel, then per-channel drafts in a thread
- Each draft shows 5-quarter amounts, ATB change summary, CC line with iPro POC tags
- **Trigger:** On demand (quarterly — Q2, Q3, Q4)
- **Quarter config:** Q2 (19 Jun / 23 Jun), Q3 (18 Sep / 22 Sep), Q4 (11 Dec / 14 Dec)
- **Column mapping:** each lock has its own column section in the sheet (June / September / December). `QUARTER_CONFIG` holds `base` (Q1 column of that section: Q2=7, Q3=23, Q4=40), `prev_issue` (shown as "No change from ATB issue N" — kept at 2, same wording as Q3). Layout from base: Q1-Q5, NEW ATB, blank, ATB#1-#6, TOTAL REVISED, CHECK.
  - Change summary shows ATB #1-#4 always, #5 and #6 only if non-zero (Q4 change sits in #5 for most rows, #6 for Cloud Priorities)
  - Script stops if any row's CHECK column isn't TRUE
- **Sheet read range:** `A1:BE40` (includes the iPro POC table below the channel rows)
- **iPro POC tags are read from the sheet's POC table** (col B bucket, col D Slack IDs split by "/"), not hardcoded. Bucket match ignores case/line breaks. Script stops if a bucket has no POC row.
- Q3 incremental POs P132971 (Core Cloud Search) and P132052 (AMER Field Priorities) added Dec 2026 — same bucket names as parent rows
- **Bucket name in sheet:** `"Cloud Priorities & Global Campaigns"` (combined — not separate). This key must exist in `IPRO_IDS` and `ATB5_BUCKETS`.

### 3. iProspect Finance Sync Reminder (`ipro_sync_reminder.py`)
- Posts a weekly Wednesday reminder to update the iPro Finance call agenda
- Links to the shared Google Doc agenda
- **Schedule:** Wednesday at 10am UTC (moved from 3pm — GitHub runners run 3-5hrs late, so 10am ensures delivery by ~2pm GMT)
- No Google Sheets dependency

### 4. Edit Message utility (`edit_message.py`)
- One-off script to edit an existing bot message by channel + timestamp
- Used manually when a correction is needed post-send

### 5. Keepalive (`keepalive.yml`)
- Runs daily at 6am UTC with `echo "keepalive"`
- Prevents GitHub from disabling scheduled workflows on inactive repos

---

## Web Console (`index.html`)

A single-page HTML/CSS/JS dashboard that lets the team trigger workflows manually.

- GitHub Personal Access Token stored in browser localStorage (never sent anywhere except GitHub)
- Each workflow card has a **Send To** dropdown (test channel, team channel, individual DMs, sandbox)
- **Test/Live toggle** — Test adds a 🧪 disclaimer to the message; Live sends clean
- Sandbox channel option shows a workspace selector (sandbox vs production)
- Activity log panel at the bottom shows trigger status
- Fetches last run status from GitHub Actions API for the Budget Transfer card
- Budget Transfer card has a **Quarter dropdown** (Q1–Q4, default Q4) — same pattern as UMP Lock card

**Channels hardcoded in the console:**
- `C0BPQEHNGUV` — #mf-testing-ai-workflow (default / safe test destination)
- `CHANNEL` — #media-finance-team-channel (real team channel, uses `SLACK_CHANNEL_ID` secret)
- `C0721HF08ES` — #media-finance-team-channel actual channel ID (stored as `SLACK_CHANNEL_ID` secret)
- `C0BUK5NBC11` — Sandbox channel

**Planned / coming soon (greyed out cards):**
- PR / CO Status Tracker (Coupa)
- Invoice Tracker
- AI Procurement Agent

---

## Environment variables / secrets (GitHub Actions)

| Secret | Purpose |
|--------|---------|
| `SLACK_BOT_TOKEN` | Bot token for all Slack posts (production) |
| `SLACK_BOT_TOKEN_SANDBOX` | Bot token for sandbox workspace |
| `GOOGLE_CREDENTIALS_APPDEV` | GCP service account JSON (Salesforce AppDev tenant) for Sheets access |
| `SLACK_CHANNEL_ID` | Real team channel ID — `C0721HF08ES` — used when `SEND_TO=CHANNEL` |

- `WORKFLOW_MODE` — `test` (adds disclaimer) or `live` (clean message); set per-run via dispatch inputs
- `SEND_TO` — target channel/user ID; set per-run; defaults to Asin's DM if not supplied
- `QUARTER` — for UMP Lock and Budget Transfer; set per-run via dispatch inputs

**Important:** Every workflow yml that uses `SEND_TO=CHANNEL` must also pass `SLACK_CHANNEL_ID` as an env var. Missing this causes messages to fall back to Asin's DM silently.

---

## Slack IDs (MF team)

| Name | Slack ID |
|------|----------|
| Rachel La | U06D4UX21U7 |
| Asin Zahir | U07628FGAN9 |
| Arslan Farooq | U074S9XEE6L |
| Asher Oosterbaan | U072E5U4P6V |
| Andrea Li | U039M2ZENLE |
| Erika Baggs-Geoghegan | U02RWMXJC72 |
| Antoinette Mendoza | U09C1NRJ857 |

---

## MF ownership by bucket — FY28 (confirmed 30 Nov 2026)

FY27 ownership stays as-is in existing workflows (UMP Lock, Strat vs Exec) until FY27 runs are finished. Switch to this table for FY28.

| Bucket | FY28 MF Owner |
|--------|---------------|
| Core Cloud Search | Asher Oosterbaan |
| Cloud Priorities | Asher Oosterbaan |
| AMER Field Priorities | Rachel La |
| EMEA Field Priorities | Asin Zahir |
| APAC Field Priorities | Rachel La |
| LATAM Field Priorities | Arslan Farooq |
| Global OUs Field Priorities | Rachel La |

Used by `atb_builder.py` (`MF_OWNER_FY28`).

---

## iPro POC Slack IDs (UMP Lock CC line)

> Source of truth is now the POC table in the UMP Lock sheet — the table below is reference only.

| Bucket | Slack ID(s) |
|--------|-------------|
| Core Cloud Search | U08PVDE05K2 |
| Cloud Priorities | U08RWMNDNRH (Walker Osterberg) |
| Global Campaigns | U08RWMNDNRH |
| Cloud Priorities & Global Campaigns | U08RWMNDNRH |
| AMER Field Priorities | U0B86B1QN2K |
| EMEA Field Priorities (UKI & CENTRAL) | U090BG92P39, U08SY1KDNPQ, U08PTCS2ARZ |
| EMEA Field Priorities (FRANCE & NORTH & SOUTH) | U090BG92P39, U08SY1KDNPQ, U08PTCS2ARZ |
| APAC Field Priorities | U09GQCW89TP |
| LATAM Field Priorities | U09D6CBDXGS |
| SMB & NextGen Platform Field Priorities Global OUs | U08VC29F8CW, U0B4EN9J3RT, U09B8UK5E8M |
| Public Sector Field Priorities Global OU | U090BG92P39, U08SY1KDNPQ, U08PTCS2ARZ |

Every UMP Lock message CC line also always includes: Andrea Li (`U039M2ZENLE`), Erika Baggs-Geoghegan (`U02RWMXJC72`), Antoinette Mendoza (`U09C1NRJ857`).

---

## GCP / Google Sheets auth

- Service account JSON stored as `GOOGLE_CREDENTIALS_APPDEV` GitHub secret
- Under Salesforce AppDev GCP tenant (migrated from personal Gmail — complete)
- AppDev is dev/test only. Production GCP project requires BaseCamp ticket (pending — lower priority)
- Scopes: `spreadsheets.readonly`

---

## Slack Bot approval status

- Internal bot (GitHub Actions) — approved and working
- **External bot (Heroku) — pending final EntSec sign-off**

### External bot approval progress (as of Nov 2026)
- Submitted via #slack-app-approvals — LMO Jisaki is the reviewer
- All technical requirements met: fail-closed allowlist (9 channels), Heroku Private Space (det-media-finance-prod-space), secrets in Heroku Config Vars
- Ethics approved, Legal confirmed no approval needed (no LLM element)
- TPSA-7800 referenced for NDA/DPA coverage with iProspect/Dentsu
- SOX confirmed not applicable
- **Outstanding from Lmo (last message):** verify TPSA-7800 NDA/DPA on record, then pass to EntSec for final sign-off
- **Committed by Asin:** rotate bot token + GCP service account key at cutover, 90-day rotation schedule (owner: Asin), retire internal bot within 2 weeks of external bot going live

### External bot production details
- Heroku app: `mf-bot-media-finance-prod-d0e921ce6128.herokuapp.com`
- Heroku space: `det-media-finance-prod-space`
- Secrets: bot token + Google credentials in Heroku Config Vars (prod)
- Approved channels (9): C0721HF08ES, C09BHTMPG1J, C09BHTN4K7E, C09AWF3BD0T, C09BFT2HNCW, C095L26C3GF, C09D76FDW6B, C09THMZ4FEF, C08NCK7F5HD

---

## Open items / next to build

- **UMP Lock POC preview flow** — before live send to iPro channels, bot DMs each MF owner their draft so they can verify numbers and react ✅. Prevents wrong numbers going out unchecked. Manager-requested after Q3 incident where iPro POC used wrong number from the message.
- **Production GCP project** — BaseCamp ticket needed to move off AppDev tenant for production use

---

## Warren — AI Slack Assistant

Warren is a separate Python project at `/Users/azahir/warren/`. It is an AI-powered Slack bot for the Paid Media Finance team built on the Claude Agent SDK.

### How to start Warren locally

```bash
source ~/warren/.venv/bin/activate
cd ~/warren && python app.py
```

Or alternatively: `cd ~/warren && slack run`

### Warren tools

| Tool | What it does |
|------|-------------|
| `check_signoffs` | Reads Budget Transfer sheet, reports missing sign-offs by MF owner |
| `post_budget_digest` | Posts formatted Budget Transfer Digest to Slack |
| `read_budget_transfers` | Reads live data from Budget Transfer sheet |
| `post_ipro_reminder` | Posts weekly iPro Finance Sync agenda reminder |
| `post_ump_lock` | Posts full UMP Lock announcement (intro + per-channel thread) |
| `trigger_workflow` | Triggers GitHub Actions workflows |
| `add_emoji_reaction` | Adds emoji reaction to Slack messages |

### Warren credentials (local .env at `~/warren/.env`)

| Variable | Purpose |
|----------|---------|
| `ANTHROPIC_API_KEY` | LLM Gateway Express dev key (`sk-...hG7g`) — personal dev use only |
| `SLACK_BOT_TOKEN` | Bot OAuth token (`xoxb-...`) |
| `SLACK_APP_TOKEN` | App-level token for socket mode (`xapp-...`) |
| `GOOGLE_CREDENTIALS` | Path to GCP service account JSON |
| `GITHUB_TOKEN` | For triggering GitHub Actions workflows |

### Warren hosting status (as of Oct 2026)

- **Currently running:** Locally via `python app.py` or `slack run`
- **EC2 (Embark):** Confirmed dead end — Embark sandboxes are deliberately isolated from Salesforce's internal network by policy. Cannot reach LLM Gateway.
- **Heroku Private Space:** Provisioned — `det-media-finance-dev-space` and `det-media-finance-prod-space`. Account activation required. Network reachability to LLM endpoint still to be confirmed.
- **LLM Gateway Express:** Current API keys are personal dev keys only — no path to production. Need Einstein LLM Gateway or Foundational LLM Services for a hosted service.

### Warren go-live checklist

1. Confirm correct LLM endpoint → `#llm-gateway-express-support` and `#foundational-llm-services-support`
2. Get AI Council approval → `#proj-ai-council`
3. Activate Heroku account and deploy to `det-media-finance-dev-space`
4. Get service account API key (requires L4 budget approval, possibly EVP sign-off)
5. Test in Slack sandbox + record video walkthrough
6. Resubmit Slack app → `#slack-app-approvals` with AI Council approval attached

### Key Slack channels for Warren progress

| Channel | Purpose |
|---------|---------|
| `#llm-gateway-express-support` | LLM endpoint questions, service account key |
| `#foundational-llm-services-support` | Alternative LLM endpoint |
| `#proj-ai-council` | AI Council approval (required before go-live) |
| `#slack-app-approvals` | Slack app resubmission |
| `#heroku-business-operations` | Heroku provisioning questions |
| `#matrix-agent-platform` | Alternative hosting path (Matrix Agent) |

---

## Key design decisions

- All workflow Python files are self-contained — no shared utility modules
- `WORKFLOW_MODE=test` and `SEND_TO` are set via GitHub Actions dispatch inputs, not hardcoded
- The console always defaults to test mode on load (never restores last toggle state) to prevent accidental live sends
- Block Kit is used for all Slack messages for consistent formatting
- Column indexes in `ump_lock.py` are constants at the top — update these if the sheet structure changes
- GitHub scheduled workflows run 3-5 hours late — set crons early enough to account for this
- Unicode fullwidth `＃` (U+FF03) used in ATB issue numbers to prevent Slack parsing `#2` as a channel link
- Each UMP Lock quarter is its own Block Kit section block — putting all 5 in one block exceeds Slack's 3000-char limit
