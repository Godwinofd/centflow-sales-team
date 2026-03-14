"""
SQLite schema for the Centflow AI Sales System CRM.
All tables created on first run via init_db().
"""

SCHEMA_SQL = """
PRAGMA journal_mode=WAL;
PRAGMA foreign_keys=ON;

-- ─────────────────────────────────────────────
-- DNC LIST (Do Not Contact — global block list)
-- ─────────────────────────────────────────────
CREATE TABLE IF NOT EXISTS dnc_list (
    id          TEXT PRIMARY KEY,
    email       TEXT,
    email_hash  TEXT,
    domain      TEXT,
    domain_hash TEXT,
    reason      TEXT,
    lead_id     TEXT,
    created_at  TEXT NOT NULL
);
CREATE UNIQUE INDEX IF NOT EXISTS idx_dnc_email ON dnc_list(email_hash)
    WHERE email_hash IS NOT NULL;
CREATE UNIQUE INDEX IF NOT EXISTS idx_dnc_domain ON dnc_list(domain_hash)
    WHERE domain_hash IS NOT NULL;

-- ─────────────────────────────────────────────
-- COMPANIES
-- ─────────────────────────────────────────────
CREATE TABLE IF NOT EXISTS companies (
    id                      TEXT PRIMARY KEY,
    name                    TEXT NOT NULL,
    domain                  TEXT UNIQUE,
    industry                TEXT,
    sub_industry            TEXT,
    employee_count          TEXT,
    revenue_estimate        TEXT,
    location                TEXT,
    country                 TEXT,
    tech_stack              TEXT,           -- JSON array
    website_url             TEXT,
    linkedin_url            TEXT,
    founded_year            INTEGER,
    description             TEXT,
    source                  TEXT,           -- apollo/linkedin/inbound/referral/manual
    created_at              TEXT NOT NULL,
    updated_at              TEXT NOT NULL
);

-- ─────────────────────────────────────────────
-- LEADS (Contacts within companies)
-- ─────────────────────────────────────────────
CREATE TABLE IF NOT EXISTS leads (
    id                          TEXT PRIMARY KEY,
    company_id                  TEXT REFERENCES companies(id),

    -- Identity
    first_name                  TEXT,
    last_name                   TEXT,
    full_name                   TEXT,
    title                       TEXT,
    seniority                   TEXT,       -- c_suite/vp/director/manager/individual

    -- Contact
    email                       TEXT UNIQUE,
    email_verified              INTEGER DEFAULT 0,
    linkedin_url                TEXT,
    phone                       TEXT,

    -- Pipeline State
    stage                       TEXT NOT NULL DEFAULT 'lead_found',
    -- Stages: lead_found | lead_enriched | qualified | contacted |
    --         responded | meeting_booked | proposal_sent | closed_won | closed_lost | disqualified

    stage_entered_at            TEXT,
    icp_score                   INTEGER DEFAULT 0,
    icp_tier                    TEXT,       -- tier_1/tier_2/tier_3/disqualified
    recommended_services        TEXT,       -- JSON array
    scoring_rationale           TEXT,
    priority                    TEXT DEFAULT 'medium',  -- high/medium/low

    -- Enrichment
    enrichment_completeness     INTEGER DEFAULT 0,
    enrichment_date             TEXT,
    pain_point_tags             TEXT,       -- JSON array
    buying_signal_tags          TEXT,       -- JSON array
    website_performance_score   INTEGER,
    seo_traffic_estimate        INTEGER,

    -- Outreach Control
    sequence_touch_count        INTEGER DEFAULT 0,
    last_contact_date           TEXT,
    next_contact_date           TEXT,
    next_action_type            TEXT,
    do_not_contact              INTEGER DEFAULT 0,
    unsubscribed_at             TEXT,

    -- System
    source                      TEXT,
    locked_by                   TEXT,       -- agent name holding the lock
    lock_expires_at             TEXT,
    human_review_required       INTEGER DEFAULT 0,
    human_review_reason         TEXT,
    human_approved              INTEGER,    -- NULL=pending, 1=approved, 0=rejected
    owner                       TEXT DEFAULT 'system',

    created_at                  TEXT NOT NULL,
    updated_at                  TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_leads_stage ON leads(stage);
CREATE INDEX IF NOT EXISTS idx_leads_company ON leads(company_id);
CREATE INDEX IF NOT EXISTS idx_leads_next_contact ON leads(next_contact_date);
CREATE INDEX IF NOT EXISTS idx_leads_review ON leads(human_review_required, human_approved);

-- ─────────────────────────────────────────────
-- OUTREACH MESSAGES
-- ─────────────────────────────────────────────
CREATE TABLE IF NOT EXISTS outreach_messages (
    id                  TEXT PRIMARY KEY,
    lead_id             TEXT NOT NULL REFERENCES leads(id),
    touch_number        INTEGER NOT NULL,
    channel             TEXT NOT NULL,      -- email/linkedin/sms
    subject             TEXT,
    body                TEXT NOT NULL,
    sent_at             TEXT,
    status              TEXT DEFAULT 'draft', -- draft/approved/sent/bounced/failed
    opened              INTEGER DEFAULT 0,
    opened_at           TEXT,
    clicked             INTEGER DEFAULT 0,
    clicked_at          TEXT,
    replied             INTEGER DEFAULT 0,
    replied_at          TEXT,
    reply_content       TEXT,
    intent              TEXT,               -- positive/question/objection/not_interested/referral
    agent_generated     TEXT,               -- which agent created this
    created_at          TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_outreach_lead ON outreach_messages(lead_id);
CREATE INDEX IF NOT EXISTS idx_outreach_status ON outreach_messages(status);

-- ─────────────────────────────────────────────
-- CONVERSATIONS (Thread of messages per lead)
-- ─────────────────────────────────────────────
CREATE TABLE IF NOT EXISTS conversations (
    id              TEXT PRIMARY KEY,
    lead_id         TEXT NOT NULL REFERENCES leads(id),
    channel         TEXT NOT NULL,
    direction       TEXT NOT NULL,  -- outbound/inbound
    content         TEXT NOT NULL,
    subject         TEXT,
    timestamp       TEXT NOT NULL,
    metadata        TEXT            -- JSON: open_tracking, click_tracking, etc.
);

CREATE INDEX IF NOT EXISTS idx_conv_lead ON conversations(lead_id);

-- ─────────────────────────────────────────────
-- MEETINGS
-- ─────────────────────────────────────────────
CREATE TABLE IF NOT EXISTS meetings (
    id                  TEXT PRIMARY KEY,
    lead_id             TEXT NOT NULL REFERENCES leads(id),
    scheduled_at        TEXT,
    duration_minutes    INTEGER DEFAULT 30,
    meeting_type        TEXT DEFAULT 'discovery',   -- discovery/demo/proposal_review
    status              TEXT DEFAULT 'scheduled',   -- scheduled/attended/no_show/cancelled/rescheduled
    meeting_link        TEXT,
    calendar_event_id   TEXT,
    brief_generated     INTEGER DEFAULT 0,
    brief_content       TEXT,
    outcome             TEXT,                       -- interested/not_fit/follow_up/proposal_requested
    notes               TEXT,
    created_at          TEXT NOT NULL,
    updated_at          TEXT NOT NULL
);

-- ─────────────────────────────────────────────
-- PROPOSALS
-- ─────────────────────────────────────────────
CREATE TABLE IF NOT EXISTS proposals (
    id              TEXT PRIMARY KEY,
    lead_id         TEXT NOT NULL REFERENCES leads(id),
    meeting_id      TEXT REFERENCES meetings(id),
    version         INTEGER DEFAULT 1,
    services        TEXT,           -- JSON array
    total_value     REAL,
    currency        TEXT DEFAULT 'GBP',
    status          TEXT DEFAULT 'draft',   -- draft/sent/viewed/accepted/rejected/negotiating
    doc_url         TEXT,
    sent_at         TEXT,
    viewed_at       TEXT,
    created_at      TEXT NOT NULL,
    updated_at      TEXT NOT NULL
);

-- ─────────────────────────────────────────────
-- NOTES
-- ─────────────────────────────────────────────
CREATE TABLE IF NOT EXISTS notes (
    id          TEXT PRIMARY KEY,
    lead_id     TEXT NOT NULL REFERENCES leads(id),
    author      TEXT NOT NULL,  -- agent name or human name
    content     TEXT NOT NULL,
    note_type   TEXT DEFAULT 'general',  -- general/call/meeting/enrichment/scoring
    created_at  TEXT NOT NULL
);

-- ─────────────────────────────────────────────
-- EVENTS (Audit log of all agent actions)
-- ─────────────────────────────────────────────
CREATE TABLE IF NOT EXISTS events (
    id          TEXT PRIMARY KEY,
    event_type  TEXT NOT NULL,
    agent       TEXT,
    lead_id     TEXT,
    payload     TEXT,           -- JSON
    status      TEXT DEFAULT 'processed',
    created_at  TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_events_lead ON events(lead_id);
CREATE INDEX IF NOT EXISTS idx_events_type ON events(event_type);
CREATE INDEX IF NOT EXISTS idx_events_created ON events(created_at);

-- ─────────────────────────────────────────────
-- TASK QUEUE
-- ─────────────────────────────────────────────
CREATE TABLE IF NOT EXISTS task_queue (
    id              TEXT PRIMARY KEY,
    task_type       TEXT NOT NULL,
    agent_target    TEXT NOT NULL,
    lead_id         TEXT,
    payload         TEXT,           -- JSON
    priority        INTEGER DEFAULT 5,  -- 1=highest, 10=lowest
    status          TEXT DEFAULT 'pending', -- pending/processing/completed/failed/cancelled
    attempts        INTEGER DEFAULT 0,
    max_attempts    INTEGER DEFAULT 3,
    scheduled_for   TEXT,           -- NULL = immediate
    claimed_at      TEXT,
    claimed_by      TEXT,
    completed_at    TEXT,
    error           TEXT,
    created_at      TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_queue_status ON task_queue(status, scheduled_for);
CREATE INDEX IF NOT EXISTS idx_queue_agent ON task_queue(agent_target, status);

-- ─────────────────────────────────────────────
-- CAMPAIGNS (Outbound campaign tracking)
-- ─────────────────────────────────────────────
CREATE TABLE IF NOT EXISTS campaigns (
    id              TEXT PRIMARY KEY,
    name            TEXT NOT NULL,
    description     TEXT,
    target_industry TEXT,
    target_location TEXT,
    target_size     TEXT,
    service_focus   TEXT,
    status          TEXT DEFAULT 'active', -- active/paused/completed
    leads_target    INTEGER DEFAULT 50,
    leads_added     INTEGER DEFAULT 0,
    created_at      TEXT NOT NULL,
    updated_at      TEXT NOT NULL
);

-- ─────────────────────────────────────────────
-- WEBSITE AUDITS
-- ─────────────────────────────────────────────
CREATE TABLE IF NOT EXISTS website_audits (
    id                      TEXT PRIMARY KEY,
    company_id              TEXT REFERENCES companies(id),
    domain                  TEXT NOT NULL,
    audit_version           INTEGER DEFAULT 1,

    -- Scores (0-100)
    quality_score           INTEGER,    -- overall site quality
    opportunity_score       INTEGER,    -- how much Centflow can help

    -- First impression
    first_impression        TEXT,       -- strong/moderate/weak/very_weak
    value_prop_clarity      TEXT,       -- clear/vague/missing
    cta_quality             TEXT,       -- strong/weak/missing
    design_assessment       TEXT,       -- modern/dated/unprofessional

    -- Technical
    has_ssl                 INTEGER DEFAULT 0,
    mobile_score            INTEGER,    -- 0-100
    page_speed_signal       TEXT,       -- fast/average/slow/very_slow
    cms_detected            TEXT,

    -- Conversion
    has_lead_capture        INTEGER DEFAULT 0,
    lead_capture_type       TEXT,       -- form/chat/phone/none
    trust_signals           TEXT,       -- JSON array of present signals
    missing_trust_signals   TEXT,       -- JSON array of absent signals

    -- SEO
    has_meta_description    INTEGER DEFAULT 0,
    has_structured_data     INTEGER DEFAULT 0,
    has_google_analytics    INTEGER DEFAULT 0,
    seo_signal              TEXT,       -- strong/weak/very_weak/none

    -- Findings
    priority_issues         TEXT,       -- JSON array: [{issue, severity, service_angle}]
    ux_friction_points      TEXT,       -- JSON array of friction points
    outreach_hooks          TEXT,       -- JSON array of 1-liners for email
    service_angles          TEXT,       -- JSON array: website_redesign/seo_retainer/cro/etc
    follow_up_angles        TEXT,       -- JSON array of follow-up angles

    -- Narrative
    summary                 TEXT,       -- 2-3 sentence human-readable summary
    opportunity_narrative   TEXT,       -- what Centflow would pitch
    recommended_cta         TEXT,       -- suggested CTA for outreach email

    -- Metadata
    status                  TEXT DEFAULT 'complete', -- complete/failed/partial
    failure_reason          TEXT,
    data_confidence         TEXT DEFAULT 'medium',   -- high/medium/low
    scraped_url             TEXT,
    created_at              TEXT NOT NULL,
    refreshed_at            TEXT
);

CREATE INDEX IF NOT EXISTS idx_audits_domain    ON website_audits(domain);
CREATE INDEX IF NOT EXISTS idx_audits_company   ON website_audits(company_id);
CREATE INDEX IF NOT EXISTS idx_audits_created   ON website_audits(created_at);

-- ─────────────────────────────────────────────
-- ANALYTICS SNAPSHOTS
-- ─────────────────────────────────────────────
-- ─────────────────────────────────────────────
-- SEGMENT PERFORMANCE (industry × service × outcome)
-- ─────────────────────────────────────────────
CREATE TABLE IF NOT EXISTS segment_performance (
    id                      TEXT PRIMARY KEY,
    segment_key             TEXT NOT NULL UNIQUE,   -- e.g. "dental:seo_retainer:uk"
    industry                TEXT NOT NULL,
    service                 TEXT NOT NULL,
    country                 TEXT DEFAULT 'UK',
    emails_sent             INTEGER DEFAULT 0,
    emails_opened           INTEGER DEFAULT 0,
    replies_received        INTEGER DEFAULT 0,
    meetings_booked         INTEGER DEFAULT 0,
    proposals_sent          INTEGER DEFAULT 0,
    closed_won              INTEGER DEFAULT 0,
    avg_icp_score           REAL,
    avg_days_to_reply       REAL,
    best_subject_patterns   TEXT,   -- JSON array of subject line patterns with high open/reply
    best_angle_patterns     TEXT,   -- JSON array of outreach angles that got replies
    top_pain_tags           TEXT,   -- JSON array
    last_updated            TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_segment_key ON segment_performance(segment_key);

-- ─────────────────────────────────────────────
-- MESSAGE OUTCOMES (per-message performance tracking)
-- ─────────────────────────────────────────────
CREATE TABLE IF NOT EXISTS message_outcomes (
    id              TEXT PRIMARY KEY,
    message_id      TEXT NOT NULL REFERENCES outreach_messages(id),
    lead_id         TEXT NOT NULL,
    service_angle   TEXT,           -- which service was pitched
    industry        TEXT,
    touch_number    INTEGER,
    subject_len     INTEGER,        -- length of subject for analysis
    body_len        INTEGER,
    opened          INTEGER DEFAULT 0,
    replied         INTEGER DEFAULT 0,
    reply_intent    TEXT,           -- positive/question/objection/not_interested
    days_to_open    REAL,
    days_to_reply   REAL,
    created_at      TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_msgout_lead ON message_outcomes(lead_id);
CREATE INDEX IF NOT EXISTS idx_msgout_angle ON message_outcomes(service_angle, industry);

-- ─────────────────────────────────────────────
-- MEETING OUTCOMES (learning from sales calls)
-- ─────────────────────────────────────────────
CREATE TABLE IF NOT EXISTS meeting_outcomes (
    id              TEXT PRIMARY KEY,
    meeting_id      TEXT NOT NULL REFERENCES meetings(id),
    lead_id         TEXT NOT NULL,
    industry        TEXT,
    services_pitched TEXT,          -- JSON array
    outcome         TEXT,           -- interested/not_fit/follow_up/proposal_requested/closed_won/closed_lost
    lost_reason     TEXT,           -- price/timing/competitor/wrong_fit/no_budget/not_decision_maker
    won_value       REAL,
    won_services    TEXT,           -- JSON array
    notes           TEXT,
    created_at      TEXT NOT NULL
);

-- ─────────────────────────────────────────────
-- REACTIVATION LOG
-- ─────────────────────────────────────────────
CREATE TABLE IF NOT EXISTS reactivation_log (
    id                  TEXT PRIMARY KEY,
    lead_id             TEXT NOT NULL,
    reactivation_reason TEXT,
    previous_stage      TEXT,
    new_stage           TEXT,
    days_dormant        INTEGER,
    outcome             TEXT,       -- responded/no_response/unsubscribed
    created_at          TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_reactivation_lead ON reactivation_log(lead_id);

-- ─────────────────────────────────────────────
-- OBJECTION LIBRARY
-- ─────────────────────────────────────────────
CREATE TABLE IF NOT EXISTS objection_library (
    id                  TEXT PRIMARY KEY,
    objection_type      TEXT NOT NULL,  -- timing/budget/competitor/in_house/not_interested/happy_with_current
    objection_pattern   TEXT NOT NULL,  -- key phrases that trigger this objection type
    response_template   TEXT NOT NULL,  -- proven response
    industries          TEXT,           -- JSON array: which industries this works for (NULL = all)
    usage_count         INTEGER DEFAULT 0,
    success_count       INTEGER DEFAULT 0,  -- led to positive outcome after
    created_at          TEXT NOT NULL,
    updated_at          TEXT NOT NULL
);

-- ─────────────────────────────────────────────
-- OFFER MATCHES (service package recommendations per lead)
-- ─────────────────────────────────────────────
CREATE TABLE IF NOT EXISTS offer_matches (
    id                  TEXT PRIMARY KEY,
    lead_id             TEXT NOT NULL REFERENCES leads(id),
    primary_service     TEXT NOT NULL,
    supporting_services TEXT,           -- JSON array
    pitch_angle         TEXT,           -- the core angle for this offer
    price_anchor        TEXT,           -- suggested price framing
    roi_narrative       TEXT,           -- how to frame the ROI for this lead
    urgency_trigger     TEXT,           -- why they need this now
    confidence          INTEGER DEFAULT 0,   -- 0-100
    created_at          TEXT NOT NULL
);

CREATE UNIQUE INDEX IF NOT EXISTS idx_offer_lead ON offer_matches(lead_id);

-- ─────────────────────────────────────────────
-- PIPELINE HEALTH SNAPSHOTS (daily intelligence)
-- ─────────────────────────────────────────────
CREATE TABLE IF NOT EXISTS pipeline_health (
    id                  TEXT PRIMARY KEY,
    snapshot_date       TEXT NOT NULL,
    health_score        INTEGER,            -- 0-100
    bottleneck_stage    TEXT,
    stale_count         INTEGER DEFAULT 0,
    high_intent_count   INTEGER DEFAULT 0,
    at_risk_count       INTEGER DEFAULT 0,
    recommended_actions TEXT,               -- JSON array
    insights            TEXT,               -- JSON array
    created_at          TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_pipeline_health_date ON pipeline_health(snapshot_date);

CREATE TABLE IF NOT EXISTS analytics_snapshots (
    id                      TEXT PRIMARY KEY,
    snapshot_date           TEXT NOT NULL,
    total_leads             INTEGER DEFAULT 0,
    stage_breakdown         TEXT,   -- JSON
    emails_sent_today       INTEGER DEFAULT 0,
    replies_received_today  INTEGER DEFAULT 0,
    meetings_booked_today   INTEGER DEFAULT 0,
    open_rate_7d            REAL,
    reply_rate_7d           REAL,
    meeting_rate_7d         REAL,
    pipeline_value          REAL,
    created_at              TEXT NOT NULL
);

-- ─────────────────────────────────────────────
-- VALUE ASSETS (structured, reusable insight library per lead)
-- ─────────────────────────────────────────────
CREATE TABLE IF NOT EXISTS value_assets (
    id                  TEXT PRIMARY KEY,
    lead_id             TEXT NOT NULL REFERENCES leads(id),

    asset_type          TEXT NOT NULL,  -- conversion_snapshot/messaging_improvement/seo_quick_win/
                                        --   ux_friction_point/lead_gen_opportunity/trust_gap/competitor_insight
    headline            TEXT NOT NULL,  -- Short title: what the issue is
    observation         TEXT NOT NULL,  -- Specific, evidence-based observation about their situation
    improvement         TEXT NOT NULL,  -- Concrete recommendation for what to fix/do
    service_angle       TEXT,           -- Which Centflow service solves this
    impact_estimate     TEXT,           -- high/medium/low business impact if fixed

    evidence_source     TEXT,           -- website_audit/icp/offer_match/redesign_prediction/industry_benchmark
    industry_context    TEXT,           -- Industry-specific context used to generate this asset

    used_in_outreach    INTEGER DEFAULT 0,   -- flagged when used in touch #1
    used_in_followup    INTEGER DEFAULT 0,   -- flagged when used in follow-up touches
    used_in_proposal    INTEGER DEFAULT 0,   -- flagged when used in proposal brief

    created_at          TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_value_assets_lead     ON value_assets(lead_id);
CREATE INDEX IF NOT EXISTS idx_value_assets_type     ON value_assets(asset_type);
CREATE INDEX IF NOT EXISTS idx_value_assets_unused   ON value_assets(lead_id, used_in_outreach);
"""

# V2 migration — adds new columns to existing tables (safe to run on existing DBs)
MIGRATION_V2_SQL = [
    # V2.0 — pipeline intelligence columns
    "ALTER TABLE leads ADD COLUMN reactivation_count INTEGER DEFAULT 0",
    "ALTER TABLE leads ADD COLUMN last_reactivation_at TEXT",
    "ALTER TABLE leads ADD COLUMN channel_preference TEXT DEFAULT 'email'",
    "ALTER TABLE leads ADD COLUMN highest_intent_signal TEXT",
    "ALTER TABLE leads ADD COLUMN offer_match_id TEXT",
    "ALTER TABLE leads ADD COLUMN meeting_prep_generated INTEGER DEFAULT 0",
    "ALTER TABLE leads ADD COLUMN proposal_value_estimate REAL",
    "ALTER TABLE leads ADD COLUMN segment_key TEXT",
    # V2.1 — ICP v2 scoring columns
    "ALTER TABLE leads ADD COLUMN website_quality_score INTEGER",
    "ALTER TABLE leads ADD COLUMN digital_maturity_score INTEGER",
    "ALTER TABLE leads ADD COLUMN growth_signals TEXT",
    "ALTER TABLE leads ADD COLUMN opportunity_score INTEGER",
    # V2.2 — Redesign Prediction Engine
    "ALTER TABLE leads ADD COLUMN redesign_likelihood_score INTEGER",
    "ALTER TABLE leads ADD COLUMN redesign_signals_detected TEXT",
    "ALTER TABLE leads ADD COLUMN redesign_prediction_at TEXT",
    "ALTER TABLE leads ADD COLUMN redesign_time_horizon TEXT",
]
