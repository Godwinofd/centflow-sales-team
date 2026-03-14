"""
Centflow Ideal Customer Profile (ICP) configuration — v2.

Centflow is a Growth Infrastructure Agency based in Dublin, serving UK and Ireland.
Services: Web Design & Development, SEO, Paid Media (Meta/Google Ads), AI Automation, Growth Retainers.

V2 changes:
- Industries segmented into Tier A / B / C priority bands
- Website Quality Score (from audit agent) as weighted scoring input
- Digital Maturity Score (analytics/ads/CRM stack presence) added
- Growth Signals (hiring, new locations, funding, leadership changes) added
- Scoring weights refactored to 100 total
- Qualification thresholds tightened
- New guardrail rules: block high-quality sites, high digital maturity, zero signals
"""

# ─────────────────────────────────────────────────────────────────
# INDUSTRY PRIORITY TIERS
# Tier A = highest conversion likelihood (proven Centflow buyers)
# Tier B = solid fit, slightly longer sales cycle
# Tier C = possible fit but lower conversion, lower priority
# ─────────────────────────────────────────────────────────────────
INDUSTRY_TIERS = {
    "tier_a": [
        "dental", "dentist", "dental practice",
        "estate agents", "estate agency", "letting agents", "property management",
        "legal", "solicitors", "law firm", "conveyancing",
        "aesthetics", "aesthetic clinic", "cosmetic clinic", "skin clinic",
        "mortgage brokers", "mortgage advisors", "financial advisors",
        "accountancy", "accountants", "chartered accountants",
        "recruitment", "staffing", "recruitment agency",
        "home services", "plumbing", "electrical", "roofing", "hvac",
        "insurance", "insurance broker",
    ],
    "tier_b": [
        "healthcare", "private clinic", "medical", "gp",
        "physiotherapy", "physio", "osteopathy", "chiropractic",
        "fitness", "gym", "personal trainer", "crossfit",
        "construction", "builder", "contractor", "civil engineering",
        "financial services", "wealth management", "investment",
        "coaching", "business coach", "life coach", "executive coach",
        "it services", "managed services", "it support", "saas",
        "cleaning", "commercial cleaning", "facilities management",
        "trades", "tradesperson", "joinery", "landscaping",
    ],
    "tier_c": [
        "education", "training provider", "tutoring",
        "events", "event management", "hospitality",
        "engineering", "manufacturing",
        "marketing agency", "pr agency", "creative agency",
        "consulting", "management consulting",
    ],
}

# Score multipliers per tier (applied to industry_fit component)
INDUSTRY_TIER_SCORES = {
    "tier_a": 15,   # Full points
    "tier_b": 10,
    "tier_c": 5,
    "unknown": 7,   # Not classified — give partial credit for service businesses
}

# ─────────────────────────────────────────────────────────────────
# FULL ICP CRITERIA
# ─────────────────────────────────────────────────────────────────
ICP_CRITERIA = {
    "company": {
        "target_industries": list(
            INDUSTRY_TIERS["tier_a"] + INDUSTRY_TIERS["tier_b"] + INDUSTRY_TIERS["tier_c"]
        ),
        "disqualified_industries": [
            "government", "public sector", "non-profit", "charity",
            "competitor agencies", "military", "utilities", "large enterprise"
        ],
        "revenue_range": {
            "min_gbp": 150_000,
            "ideal_min_gbp": 400_000,
            "ideal_max_gbp": 15_000_000,
            "max_gbp": 50_000_000
        },
        "employee_range": {
            "min": 2,
            "ideal_min": 5,
            "ideal_max": 150,
            "max": 500
        },
        "locations_preferred": [
            "UK", "United Kingdom", "England", "London", "Ireland", "Dublin",
            "Scotland", "Wales", "Northern Ireland"
        ],
        "locations_accepted": ["US", "Canada", "Australia", "New Zealand"]
    },

    # ── PAIN SIGNALS ─────────────────────────────────────────────
    # Each confirmed signal contributes toward the 25-point pain_signals score
    "pain_signals": {
        "website_age_years_threshold": 3,
        "poor_pagespeed_score": 55,
        "low_seo_traffic_threshold": 500,
        "no_attribution_tracking": True,    # ERR_01: untracked ad spend
        "manual_follow_up": True,           # ERR_02: leads going cold
        "low_conversion_rate": True,        # ERR_03: traffic without conversion
        "no_analytics": True,
        "growth_plateau": True,             # ERR_04: growth ceiling
    },

    # ── BUYING SIGNALS ───────────────────────────────────────────
    "buying_signals": [
        "actively_running_ads",
        "recently_funded",
        "hiring_marketing",
        "hiring_digital",
        "hiring_sales",
        "launched_new_service",
        "rebranding",
        "new_market_entry",
        "franchise_expansion",
        "active_on_linkedin",
        "poor_google_reviews_response",
        "recently_relocated",
        "new_location_opened",
    ],

    # ── GROWTH SIGNALS (stronger intent indicators) ───────────────
    "growth_signals": {
        "definitions": [
            "hiring_marketing_or_sales",    # Actively growing revenue function
            "new_location_or_expansion",    # Physical growth signal
            "recently_funded_or_investment",
            "leadership_change",            # New CEO/MD/founder = fresh mandate
            "rebranding_in_progress",
            "franchise_expansion",
            "new_service_line_launched",
            "industry_award_or_press_feature",
        ],
        # Each confirmed growth signal adds points to the growth_signals score
        "points_each": 2,
        "max_points": 10,
    },

    # ── DISQUALIFIERS ─────────────────────────────────────────────
    "disqualifiers": [
        "working_with_large_agency",
        "revenue_below_minimum",
        "government_entity",
        "competitor",
        "do_not_contact",
        "enterprise_in_house_team",
    ],
}

# ─────────────────────────────────────────────────────────────────
# SCORING WEIGHTS — must total 100
# V2 model emphasises pain signals and audit quality over raw revenue
# ─────────────────────────────────────────────────────────────────
ICP_SCORING_WEIGHTS = {
    "pain_signals":         25,   # Strongest signal — pain fit drives Centflow's value
    "website_audit_score":  20,   # Quality of existing digital presence (from audit agent)
    "industry_tier":        15,   # Tier A/B/C conversion likelihood
    "revenue_fit":          15,   # Revenue band fit
    "growth_signals":       10,   # Active expansion signals
    "digital_maturity_gap":  5,   # Low tech maturity = higher need for Centflow's services
    "decision_maker":        5,   # Title/seniority access
    "geographic_fit":        5,   # UK/Ireland premium
}

# ─────────────────────────────────────────────────────────────────
# WEBSITE QUALITY SCORE THRESHOLDS
# Sourced from audit agent (website_audits.quality_score, 0–100)
# ─────────────────────────────────────────────────────────────────
WEBSITE_QUALITY_THRESHOLDS = {
    "high_quality_block":   80,   # Guardrail: already great site → low need, skip
    "good":                 65,   # Decent site — Centflow can still improve conversion/SEO
    "moderate":             45,   # Needs work — strong pitch opportunity
    "poor":                 25,   # Weak site — high urgency pitch
    "very_poor":             0,   # Terrible site — lead with web design
}

# Website audit score contribution to ICP (maps quality_score → audit component points out of 20)
# Low quality = HIGH opportunity for Centflow → high score contribution
def website_audit_score_to_points(quality_score: int) -> int:
    if quality_score is None:
        return 10  # No audit data — give neutral/partial credit
    if quality_score <= 25:
        return 20  # Very poor site = maximum opportunity
    if quality_score <= 45:
        return 17
    if quality_score <= 65:
        return 13
    if quality_score <= 80:
        return 8   # Decent site — less opportunity
    return 0       # High-quality site — not a fit (guardrail catches this)


# ─────────────────────────────────────────────────────────────────
# DIGITAL MATURITY SCORE THRESHOLDS
# Estimated from: analytics stack, CRM signals, paid ads presence,
# marketing tool stack, SEO tools, automation tools
# ─────────────────────────────────────────────────────────────────
DIGITAL_MATURITY_THRESHOLDS = {
    "high_maturity_block": 80,    # Guardrail: strong in-house team/tools → skip
    "sophisticated":       65,    # Has most tools — niche improvements only
    "developing":          45,    # Partial stack — medium opportunity
    "emerging":            25,    # Basic setup — high opportunity
    "none":                 0,    # No digital presence — maximum opportunity
}

# Low digital maturity = bigger gap = more value Centflow can deliver
def digital_maturity_to_gap_points(maturity_score: int) -> int:
    if maturity_score is None:
        return 3   # Unknown — give partial credit
    if maturity_score <= 25:
        return 5   # Maximum gap
    if maturity_score <= 45:
        return 4
    if maturity_score <= 65:
        return 2
    if maturity_score <= 80:
        return 1
    return 0       # Highly mature — no gap (guardrail catches this)


# ─────────────────────────────────────────────────────────────────
# TIER THRESHOLDS (v2)
# ─────────────────────────────────────────────────────────────────
ICP_TIERS = {
    "tier_1": {
        "min_score": 72,
        "auto_approve_outreach": True,
        "description": "Highly qualified — auto-send, high priority"
    },
    "tier_2": {
        "min_score": 50,
        "auto_approve_outreach": True,    # v2: auto-approve all tiers (no human gate)
        "description": "Qualified — auto-send, standard priority"
    },
    "tier_3": {
        "min_score": 32,
        "auto_approve_outreach": True,    # v2: run fully autonomous
        "description": "Marginal fit — auto-send but lower priority"
    },
    "disqualified": {
        "min_score": 0,
        "auto_approve_outreach": False,
        "description": "Does not meet ICP — do not contact"
    }
}


def classify_icp_tier(score: int) -> str:
    """Return ICP tier string for a given score."""
    if score >= ICP_TIERS["tier_1"]["min_score"]:
        return "tier_1"
    if score >= ICP_TIERS["tier_2"]["min_score"]:
        return "tier_2"
    if score >= ICP_TIERS["tier_3"]["min_score"]:
        return "tier_3"
    return "disqualified"


# ─────────────────────────────────────────────────────────────────
# ICP GUARDRAIL RULES (post-scoring blocks)
# These are checked by the GuardrailsEngine after audit data is available
# ─────────────────────────────────────────────────────────────────
ICP_GUARDRAIL_RULES = {
    # Block contacts where website is already excellent — Centflow has no clear pitch
    "block_high_quality_website": {
        "enabled": True,
        "quality_score_threshold": WEBSITE_QUALITY_THRESHOLDS["high_quality_block"],
        "description": "Website quality ≥ 80 — strong existing site, low service need",
        "override_if": "growth_signals >= 2",   # exception: high growth signal overrides
    },
    # Block contacts with a sophisticated digital stack — they have an in-house team
    "block_high_digital_maturity": {
        "enabled": True,
        "maturity_score_threshold": DIGITAL_MATURITY_THRESHOLDS["high_maturity_block"],
        "description": "Digital maturity ≥ 80 — likely in-house capability, low ROI",
        "override_if": "icp_score >= 80",       # exception: exceptional ICP fit overrides
    },
    # Block contacts with zero buying signals AND zero pain signals — no hook
    "block_zero_signals": {
        "enabled": True,
        "description": "No buying signals AND no pain signals detected — nothing to anchor outreach on",
    },
}


# ─────────────────────────────────────────────────────────────────
# SERVICE FIT MAP (unchanged from v1 — still valid)
# ─────────────────────────────────────────────────────────────────
SERVICE_FIT_MAP = {
    "website_design": [
        "old_website", "bad_performance", "poor_ux", "low_conversion",
        "traffic_not_converting", "outdated_design", "no_mobile_optimisation"
    ],
    "seo_retainer": [
        "no_seo", "low_traffic", "poor_rankings", "seo_opportunity",
        "poor_seo_basics", "no_content_strategy", "no_organic_growth"
    ],
    "paid_media": [
        "untracked_ad_spend", "no_attribution", "wasted_ad_budget",
        "running_ads_no_roi", "high_cost_per_lead"
    ],
    "ai_automation": [
        "leads_going_cold", "manual_follow_up", "slow_response_time",
        "no_lead_nurture", "missing_enquiries", "no_crm"
    ],
    "growth_retainer": [
        "growth_plateau", "scaling_bottleneck", "revenue_ceiling",
        "multiple_service_needs", "established_business_scaling"
    ]
}


# ─────────────────────────────────────────────────────────────────
# CENTFLOW PROFILE (unchanged)
# ─────────────────────────────────────────────────────────────────
CENTFLOW_PROFILE = {
    "company_name": "Centflow",
    "tagline": "Convert Clicks to Capital",
    "positioning": "Growth Infrastructure Agency",
    "services": [
        "Website Design & Development",
        "SEO & Organic Growth",
        "Paid Media (Meta Ads & Google Ads)",
        "AI Automation & Lead Capture",
        "Conversion & Growth Scaling"
    ],
    "key_metrics": {
        "audit_to_deployment": "48 hours",
        "avg_enquiry_roas": "3.5x",
        "enquiry_volume_uplift": "3x within 90 days",
        "attribution_tracking": "100%"
    },
    "target_market": "Service-based businesses in the UK and Ireland",
    "location": "Dublin, Ireland (serving UK & Ireland)",
    "booking_link": "https://calendar.app.google/nxhNSQ1mE7rXg7Lu7",
    "booking_cta": "15-minute discovery call — no pressure, clear next steps",
    "email": "enquiries@centflow-agency.com",
    "website": "centflow-agency.com",
    "google_partner": True,
    "trustpilot_rating": "5.0"
}
