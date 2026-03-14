# Centflow AI Sales System

An autonomous, multi-agent AI sales platform purpose-built for Centflow — a UK web agency selling **Website Design**, **SEO Retainers**, **Paid Media**, and **AI Automation** to service businesses across the UK and Ireland.

The system sources prospects, enriches and scores them against a 100-point ICP model, audits their websites, predicts redesign likelihood, generates structured insight assets, writes personalised outreach, sends emails, handles replies, books discovery calls, and continuously learns — all without human intervention (or with a human-in-the-loop gate if preferred).

---

## Table of Contents

1. [What It Does](#what-it-does)
2. [System Architecture](#system-architecture)
3. [Agent Reference](#agent-reference)
4. [Pipeline Flow](#pipeline-flow)
5. [ICP Scoring Model](#icp-scoring-model)
6. [Website Redesign Prediction Engine](#website-redesign-prediction-engine)
7. [Value Asset Generator](#value-asset-generator)
8. [Outreach Engine](#outreach-engine)
9. [All Commands](#all-commands)
10. [Workflow Recipes](#workflow-recipes)
11. [Requirements & Installation](#requirements--installation)
12. [Configuration Reference](#configuration-reference)
13. [Project Structure](#project-structure)

---

## What It Does

| Capability | Detail |
|---|---|
| **Lead Sourcing** | Finds prospects via Vibe Prospecting MCP, Google Maps scraping, or LinkedIn. Deduplicates via domain normalisation. |
| **Lead Enrichment** | Adds email addresses (Hunter/Apollo/Clearbit), LinkedIn profiles, company headcount, tech stack, and location data. |
| **Website Auditing** | Audits every prospect's website for CTA quality, page speed, SEO signals, trust signals, mobile UX, CMS, and Google Analytics usage. |
| **Redesign Prediction** | Scores 0-100 redesign likelihood from 4 deterministic signal categories (no extra AI call for the score). Identifies a time horizon and pitch hook. |
| **ICP Qualification** | 100-point weighted scoring across 8 dimensions. Segments leads into Tier 1/2/3/Disqualified. Blocks low-value leads via guardrails. |
| **Offer Matching** | Maps each qualified lead to the most relevant Centflow service with an ROI narrative and urgency trigger. |
| **Value Asset Generation** | Generates up to 5 typed, evidence-based insight assets per Tier 1/2 lead. Assets rotate across outreach touches to prevent repetition. |
| **Personalised Outreach** | Writes multi-touch email sequences using audit hooks, redesign signals, offer match, and value assets. Quality-gates on a 1-5 score. |
| **Automated Sending** | Sends via SMTP or Instantly.ai. Respects daily limits, minimum hours between touches, and DNC list. |
| **Reply Classification** | Classifies inbound replies by intent (positive / objection / OOO / not interested). Routes automatically or escalates to human. |
| **Appointment Setting** | Books discovery calls via Calendly when positive intent detected (confidence >= 70%). |
| **Follow-Up Sequences** | Multi-touch follow-ups with fresh value assets on each touch. After max touches, moves to 90-day re-engagement. |
| **Proposal Generation** | Creates tailored proposals for meeting-booked leads using all accumulated context. |
| **Analytics & Reporting** | Pipeline conversion rates, ICP tier distribution, outreach performance, digital maturity breakdown. |
| **Learning Loop** | Records outcomes, tracks which angles convert, feeds signals back to the scoring model. |
| **Guardrails** | Blocks DNC contacts, deduplicates domains, rate-limits sends, blocks high-quality sites that don't need Centflow, prevents zero-signal lead outreach. |

---

## System Architecture

```
                        +---------------------+
                        |   Orchestrator      |
                        |   (routes all tasks)|
                        +----------+----------+
                                   |
        +----------------------------------------------------------+
        |                   WORKER POOL                            |
        |  (per-agent concurrency, async task queue, SQLite)       |
        +-+---------+---------+---------+---------+---------+------+
          |         |         |         |         |         |
      [Source]  [Enrich]  [Audit]  [Redesign] [ICP]    [Offer]
          |
      [VAG]  [Outreach]  [Execution]  [Follow-up]  [Appointment]
          |
      [CRM Manager]  [Analytics]  [Learning]  [Scheduler]
```

The system runs as a single Python process. All agents share a SQLite database via a Repository layer and communicate by enqueueing tasks. The orchestrator routes pipeline transitions; the scheduler fires timed events (follow-ups, re-engagement, digests).

---

## Agent Reference

| # | Agent | Workers | Mission |
|---|---|:---:|---|
| 1 | `orchestrator_agent` | 2 | Routes tasks, manages stage transitions, escalates to human |
| 2 | `lead_sourcing_agent` | 1 | Finds prospects via Vibe MCP, Google Maps, or LinkedIn |
| 3 | `lead_enrichment_agent` | 3 | Email, LinkedIn, company data, tech stack enrichment |
| 4 | `website_audit_agent` | 2 | CTA, speed, SEO, UX, trust signals, CMS detection |
| 5 | `redesign_prediction_agent` | 2 | 0-100 redesign likelihood score + time horizon |
| 6 | `icp_qualification_agent` | 3 | 100-point ICP scoring across 8 weighted dimensions |
| 7 | `offer_matching_agent` | 2 | Best-fit service + ROI narrative + urgency trigger |
| 8 | `value_asset_generator_agent` | 2 | Up to 5 typed insight assets per qualified lead |
| 9 | `outreach_personalization_agent` | 2 | Personalised email copy using all accumulated context |
| 10 | `outreach_execution_agent` | 2 | Send via SMTP / Instantly.ai with rate limiting |
| 11 | `follow_up_agent` | 2 | Multi-touch sequences + inbound reply classification |
| 12 | `appointment_setter_agent` | 1 | Calendly booking for positive-intent leads |
| 13 | `crm_manager_agent` | 1 | Dedup, stale flags, daily digest |
| 14 | `analytics_agent` | 1 | Pipeline reports, outreach stats, ICP distribution |
| 15 | `sales_learning_agent` | 1 | Outcome recording, signal feedback loop |
| 16 | `proposal_support_agent` | 1 | Proposal generation for meeting-booked leads |
| 17 | `scheduler` | - | Timers: follow-ups, re-engagement, digests, re-scoring |

---

## Pipeline Flow

```
lead_found
  └─> lead_enrichment_agent
        └─> website_audit_agent
              └─> redesign_prediction_agent
                    └─> icp_qualification_agent
                          |
                          +--> [disqualified] --> stop
                          |
                          └─> [tier_1/2/3 qualified]
                                └─> offer_matching_agent
                                      └─> value_asset_generator_agent  (tier_1/2 only)
                                            └─> outreach_personalization_agent
                                                  └─> outreach_execution_agent
                                                        └─> contacted
                                                              |
                                                              +--> [no reply]
                                                              |       └─> follow_up_agent (touches 2-4)
                                                              |               └─> [no reply after max] --> 90-day re-engage
                                                              |
                                                              └─-> [reply] --> follow_up_agent._classify_reply
                                                                        |
                                                                        +--> positive --> appointment_setter_agent --> meeting_booked
                                                                        +--> objection --> human review
                                                                        +--> OOO --> scheduled re-contact
                                                                        └─-> not_interested --> DNC
```

---

## ICP Scoring Model

Leads are scored on 100 points across 8 dimensions:

| Dimension | Weight | What it measures |
|---|:---:|---|
| `pain_signals` | 25 pts | Number and severity of pain/buying signals detected |
| `website_audit_score` | 20 pts | Quality delta — how much room for improvement exists |
| `industry_tier` | 15 pts | Tier A (dental, estate agents, solicitors, aesthetics...) = max points |
| `revenue_fit` | 15 pts | Employee count proxy for budget capacity |
| `growth_signals` | 10 pts | Hiring, expanding, funding, rebranding signals |
| `digital_maturity_gap` | 5 pts | How far behind digitally vs. their industry benchmark |
| `decision_maker` | 5 pts | Is the contact a director / owner / principal? |
| `geographic_fit` | 5 pts | UK/Ireland premium vs. rest of world |
| **Redesign bonus** | +8 pts | Applied when redesign_likelihood_score >= 70 |

**Tier thresholds:**

| Tier | Score | Auto-approve outreach |
|---|:---:|:---:|
| Tier 1 | >= 72 | Yes |
| Tier 2 | >= 50 | Yes |
| Tier 3 | >= 32 | Yes |
| Disqualified | < 32 | No |

**ICP Guardrails** (automatic blocks regardless of score):
- Website quality score >= 80 AND fewer than 2 growth signals → blocked (they don't need us yet)
- Digital maturity score >= 80 AND ICP score < 80 → blocked (too sophisticated for our pitch)
- Zero pain signals AND zero buying signals → blocked (nothing to hook on)

**Industry Tiers:**
- **Tier A** (highest value): dental, estate agents, solicitors, aesthetics, mortgage brokers, accountants, recruitment, financial advisors, private healthcare, cosmetic surgery, opticians, veterinary
- **Tier B**: physiotherapy, fitness/gyms, construction, plumbing/trades, insurance brokers, conveyancing, letting agents, childcare
- **Tier C**: education, events, engineering, marketing agencies, IT support, cleaning services, landscaping

---

## Website Redesign Prediction Engine

Every enriched lead gets a **Redesign Likelihood Score** (0-100) computed from four deterministic signal categories — no Claude API call is needed for the score itself.

| Category | Max Points | Example Signals |
|---|:---:|---|
| **Website signals** | 30 | Dated design, no mobile optimisation, very slow page speed, missing lead capture, bad first impression |
| **Business signals** | 30 | Hiring marketing/digital staff, company expansion, funding received, rebranding activity |
| **Technology signals** | 20 | No Google Analytics, outdated CMS (Flash/old WordPress/Wix), no HTTPS, missing structured data |
| **Reputation signals** | 20 | Poor trust signals (< 2), weak value proposition, no reviews visible |

**Score bands:**
- **High (>= 70):** Very likely in active or imminent redesign decision — pitch redesign directly, +8 ICP bonus
- **Medium (50-69):** Strong indicators present — mention redesign as opportunity, +4 ICP bonus
- **Low (< 50):** Weaker signals — lead with other services first

After scoring, Claude is called once to generate a human-readable explanation, identify the top 3 driving signals, estimate a time horizon (3 / 6 / 12 months), and write a pitch hook for outreach.

---

## Value Asset Generator

For Tier 1/2 leads (or any lead with redesign score >= 60 or opportunity score >= 65), the VAG generates up to **5 structured insight assets** before outreach is written.

**Asset Types:**

| Type | What it captures | Primary service |
|---|---|---|
| `conversion_snapshot` | CTA positioning, lead capture effectiveness, conversion path | Website Design, AI Automation |
| `messaging_improvement` | Homepage headline, value proposition clarity | Website Design |
| `seo_quick_win` | Specific achievable SEO improvements (meta, schema, titles) | SEO Retainer |
| `ux_friction_point` | Specific usability problem causing drop-off | Website Design |
| `lead_gen_opportunity` | Missing enquiry capture or lead magnet | AI Automation, Website Design |
| `trust_gap` | Missing testimonials, accreditations, trust signals | Website Design |
| `competitor_insight` | What well-performing competitors do that they don't | Website Design, SEO, Paid Media |

Each asset has: `headline` · `observation` (specific, evidence-based) · `improvement` (concrete recommendation) · `service_angle` · `impact_estimate` (high/medium/low).

Assets are **consumed in order across touches** — outreach touch 1 uses assets 1-3, follow-up touch 2 uses assets 4-5, so each message leads with a fresh insight rather than repeating the same angle.

---

## Outreach Engine

**Personalisation layers (all combined into each email):**
1. Website audit hooks — specific observations about their site
2. Redesign signals — if they're showing redesign intent, it's referenced naturally
3. Value assets — the top unused structured insight for this touch
4. Offer match — the ROI narrative and urgency trigger
5. ICP signals — pain tags, buying signal tags, growth signals, industry context

**Quality gate:** Every generated email is scored 1-5 internally. If it scores < 3, it is automatically regenerated once before saving.

**Send providers:**
- Instantly.ai (recommended for scale) — uses campaign API
- SMTP (fallback) — works with Gmail App Password, Zoho, or any SMTP relay

**Rate limiting:**
- `DAILY_OUTREACH_LIMIT` — hard cap per day (default: 50)
- `MIN_HOURS_BETWEEN_TOUCHES` — minimum gap between touches (default: 72h)
- `MAX_SEQUENCE_TOUCHES` — total touches before marking cold (default: 4)

**Human approval mode:** Set `HUMAN_APPROVAL_REQUIRED=true` to queue all emails for review before sending. Approve with `python main.py approve <lead_id>`.

---

## All Commands

```bash
# System
python main.py guide                                    # Full system guide (this document in terminal form)
python main.py run                                      # Start fully autonomous system
python main.py run --no-dashboard                       # Run without live dashboard (server/headless mode)
python main.py run --poll-interval 5                    # Set worker poll interval in seconds
python main.py run-campaigns                            # Run 10 pre-configured outbound campaigns
python main.py demo --leads 5                           # End-to-end demo (minimal APIs required)

# Sourcing
python main.py campaign                                 # Launch campaign with defaults
python main.py campaign --industry dental --location Glasgow --leads 20
python main.py inbound                                  # Process a test inbound enquiry
python main.py inbound --name 'Jane Smith' --email jane@co.uk --company 'Acme Ltd'

# Viewing
python main.py pipeline                                 # Pipeline counts + review queue + 7-day stats
python main.py leads                                    # List all leads
python main.py leads --stage qualified --limit 50       # Filter by stage
python main.py lead-detail <lead_id>                    # Full profile: scores, audit, assets, history
python main.py assets <lead_id>                         # Value assets for a specific lead

# Outreach actions
python main.py approve <lead_id>                        # Approve a lead for outreach
python main.py simulate-reply <lead_id>                 # Simulate a positive prospect reply
python main.py simulate-reply <lead_id> --reply 'Not interested thanks'
python main.py test-send <lead_id>                      # Dry-run email send infrastructure

# Reporting
python main.py report                                   # Full analytics report
python main.py digest                                   # Daily pipeline digest
python main.py status                                   # Live system health snapshot

# Other
python main.py flow                                     # Example lead flow walkthrough
```

---

## Workflow Recipes

### 1. Fully autonomous — fire and forget
```bash
python main.py run
# The system sources, enriches, audits, scores, and emails automatically.
# Dashboard shows live pipeline. Ctrl+C to stop.
```

### 2. Batch outbound push (10 campaigns, stops at 50 emails)
```bash
python main.py run-campaigns
# Covers: solicitors/Liverpool, dental/Glasgow, estate agents/London,
# solicitors/Edinburgh, dental/Belfast, solicitors/Cardiff, dental/Bristol,
# estate agents/Manchester, solicitors/Dublin, dental/Birmingham
```

### 3. Target a specific niche
```bash
python main.py campaign --industry 'mortgage brokers' --location 'Manchester' --leads 30
python main.py leads --stage qualified   # Check who scored well
```

### 4. Process an inbound website enquiry
```bash
python main.py inbound \
  --name 'Tom Hughes' \
  --email tom@example.co.uk \
  --company 'Hughes Legal' \
  --message 'Looking for a website redesign quote'

python main.py lead-detail <lead_id>   # Inspect the generated profile
python main.py approve <lead_id>       # Send (if HUMAN_APPROVAL_REQUIRED=true)
```

### 5. Review pipeline before approving outreach
```bash
python main.py pipeline                # See review queue
python main.py lead-detail <lead_id>   # Inspect a specific lead
python main.py assets <lead_id>        # See what insights were generated
python main.py approve <lead_id>       # Send it
```

### 6. Simulate a reply-to-booking flow
```bash
python main.py simulate-reply <lead_id> --reply 'Yes happy to chat this week'
# FollowUpAgent classifies as positive -> AppointmentSetterAgent books call
python main.py pipeline                # Confirm lead moved to meeting_booked
```

### 7. Monitor performance
```bash
python main.py status    # Live health + alerts
python main.py report    # Full analytics report
python main.py digest    # Same as the midnight digest cron
```

### 8. Run headless on a server
```bash
PYTHONIOENCODING=utf-8 python main.py run --no-dashboard --poll-interval 5

# Or as a single-shot batch:
PYTHONIOENCODING=utf-8 python run_campaigns.py
```

---

## Requirements & Installation

### System Requirements
- Python 3.11 or 3.12
- Windows, macOS, or Linux
- Internet access (for enrichment APIs and email sending)

### Install

```bash
git clone https://github.com/YOUR_USERNAME/centflow-sales-ai.git
cd centflow-sales-ai

# Create and activate virtual environment
python -m venv venv

# Windows:
venv\Scripts\activate
# macOS/Linux:
source venv/bin/activate

pip install -r requirements.txt
```

### Configure

```bash
cp .env.example .env
# Open .env and fill in the values below
```

| Variable | Required | Description |
|---|:---:|---|
| `ANTHROPIC_API_KEY` | **Yes** | Claude API key — all AI agents use this |
| `SMTP_HOST` + `SMTP_USER` + `SMTP_PASSWORD` | One of these two | Email sending via SMTP |
| `INSTANTLY_API_KEY` + `INSTANTLY_CAMPAIGN_ID` | One of these two | Email sending via Instantly.ai |
| `APOLLO_API_KEY` | Optional | Contact email enrichment |
| `HUNTER_API_KEY` | Optional | Contact email enrichment (fallback) |
| `CLEARBIT_API_KEY` | Optional | Company enrichment |
| `PAGESPEED_API_KEY` | Optional | Google PageSpeed API (works without key, rate limited) |
| `CALENDLY_API_KEY` + `CALENDLY_LINK` | Optional | Automated appointment booking |
| `SLACK_BOT_TOKEN` + `SLACK_REVIEW_CHANNEL` | Optional | Human review notifications via Slack |

### First Run

```bash
# Demo mode — only ANTHROPIC_API_KEY needed
python main.py demo --leads 3

# Check what was generated
python main.py pipeline
python main.py leads
```

---

## Configuration Reference

All settings live in `config/settings.py` and are loaded from `.env`.

| Setting | Default | Description |
|---|---|---|
| `HUMAN_APPROVAL_REQUIRED` | `true` | Require manual approval before sending emails |
| `DAILY_OUTREACH_LIMIT` | `50` | Max emails sent per day |
| `MAX_SEQUENCE_TOUCHES` | `4` | Follow-up touches before marking cold |
| `MIN_HOURS_BETWEEN_TOUCHES` | `72` | Minimum hours between touches for the same lead |
| `CLAUDE_MODEL` | `claude-sonnet-4-6` | Claude model used by all agents |
| `DATABASE_PATH` | `./data/centflow.db` | SQLite database path |
| `WEBHOOK_PORT` | `8765` | Port for inbound webhook server (reply tracking) |
| `LOG_LEVEL` | `INFO` | Logging verbosity (DEBUG / INFO / WARNING) |
| `SCRAPE_DELAY_SECONDS` | `2` | Delay between web scraping requests (be polite) |

---

## Project Structure

```
centflow-sales-ai/
├── main.py                              # CLI entry point (Typer + Rich)
├── run_campaigns.py                     # Batch campaign runner (10 campaigns -> 50 emails)
├── requirements.txt                     # Python dependencies
├── .env.example                         # Environment variable template
│
├── agents/                              # All 17 agents
│   ├── orchestrator_agent.py            # Pipeline routing and stage transitions
│   ├── lead_sourcing_agent.py           # Prospect discovery
│   ├── lead_enrichment_agent.py         # Data enrichment (email, LinkedIn, company)
│   ├── website_audit_agent.py           # Website analysis (CTA, SEO, speed, trust)
│   ├── redesign_prediction_agent.py     # Redesign likelihood scoring
│   ├── icp_qualification_agent.py       # 100-point ICP scoring
│   ├── offer_matching_agent.py          # Service + ROI mapping
│   ├── value_asset_generator_agent.py   # Insight asset generation
│   ├── outreach_personalization_agent.py
│   ├── outreach_execution_agent.py
│   ├── follow_up_agent.py
│   ├── appointment_setter_agent.py
│   ├── proposal_support_agent.py
│   ├── crm_manager_agent.py
│   ├── analytics_agent.py
│   ├── sales_learning_agent.py
│   └── pipeline_intelligence_agent.py
│
├── config/
│   ├── settings.py                      # All env-backed settings
│   ├── icp_criteria.py                  # ICP scoring weights, industry tiers, guardrails
│   ├── redesign_signals.py              # Signal definitions + detectors
│   └── value_assets.py                  # Asset types, trigger rules, industry benchmarks
│
├── core/
│   ├── agent_base.py                    # Base class: handle_task, enqueue, call_claude_json
│   ├── worker.py                        # WorkerPool with per-agent concurrency
│   ├── scheduler.py                     # Cron-style timed events
│   ├── system.py                        # CentflowSystem: boots all components
│   ├── guardrails.py                    # DNC, dedup, ICP quality gates
│   ├── monitor.py                       # Health metrics collection
│   ├── dashboard.py                     # Rich live terminal dashboard
│   ├── webhook_server.py                # Inbound reply webhook receiver
│   ├── circuit_breaker.py               # API failure protection
│   └── logger.py                        # Structured logging
│
├── database/
│   ├── models.py                        # Pydantic models: Lead, Company, OutreachMessage, ValueAsset, Task
│   ├── repository.py                    # All database read/write operations
│   └── schema.py                        # SCHEMA_SQL + MIGRATION_V2_SQL (idempotent)
│
├── integrations/
│   ├── scraper.py                       # LeadSourcer: Vibe MCP, Google Maps
│   └── email_sender.py                  # EmailClient: SMTP + Instantly.ai
│
├── prompts/
│   └── prompts.py                       # All Claude system prompts and prompt builders
│
├── examples/
│   └── lead_flow_example.py             # Walkthrough of a lead's journey
│
├── data/
│   └── centflow.db                      # SQLite database (auto-created on first run)
│
└── logs/
    └── centflow.log                     # Rotating log file
```

---

## Notes

- The SQLite database is created automatically on first run at `./data/centflow.db`. No migration commands are needed — all schema changes are applied automatically and idempotently.
- On Windows, prefix commands with `PYTHONIOENCODING=utf-8` if you see Unicode errors in the terminal.
- `HUMAN_APPROVAL_REQUIRED=true` (the default) means no email is ever sent without your approval. Set to `false` for full autonomy.
- The system is safe to restart at any time — all state is persisted in SQLite and tasks will resume from where they left off.
- Leads that are marked DNC (do not contact) are permanently blocked across all send paths.
