"""
Pydantic models for all CRM entities.
Used for validation and type safety across agents.
"""
from pydantic import BaseModel, Field
from typing import Optional, List
from datetime import datetime
import uuid


def new_id() -> str:
    return str(uuid.uuid4())

def now_iso() -> str:
    return datetime.utcnow().isoformat()


# ─────────────────────────────────────────────
# ENUMS (as string literals for simplicity)
# ─────────────────────────────────────────────
class PipelineStage:
    LEAD_FOUND      = "lead_found"
    LEAD_ENRICHED   = "lead_enriched"
    QUALIFIED       = "qualified"
    CONTACTED       = "contacted"
    RESPONDED       = "responded"
    MEETING_BOOKED  = "meeting_booked"
    PROPOSAL_SENT   = "proposal_sent"
    CLOSED_WON      = "closed_won"
    CLOSED_LOST     = "closed_lost"
    DISQUALIFIED    = "disqualified"

    ALL = [
        LEAD_FOUND, LEAD_ENRICHED, QUALIFIED, CONTACTED,
        RESPONDED, MEETING_BOOKED, PROPOSAL_SENT,
        CLOSED_WON, CLOSED_LOST, DISQUALIFIED
    ]


class Company(BaseModel):
    id: str = Field(default_factory=new_id)
    name: str
    domain: Optional[str] = None
    industry: Optional[str] = None
    sub_industry: Optional[str] = None
    employee_count: Optional[str] = None
    revenue_estimate: Optional[str] = None
    location: Optional[str] = None
    country: Optional[str] = None
    tech_stack: Optional[List[str]] = []
    website_url: Optional[str] = None
    linkedin_url: Optional[str] = None
    founded_year: Optional[int] = None
    description: Optional[str] = None
    source: Optional[str] = None
    created_at: str = Field(default_factory=now_iso)
    updated_at: str = Field(default_factory=now_iso)


class Lead(BaseModel):
    id: str = Field(default_factory=new_id)
    company_id: Optional[str] = None

    # Identity
    first_name: Optional[str] = None
    last_name: Optional[str] = None
    full_name: Optional[str] = None
    title: Optional[str] = None
    seniority: Optional[str] = None

    # Contact
    email: Optional[str] = None
    email_verified: bool = False
    linkedin_url: Optional[str] = None
    phone: Optional[str] = None

    # Pipeline
    stage: str = PipelineStage.LEAD_FOUND
    stage_entered_at: str = Field(default_factory=now_iso)
    icp_score: int = 0
    icp_tier: Optional[str] = None
    recommended_services: Optional[List[str]] = []
    scoring_rationale: Optional[str] = None
    priority: str = "medium"

    # Enrichment
    enrichment_completeness: int = 0
    enrichment_date: Optional[str] = None
    pain_point_tags: Optional[List[str]] = []
    buying_signal_tags: Optional[List[str]] = []
    website_performance_score: Optional[int] = None
    seo_traffic_estimate: Optional[int] = None

    # Outreach
    sequence_touch_count: int = 0
    last_contact_date: Optional[str] = None
    next_contact_date: Optional[str] = None
    next_action_type: Optional[str] = None
    do_not_contact: bool = False
    unsubscribed_at: Optional[str] = None

    # V2 pipeline intelligence
    reactivation_count: int = 0
    last_reactivation_at: Optional[str] = None
    channel_preference: str = "email"
    highest_intent_signal: Optional[str] = None
    offer_match_id: Optional[str] = None
    meeting_prep_generated: bool = False
    proposal_value_estimate: Optional[float] = None
    segment_key: Optional[str] = None

    # V2.1 ICP scoring signals
    website_quality_score: Optional[int] = None
    digital_maturity_score: Optional[int] = None
    growth_signals: Optional[List[str]] = None
    opportunity_score: Optional[int] = None

    # V2.2 Redesign Prediction Engine
    redesign_likelihood_score: Optional[int] = None
    redesign_signals_detected: Optional[List[str]] = None
    redesign_prediction_at: Optional[str] = None
    redesign_time_horizon: Optional[str] = None

    # System
    source: Optional[str] = None
    locked_by: Optional[str] = None
    lock_expires_at: Optional[str] = None
    human_review_required: bool = False
    human_review_reason: Optional[str] = None
    human_approved: Optional[bool] = None
    owner: str = "system"

    created_at: str = Field(default_factory=now_iso)
    updated_at: str = Field(default_factory=now_iso)

    @property
    def display_name(self) -> str:
        return self.full_name or f"{self.first_name or ''} {self.last_name or ''}".strip() or "Unknown"


class OutreachMessage(BaseModel):
    id: str = Field(default_factory=new_id)
    lead_id: str
    touch_number: int = 1
    channel: str = "email"
    subject: Optional[str] = None
    body: str
    sent_at: Optional[str] = None
    status: str = "draft"
    opened: bool = False
    opened_at: Optional[str] = None
    clicked: bool = False
    clicked_at: Optional[str] = None
    replied: bool = False
    replied_at: Optional[str] = None
    reply_content: Optional[str] = None
    intent: Optional[str] = None
    agent_generated: Optional[str] = None
    created_at: str = Field(default_factory=now_iso)


class Meeting(BaseModel):
    id: str = Field(default_factory=new_id)
    lead_id: str
    scheduled_at: Optional[str] = None
    duration_minutes: int = 30
    meeting_type: str = "discovery"
    status: str = "scheduled"
    meeting_link: Optional[str] = None
    calendar_event_id: Optional[str] = None
    brief_generated: bool = False
    brief_content: Optional[str] = None
    outcome: Optional[str] = None
    notes: Optional[str] = None
    created_at: str = Field(default_factory=now_iso)
    updated_at: str = Field(default_factory=now_iso)


class Proposal(BaseModel):
    id: str = Field(default_factory=new_id)
    lead_id: str
    meeting_id: Optional[str] = None
    version: int = 1
    services: Optional[List[str]] = []
    total_value: Optional[float] = None
    currency: str = "GBP"
    status: str = "draft"
    doc_url: Optional[str] = None
    sent_at: Optional[str] = None
    viewed_at: Optional[str] = None
    created_at: str = Field(default_factory=now_iso)
    updated_at: str = Field(default_factory=now_iso)


class Note(BaseModel):
    id: str = Field(default_factory=new_id)
    lead_id: str
    author: str
    content: str
    note_type: str = "general"
    created_at: str = Field(default_factory=now_iso)


class ValueAsset(BaseModel):
    id: str = Field(default_factory=new_id)
    lead_id: str
    asset_type: str                         # conversion_snapshot/messaging_improvement/etc.
    headline: str                           # Short title of the issue
    observation: str                        # Specific evidence-based observation
    improvement: str                        # Concrete recommendation
    service_angle: Optional[str] = None     # Which Centflow service solves this
    impact_estimate: Optional[str] = None   # high/medium/low
    evidence_source: Optional[str] = None   # website_audit/icp/offer_match/etc.
    industry_context: Optional[str] = None
    used_in_outreach: bool = False
    used_in_followup: bool = False
    used_in_proposal: bool = False
    created_at: str = Field(default_factory=now_iso)


class AgentEvent(BaseModel):
    id: str = Field(default_factory=new_id)
    event_type: str
    agent: Optional[str] = None
    lead_id: Optional[str] = None
    payload: Optional[dict] = None
    status: str = "processed"
    created_at: str = Field(default_factory=now_iso)


class WebsiteAudit(BaseModel):
    id: str = Field(default_factory=new_id)
    company_id: Optional[str] = None
    domain: str

    audit_version: int = 1
    quality_score: Optional[int] = None        # 0-100 (site quality)
    opportunity_score: Optional[int] = None    # 0-100 (how much Centflow can help)

    first_impression: Optional[str] = None     # strong/moderate/weak/very_weak
    value_prop_clarity: Optional[str] = None   # clear/vague/missing
    cta_quality: Optional[str] = None          # strong/weak/missing
    design_assessment: Optional[str] = None    # modern/dated/unprofessional

    has_ssl: bool = False
    mobile_score: Optional[int] = None
    page_speed_signal: Optional[str] = None    # fast/average/slow/very_slow
    cms_detected: Optional[str] = None

    has_lead_capture: bool = False
    lead_capture_type: Optional[str] = None    # form/chat/phone/none
    trust_signals: Optional[List[str]] = []
    missing_trust_signals: Optional[List[str]] = []

    has_meta_description: bool = False
    has_structured_data: bool = False
    has_google_analytics: bool = False
    seo_signal: Optional[str] = None           # strong/weak/very_weak/none

    priority_issues: Optional[List[dict]] = []     # [{issue, severity, service_angle}]
    ux_friction_points: Optional[List[str]] = []
    outreach_hooks: Optional[List[str]] = []       # 1-liners for email personalization
    service_angles: Optional[List[str]] = []
    follow_up_angles: Optional[List[str]] = []

    summary: Optional[str] = None
    opportunity_narrative: Optional[str] = None
    recommended_cta: Optional[str] = None

    status: str = "complete"                   # complete/failed/partial
    failure_reason: Optional[str] = None
    data_confidence: str = "medium"            # high/medium/low
    scraped_url: Optional[str] = None

    created_at: str = Field(default_factory=now_iso)
    refreshed_at: Optional[str] = None


class Task(BaseModel):
    id: str = Field(default_factory=new_id)
    task_type: str
    agent_target: str
    lead_id: Optional[str] = None
    payload: Optional[dict] = None
    priority: int = 5
    status: str = "pending"
    attempts: int = 0
    max_attempts: int = 3
    scheduled_for: Optional[str] = None
    claimed_at: Optional[str] = None
    claimed_by: Optional[str] = None
    completed_at: Optional[str] = None
    error: Optional[str] = None
    created_at: str = Field(default_factory=now_iso)
