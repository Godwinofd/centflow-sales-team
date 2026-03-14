"""
Website Redesign Prediction Engine — Signal Definitions & Weights.

Identifies companies likely to pursue a website redesign in the next 3–6 months
so Centflow can contact them right before they start searching for solutions.

Signal categories:
  Website signals     (max 30 pts) — audit data
  Business signals    (max 30 pts) — hiring, growth, expansion activity
  Technology signals  (max 20 pts) — missing/outdated stack
  Reputation signals  (max 20 pts) — trust, reviews, branding
  Total               (max 100 pts)

Thresholds:
  ≥ 70  — High likelihood   → lead outreach with web redesign as primary pitch
  50–69 — Medium likelihood → include redesign mention in outreach
  < 50  — Low likelihood    → don't lead with redesign, use other service angles
"""

# ─────────────────────────────────────────────────────────────────
# WEBSITE SIGNALS (sourced from website audit data)
# ─────────────────────────────────────────────────────────────────
WEBSITE_SIGNALS = {
    # Design quality
    "dated_design": {
        "points": 10,
        "description": "Design assessed as dated or unprofessional",
        "detect": lambda audit: audit.get("design_assessment") in ("dated", "unprofessional"),
    },
    "very_weak_first_impression": {
        "points": 8,
        "description": "First impression is weak or very weak",
        "detect": lambda audit: audit.get("first_impression") in ("weak", "very_weak"),
    },
    "poor_page_speed": {
        "points": 8,
        "description": "Page speed is slow or very slow",
        "detect": lambda audit: audit.get("page_speed_signal") in ("slow", "very_slow"),
    },
    "weak_or_missing_cta": {
        "points": 7,
        "description": "Call-to-action is weak or missing",
        "detect": lambda audit: audit.get("cta_quality") in ("weak", "missing"),
    },
    "no_lead_capture": {
        "points": 6,
        "description": "No lead capture form or mechanism",
        "detect": lambda audit: not audit.get("has_lead_capture"),
    },
    "template_or_basic_cms": {
        "points": 5,
        "description": "Built on template/basic website builder (Wix, Squarespace, Weebly)",
        "detect": lambda audit: str(audit.get("cms_detected", "")).lower() in (
            "wix", "squarespace", "weebly", "jimdo", "godaddy", "yola", "strikingly", "webflow-template"
        ),
    },
    "vague_value_proposition": {
        "points": 5,
        "description": "Value proposition is vague or missing",
        "detect": lambda audit: audit.get("value_prop_clarity") in ("vague", "missing"),
    },
    "no_ssl": {
        "points": 4,
        "description": "No SSL certificate (HTTP only)",
        "detect": lambda audit: not audit.get("has_ssl"),
    },
    "low_quality_score": {
        "points": 6,
        "description": "Overall website quality score below 40",
        "detect": lambda audit: (audit.get("quality_score") or 100) < 40,
    },
}

# ─────────────────────────────────────────────────────────────────
# BUSINESS SIGNALS (sourced from lead buying/growth signals)
# ─────────────────────────────────────────────────────────────────
BUSINESS_SIGNALS = {
    "hiring_marketing": {
        "points": 10,
        "description": "Actively hiring for marketing or growth roles",
        "detect_tags": ["hiring_marketing", "hiring_digital", "hiring_growth", "hiring_marketing_or_sales"],
    },
    "rebranding": {
        "points": 9,
        "description": "Company rebrand in progress",
        "detect_tags": ["rebranding", "rebranding_in_progress"],
    },
    "new_location_or_expansion": {
        "points": 8,
        "description": "Expanding to new locations or markets",
        "detect_tags": ["new_location_opened", "new_location_or_expansion", "franchise_expansion", "new_market_entry"],
    },
    "hiring_sales": {
        "points": 7,
        "description": "Actively hiring sales team",
        "detect_tags": ["hiring_sales"],
    },
    "new_service_launch": {
        "points": 7,
        "description": "Recently launched a new service line",
        "detect_tags": ["launched_new_service", "new_service_line_launched"],
    },
    "recently_funded": {
        "points": 8,
        "description": "Recently received investment or funding",
        "detect_tags": ["recently_funded", "recently_funded_or_investment"],
    },
    "leadership_change": {
        "points": 7,
        "description": "New leadership (CEO, MD, Founder) — fresh mandate for change",
        "detect_tags": ["leadership_change"],
    },
    "award_or_press": {
        "points": 4,
        "description": "Featured in press or won industry award",
        "detect_tags": ["industry_award_or_press_feature"],
    },
    "active_ad_spend": {
        "points": 5,
        "description": "Running ads — will want site to convert the traffic",
        "detect_tags": ["actively_running_ads"],
    },
}

# ─────────────────────────────────────────────────────────────────
# TECHNOLOGY SIGNALS (sourced from audit + company tech stack)
# ─────────────────────────────────────────────────────────────────
TECHNOLOGY_SIGNALS = {
    "no_analytics": {
        "points": 8,
        "description": "No Google Analytics or tracking detected",
        "detect": lambda audit, tech: not audit.get("has_google_analytics") and not any(
            t.lower() in ("google analytics", "ga4", "gtm", "google tag manager")
            for t in (tech or [])
        ),
    },
    "outdated_cms": {
        "points": 7,
        "description": "Running outdated or end-of-life CMS",
        "detect": lambda audit, tech: str(audit.get("cms_detected", "")).lower() in (
            "wordpress 4", "wordpress 5.0", "joomla", "drupal 7", "magento 1",
            "oscommerce", "concrete5", "typo3"
        ),
    },
    "no_crm_signals": {
        "points": 6,
        "description": "No CRM or lead management tool detected",
        "detect": lambda audit, tech: not any(
            t.lower() in (
                "hubspot", "salesforce", "pipedrive", "zoho", "monday",
                "close", "copper", "freshsales", "activecampaign"
            )
            for t in (tech or [])
        ),
    },
    "no_conversion_tools": {
        "points": 5,
        "description": "No conversion or A/B testing tools detected",
        "detect": lambda audit, tech: not any(
            t.lower() in ("hotjar", "clarity", "optimizely", "vwo", "crazy egg", "mouseflow")
            for t in (tech or [])
        ),
    },
    "no_marketing_automation": {
        "points": 4,
        "description": "No marketing automation detected",
        "detect": lambda audit, tech: not any(
            t.lower() in (
                "mailchimp", "klaviyo", "activecampaign", "drip", "convertkit",
                "marketo", "pardot", "hubspot"
            )
            for t in (tech or [])
        ),
    },
}

# ─────────────────────────────────────────────────────────────────
# REPUTATION / TRUST SIGNALS (sourced from audit + buying signals)
# ─────────────────────────────────────────────────────────────────
REPUTATION_SIGNALS = {
    "poor_trust_signals": {
        "points": 7,
        "description": "Fewer than 2 trust signals present (testimonials, awards, accreditations)",
        "detect": lambda audit, buying: len(audit.get("trust_signals") or []) < 2,
    },
    "many_missing_trust_signals": {
        "points": 6,
        "description": "3+ important trust signals missing from site",
        "detect": lambda audit, buying: len(audit.get("missing_trust_signals") or []) >= 3,
    },
    "poor_google_reviews": {
        "points": 6,
        "description": "Poor response to Google reviews or reputation management signals",
        "detect": lambda audit, buying: "poor_google_reviews_response" in (buying or []),
    },
    "weak_seo_signal": {
        "points": 5,
        "description": "Very weak or no SEO signals — site not ranking",
        "detect": lambda audit, buying: audit.get("seo_signal") in ("none", "very_weak"),
    },
    "no_structured_data": {
        "points": 3,
        "description": "No structured data / schema markup",
        "detect": lambda audit, buying: not audit.get("has_structured_data"),
    },
    "no_meta_description": {
        "points": 3,
        "description": "Missing meta descriptions — poor basic SEO setup",
        "detect": lambda audit, buying: not audit.get("has_meta_description"),
    },
}

# Maximum points per category (used for normalisation display)
CATEGORY_MAX = {
    "website": 30,
    "business": 30,
    "technology": 20,
    "reputation": 20,
}

# ─────────────────────────────────────────────────────────────────
# LIKELIHOOD THRESHOLDS
# ─────────────────────────────────────────────────────────────────
REDESIGN_THRESHOLDS = {
    "high":     70,   # Lead with website redesign as primary pitch
    "medium":   50,   # Mention website improvement as supporting angle
    "low":       0,   # Use other service angles — site not the primary hook
}

# Time horizon estimates by score band
TIME_HORIZON = {
    "high":   "1–3 months",
    "medium": "3–6 months",
    "low":    "6–12 months",
}

# ICP score bonus when redesign likelihood is high (injected into pain_signals component)
ICP_REDESIGN_BONUS = {
    "high":   8,    # Adds up to 8 pts to ICP pain_signals score
    "medium": 4,
    "low":    0,
}

# ─────────────────────────────────────────────────────────────────
# OUTREACH ANGLES by score band
# ─────────────────────────────────────────────────────────────────
REDESIGN_OUTREACH_ANGLES = {
    "high": (
        "Lead with the website. Reference the specific flaw from the audit. "
        "Frame it as: they're paying for traffic/ads/SEO that a broken website is wasting. "
        "Offer: 48-hour audit → redesign with conversion architecture."
    ),
    "medium": (
        "Website is a supporting angle — mention it after the primary pain. "
        "Use: 'Your site is doing X well but Y is costing you conversions.'"
    ),
    "low": (
        "Don't lead with website redesign. Use the strongest other service angle "
        "(automation, SEO, paid media) based on the highest pain signal."
    ),
}


def get_likelihood_band(score: int) -> str:
    if score >= REDESIGN_THRESHOLDS["high"]:
        return "high"
    if score >= REDESIGN_THRESHOLDS["medium"]:
        return "medium"
    return "low"
