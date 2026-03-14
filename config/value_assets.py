"""
Value Asset Generator — type definitions, trigger rules, and schemas.

A "value asset" is a structured, typed, reusable insight about a prospect's
business that makes outreach more helpful and insight-driven than generic sales copy.

Each asset follows the schema:
  asset_type      — category of insight
  headline        — short title (what the issue is)
  observation     — specific, evidence-based observation about their current situation
  improvement     — concrete recommendation for what to fix/do
  service_angle   — which Centflow service solves this
  impact_estimate — high/medium/low business impact if fixed

Asset types:
  conversion_snapshot   — CTA, lead capture, conversion path
  messaging_improvement — Homepage headline, value prop, clarity
  seo_quick_win         — Meta descriptions, structured data, rankings
  ux_friction_point     — Specific usability problem
  lead_gen_opportunity  — Missing lead magnets, contact options, enquiry capture
  trust_gap             — Missing testimonials, awards, accreditations
  competitor_insight    — What similar businesses in their industry do better

Trigger rules (any one satisfied = run VAG):
  - icp_tier in (tier_1, tier_2)
  - redesign_likelihood_score >= 60
  - opportunity_score >= 65
"""

# ─────────────────────────────────────────────────────────────────
# ASSET TYPE DEFINITIONS
# ─────────────────────────────────────────────────────────────────
ASSET_TYPES = {
    "conversion_snapshot": {
        "description": "CTA positioning, lead capture effectiveness, conversion path analysis",
        "service_angles": ["website_design", "ai_automation"],
        "priority": 1,  # Most commercially valuable to Centflow
    },
    "messaging_improvement": {
        "description": "Homepage headline, value proposition clarity, brand messaging",
        "service_angles": ["website_design"],
        "priority": 2,
    },
    "seo_quick_win": {
        "description": "Specific SEO improvements achievable quickly: meta, structure, titles, schema",
        "service_angles": ["seo_retainer"],
        "priority": 3,
    },
    "ux_friction_point": {
        "description": "Specific usability problem causing visitor drop-off",
        "service_angles": ["website_design"],
        "priority": 4,
    },
    "lead_gen_opportunity": {
        "description": "Missing enquiry capture, lead magnet, or contact mechanism",
        "service_angles": ["ai_automation", "website_design"],
        "priority": 2,
    },
    "trust_gap": {
        "description": "Missing social proof, testimonials, accreditations, or trust signals",
        "service_angles": ["website_design"],
        "priority": 5,
    },
    "competitor_insight": {
        "description": "What well-performing companies in their industry do that they don't",
        "service_angles": ["website_design", "seo_retainer", "paid_media"],
        "priority": 6,
    },
}

# Ranked order to surface assets in outreach (most to least impactful)
ASSET_PRIORITY_ORDER = sorted(ASSET_TYPES.keys(), key=lambda k: ASSET_TYPES[k]["priority"])

# ─────────────────────────────────────────────────────────────────
# TRIGGER RULES
# ─────────────────────────────────────────────────────────────────
VAG_TRIGGER_RULES = {
    "icp_tiers":            ["tier_1", "tier_2"],       # High-quality leads
    "min_redesign_score":   60,                         # High redesign likelihood
    "min_opportunity_score": 65,                        # High Centflow opportunity
}

# Maximum assets generated per lead (prevents overwhelming outreach context)
MAX_ASSETS_PER_LEAD = 5

# Minimum assets to bother generating (below this, not worth the Claude call)
MIN_AUDIT_SIGNALS_REQUIRED = 2   # At least 2 website audit fields must have data

# ─────────────────────────────────────────────────────────────────
# IMPACT SCORING
# Maps audit findings to asset impact levels
# ─────────────────────────────────────────────────────────────────
IMPACT_RULES = {
    "high": [
        "cta_quality == missing",
        "has_lead_capture == False",
        "page_speed_signal == very_slow",
        "first_impression == very_weak",
        "value_prop_clarity == missing",
        "seo_signal == none",
    ],
    "medium": [
        "cta_quality == weak",
        "page_speed_signal == slow",
        "first_impression == weak",
        "value_prop_clarity == vague",
        "seo_signal == very_weak",
        "trust_signals < 2",
    ],
    "low": [
        "has_meta_description == False",
        "has_structured_data == False",
        "design_assessment == dated",
    ],
}

# ─────────────────────────────────────────────────────────────────
# INDUSTRY CONTEXT BENCHMARKS
# What "good" looks like per industry (for competitor_insight assets)
# ─────────────────────────────────────────────────────────────────
INDUSTRY_BENCHMARKS = {
    "dental": {
        "expected_trust_signals": ["before_after_photos", "patient_testimonials", "gdc_registration", "google_reviews"],
        "expected_lead_gen": ["online_booking", "free_consultation_offer", "callback_form"],
        "typical_cms": "wordpress",
        "competitor_note": "Top dental practices use online booking, before/after galleries, and prominently display GDC registration",
    },
    "estate agents": {
        "expected_trust_signals": ["reviews", "sold_properties", "team_photos", "awards"],
        "expected_lead_gen": ["instant_valuation_tool", "property_alert_signup", "callback_form"],
        "typical_cms": "custom",
        "competitor_note": "Leading estate agents have instant valuation tools that generate 3x more leads than contact forms alone",
    },
    "solicitors": {
        "expected_trust_signals": ["sra_accreditation", "client_testimonials", "case_studies", "awards"],
        "expected_lead_gen": ["free_initial_consultation", "callback_within_1_hour_promise", "live_chat"],
        "typical_cms": "wordpress",
        "competitor_note": "Top law firms offer free initial consultation prominently and display SRA accreditation above the fold",
    },
    "aesthetics": {
        "expected_trust_signals": ["before_after_photos", "qualifications", "insurance", "google_reviews"],
        "expected_lead_gen": ["online_booking", "free_consultation", "price_guide"],
        "typical_cms": "wordpress",
        "competitor_note": "High-converting aesthetic clinics show before/after photos on the homepage and have online booking visible on mobile",
    },
    "mortgage brokers": {
        "expected_trust_signals": ["fca_regulation_badge", "client_reviews", "accreditations"],
        "expected_lead_gen": ["mortgage_calculator", "free_review_offer", "callback_form"],
        "typical_cms": "wordpress",
        "competitor_note": "Top mortgage brokers use calculators as lead magnets — they get 4x more enquiries than contact-form-only sites",
    },
    "recruitment": {
        "expected_trust_signals": ["client_logos", "placement_stats", "testimonials"],
        "expected_lead_gen": ["job_alert_signup", "cv_upload", "callback_form"],
        "typical_cms": "wordpress",
        "competitor_note": "Leading recruiters have job alert subscriptions that build a warm database month-over-month",
    },
    "_default": {
        "expected_trust_signals": ["testimonials", "case_studies", "accreditations", "google_reviews"],
        "expected_lead_gen": ["contact_form", "phone_number", "callback_offer"],
        "typical_cms": "wordpress",
        "competitor_note": "Top performers in this industry prominently display social proof and have clear conversion paths on mobile",
    },
}


def get_industry_benchmark(industry: str) -> dict:
    """Return benchmark data for an industry, falling back to _default."""
    if not industry:
        return INDUSTRY_BENCHMARKS["_default"]
    industry_lower = industry.lower()
    for key in INDUSTRY_BENCHMARKS:
        if key == "_default":
            continue
        if key in industry_lower or industry_lower in key:
            return INDUSTRY_BENCHMARKS[key]
    return INDUSTRY_BENCHMARKS["_default"]


def should_run_vag(lead) -> bool:
    """Return True if the lead qualifies for value asset generation."""
    # Never run on disqualified or DNC leads
    tier = getattr(lead, "icp_tier", None)
    if tier == "disqualified":
        return False
    if getattr(lead, "do_not_contact", False):
        return False
    if getattr(lead, "stage", "") == "disqualified":
        return False

    if tier in VAG_TRIGGER_RULES["icp_tiers"]:
        return True
    if (getattr(lead, "redesign_likelihood_score", None) or 0) >= VAG_TRIGGER_RULES["min_redesign_score"]:
        return True
    if (getattr(lead, "opportunity_score", None) or 0) >= VAG_TRIGGER_RULES["min_opportunity_score"]:
        return True
    return False
