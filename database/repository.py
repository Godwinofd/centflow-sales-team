"""
Database repository — all CRUD operations for the CRM.
All agents interact with data exclusively through this module.
"""
import json
import aiosqlite
from typing import Optional, List, Dict, Any
from datetime import datetime, timedelta

from config.settings import settings
from database.schema import SCHEMA_SQL, MIGRATION_V2_SQL
from database.models import (
    Lead, Company, OutreachMessage, Meeting, Proposal, Note,
    AgentEvent, Task, WebsiteAudit, ValueAsset, PipelineStage, new_id, now_iso
)


class Repository:
    def __init__(self, db_path: str = None):
        self.db_path = db_path or settings.DATABASE_PATH

    async def init_db(self):
        """Create all tables if they don't exist, then run v2 migrations."""
        import os
        os.makedirs(os.path.dirname(self.db_path), exist_ok=True)
        async with aiosqlite.connect(self.db_path) as db:
            await db.executescript(SCHEMA_SQL)
            await db.commit()
            # v2 column migrations — each runs only if column doesn't exist
            for sql in MIGRATION_V2_SQL:
                try:
                    await db.execute(sql)
                    await db.commit()
                except Exception:
                    pass  # Column already exists

    # ─────────────────────────────────────────────
    # HELPER
    # ─────────────────────────────────────────────
    def _serialize(self, value: Any) -> Any:
        if isinstance(value, list):
            return json.dumps(value)
        if isinstance(value, dict):
            return json.dumps(value)
        if isinstance(value, bool):
            return int(value)
        return value

    def _deserialize_lead(self, row: dict) -> Lead:
        json_fields = [
            "tech_stack", "recommended_services", "pain_point_tags",
            "buying_signal_tags", "growth_signals", "redesign_signals_detected",
        ]
        for f in json_fields:
            if row.get(f) and isinstance(row[f], str):
                try:
                    row[f] = json.loads(row[f])
                except Exception:
                    row[f] = []
        bool_fields = ["email_verified", "do_not_contact", "human_review_required",
                       "human_approved", "meeting_prep_generated"]
        for f in bool_fields:
            if f in row and row[f] is not None:
                row[f] = bool(row[f])
        return Lead(**{k: v for k, v in row.items() if k in Lead.model_fields})

    # ─────────────────────────────────────────────
    # COMPANIES
    # ─────────────────────────────────────────────
    async def upsert_company(self, company: Company) -> Company:
        async with aiosqlite.connect(self.db_path) as db:
            await db.execute("""
                INSERT INTO companies
                    (id, name, domain, industry, sub_industry, employee_count,
                     revenue_estimate, location, country, tech_stack, website_url,
                     linkedin_url, founded_year, description, source, created_at, updated_at)
                VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)
                ON CONFLICT(domain) DO UPDATE SET
                    name=excluded.name, industry=excluded.industry,
                    employee_count=excluded.employee_count,
                    revenue_estimate=excluded.revenue_estimate,
                    location=excluded.location, updated_at=excluded.updated_at
            """, (
                company.id, company.name, company.domain, company.industry,
                company.sub_industry, company.employee_count, company.revenue_estimate,
                company.location, company.country, self._serialize(company.tech_stack),
                company.website_url, company.linkedin_url, company.founded_year,
                company.description, company.source, company.created_at, company.updated_at
            ))
            await db.commit()
        return company

    async def get_company_by_domain(self, domain: str) -> Optional[Company]:
        async with aiosqlite.connect(self.db_path) as db:
            db.row_factory = aiosqlite.Row
            async with db.execute("SELECT * FROM companies WHERE domain=?", (domain,)) as cur:
                row = await cur.fetchone()
                if row:
                    d = dict(row)
                    if d.get("tech_stack"):
                        d["tech_stack"] = json.loads(d["tech_stack"])
                    return Company(**d)
        return None

    # ─────────────────────────────────────────────
    # LEADS
    # ─────────────────────────────────────────────
    async def create_lead(self, lead: Lead) -> Lead:
        async with aiosqlite.connect(self.db_path) as db:
            await db.execute("""
                INSERT OR IGNORE INTO leads
                    (id, company_id, first_name, last_name, full_name, title, seniority,
                     email, email_verified, linkedin_url, phone, stage, stage_entered_at,
                     icp_score, icp_tier, recommended_services, scoring_rationale, priority,
                     enrichment_completeness, pain_point_tags, buying_signal_tags,
                     sequence_touch_count, do_not_contact, source, human_review_required,
                     owner, created_at, updated_at)
                VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)
            """, (
                lead.id, lead.company_id, lead.first_name, lead.last_name, lead.full_name,
                lead.title, lead.seniority, lead.email, self._serialize(lead.email_verified),
                lead.linkedin_url, lead.phone, lead.stage, lead.stage_entered_at,
                lead.icp_score, lead.icp_tier, self._serialize(lead.recommended_services),
                lead.scoring_rationale, lead.priority, lead.enrichment_completeness,
                self._serialize(lead.pain_point_tags), self._serialize(lead.buying_signal_tags),
                lead.sequence_touch_count, self._serialize(lead.do_not_contact),
                lead.source, self._serialize(lead.human_review_required),
                lead.owner, lead.created_at, lead.updated_at
            ))
            await db.commit()
        return lead

    async def update_lead(self, lead_id: str, updates: Dict[str, Any]):
        updates["updated_at"] = now_iso()
        serialized = {k: self._serialize(v) for k, v in updates.items()}
        set_clause = ", ".join(f"{k}=?" for k in serialized.keys())
        values = list(serialized.values()) + [lead_id]
        async with aiosqlite.connect(self.db_path) as db:
            await db.execute(f"UPDATE leads SET {set_clause} WHERE id=?", values)
            await db.commit()

    async def get_lead(self, lead_id: str) -> Optional[Lead]:
        async with aiosqlite.connect(self.db_path) as db:
            db.row_factory = aiosqlite.Row
            async with db.execute("SELECT * FROM leads WHERE id=?", (lead_id,)) as cur:
                row = await cur.fetchone()
                if row:
                    return self._deserialize_lead(dict(row))
        return None

    async def get_lead_by_email(self, email: str) -> Optional[Lead]:
        async with aiosqlite.connect(self.db_path) as db:
            db.row_factory = aiosqlite.Row
            async with db.execute("SELECT * FROM leads WHERE email=?", (email,)) as cur:
                row = await cur.fetchone()
                if row:
                    return self._deserialize_lead(dict(row))
        return None

    async def get_leads_by_stage(self, stage: str) -> List[Lead]:
        async with aiosqlite.connect(self.db_path) as db:
            db.row_factory = aiosqlite.Row
            async with db.execute(
                "SELECT * FROM leads WHERE stage=? AND do_not_contact=0 ORDER BY priority DESC, created_at ASC",
                (stage,)
            ) as cur:
                rows = await cur.fetchall()
                return [self._deserialize_lead(dict(r)) for r in rows]

    async def get_leads_due_for_followup(self) -> List[Lead]:
        now = now_iso()
        async with aiosqlite.connect(self.db_path) as db:
            db.row_factory = aiosqlite.Row
            async with db.execute("""
                SELECT * FROM leads
                WHERE stage = 'contacted'
                AND do_not_contact = 0
                AND (next_contact_date IS NULL OR next_contact_date <= ?)
                AND locked_by IS NULL
                ORDER BY priority DESC
            """, (now,)) as cur:
                rows = await cur.fetchall()
                return [self._deserialize_lead(dict(r)) for r in rows]

    async def get_leads_needing_review(self) -> List[Lead]:
        async with aiosqlite.connect(self.db_path) as db:
            db.row_factory = aiosqlite.Row
            async with db.execute("""
                SELECT * FROM leads
                WHERE human_review_required = 1 AND human_approved IS NULL
            """) as cur:
                rows = await cur.fetchall()
                return [self._deserialize_lead(dict(r)) for r in rows]

    async def domain_exists(self, domain: str) -> bool:
        async with aiosqlite.connect(self.db_path) as db:
            async with db.execute(
                "SELECT 1 FROM companies WHERE domain=?", (domain,)
            ) as cur:
                return await cur.fetchone() is not None

    async def email_exists(self, email: str) -> bool:
        async with aiosqlite.connect(self.db_path) as db:
            async with db.execute(
                "SELECT 1 FROM leads WHERE email=?", (email,)
            ) as cur:
                return await cur.fetchone() is not None

    # ─────────────────────────────────────────────
    # LEAD LOCKING (prevents duplicate agent work)
    # ─────────────────────────────────────────────
    async def lock_lead(self, lead_id: str, agent_name: str, duration_minutes: int = 60) -> bool:
        expires = (datetime.utcnow() + timedelta(minutes=duration_minutes)).isoformat()
        now = now_iso()
        async with aiosqlite.connect(self.db_path) as db:
            # Only lock if not already locked or lock expired
            result = await db.execute("""
                UPDATE leads SET locked_by=?, lock_expires_at=?
                WHERE id=? AND (locked_by IS NULL OR lock_expires_at < ?)
            """, (agent_name, expires, lead_id, now))
            await db.commit()
            return result.rowcount > 0

    async def unlock_lead(self, lead_id: str):
        async with aiosqlite.connect(self.db_path) as db:
            await db.execute(
                "UPDATE leads SET locked_by=NULL, lock_expires_at=NULL WHERE id=?",
                (lead_id,)
            )
            await db.commit()

    # ─────────────────────────────────────────────
    # OUTREACH MESSAGES
    # ─────────────────────────────────────────────
    async def save_outreach_message(self, msg: OutreachMessage) -> OutreachMessage:
        async with aiosqlite.connect(self.db_path) as db:
            await db.execute("""
                INSERT INTO outreach_messages
                    (id, lead_id, touch_number, channel, subject, body, sent_at,
                     status, agent_generated, created_at)
                VALUES (?,?,?,?,?,?,?,?,?,?)
            """, (
                msg.id, msg.lead_id, msg.touch_number, msg.channel, msg.subject,
                msg.body, msg.sent_at, msg.status, msg.agent_generated, msg.created_at
            ))
            await db.commit()
        return msg

    async def get_outreach_history(self, lead_id: str) -> List[OutreachMessage]:
        async with aiosqlite.connect(self.db_path) as db:
            db.row_factory = aiosqlite.Row
            async with db.execute(
                "SELECT * FROM outreach_messages WHERE lead_id=? ORDER BY touch_number",
                (lead_id,)
            ) as cur:
                rows = await cur.fetchall()
                return [OutreachMessage(**dict(r)) for r in rows]

    async def count_sent_today(self) -> int:
        today = datetime.utcnow().date().isoformat()
        async with aiosqlite.connect(self.db_path) as db:
            async with db.execute(
                "SELECT COUNT(*) FROM outreach_messages WHERE status='sent' AND sent_at LIKE ?",
                (f"{today}%",)
            ) as cur:
                row = await cur.fetchone()
                return row[0] if row else 0

    # ─────────────────────────────────────────────
    # MEETINGS
    # ─────────────────────────────────────────────
    async def save_meeting(self, meeting: Meeting) -> Meeting:
        async with aiosqlite.connect(self.db_path) as db:
            await db.execute("""
                INSERT INTO meetings
                    (id, lead_id, scheduled_at, duration_minutes, meeting_type, status,
                     meeting_link, brief_generated, brief_content, created_at, updated_at)
                VALUES (?,?,?,?,?,?,?,?,?,?,?)
            """, (
                meeting.id, meeting.lead_id, meeting.scheduled_at, meeting.duration_minutes,
                meeting.meeting_type, meeting.status, meeting.meeting_link,
                int(meeting.brief_generated), meeting.brief_content,
                meeting.created_at, meeting.updated_at
            ))
            await db.commit()
        return meeting

    # ─────────────────────────────────────────────
    # PROPOSALS
    # ─────────────────────────────────────────────
    async def save_proposal(self, proposal: "Proposal") -> "Proposal":
        from database.models import Proposal as P
        async with aiosqlite.connect(self.db_path) as db:
            await db.execute("""
                INSERT OR REPLACE INTO proposals
                    (id, lead_id, meeting_id, version, services, total_value,
                     currency, status, created_at, updated_at)
                VALUES (?,?,?,?,?,?,?,?,?,?)
            """, (
                proposal.id, proposal.lead_id, proposal.meeting_id, proposal.version,
                json.dumps(proposal.services or []), proposal.total_value,
                proposal.currency, proposal.status, proposal.created_at, proposal.updated_at
            ))
            await db.commit()
        return proposal

    # ─────────────────────────────────────────────
    # VALUE ASSETS
    # ─────────────────────────────────────────────
    async def save_value_asset(self, asset: ValueAsset) -> ValueAsset:
        async with aiosqlite.connect(self.db_path) as db:
            await db.execute("""
                INSERT OR IGNORE INTO value_assets
                    (id, lead_id, asset_type, headline, observation, improvement,
                     service_angle, impact_estimate, evidence_source, industry_context,
                     used_in_outreach, used_in_followup, used_in_proposal, created_at)
                VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?)
            """, (
                asset.id, asset.lead_id, asset.asset_type, asset.headline,
                asset.observation, asset.improvement, asset.service_angle,
                asset.impact_estimate, asset.evidence_source, asset.industry_context,
                int(asset.used_in_outreach), int(asset.used_in_followup),
                int(asset.used_in_proposal), asset.created_at
            ))
            await db.commit()
        return asset

    async def get_value_assets(self, lead_id: str) -> List[ValueAsset]:
        """Return all value assets for a lead, ordered by impact (high first)."""
        async with aiosqlite.connect(self.db_path) as db:
            db.row_factory = aiosqlite.Row
            async with db.execute("""
                SELECT * FROM value_assets WHERE lead_id=?
                ORDER BY
                    CASE impact_estimate WHEN 'high' THEN 1 WHEN 'medium' THEN 2 ELSE 3 END,
                    created_at ASC
            """, (lead_id,)) as cur:
                rows = await cur.fetchall()
                return [self._deserialize_value_asset(dict(r)) for r in rows]

    async def get_top_value_assets(
        self,
        lead_id: str,
        limit: int = 3,
        unused_only: bool = False,
        context: str = "outreach",   # outreach/followup/proposal
    ) -> List[ValueAsset]:
        """Return top N assets for outreach/follow-up use, prioritised by impact."""
        filter_col = {
            "outreach": "used_in_outreach",
            "followup": "used_in_followup",
            "proposal": "used_in_proposal",
        }.get(context, "used_in_outreach")
        where = f"lead_id=? {' AND ' + filter_col + '=0' if unused_only else ''}"
        async with aiosqlite.connect(self.db_path) as db:
            db.row_factory = aiosqlite.Row
            async with db.execute(f"""
                SELECT * FROM value_assets WHERE {where}
                ORDER BY
                    CASE impact_estimate WHEN 'high' THEN 1 WHEN 'medium' THEN 2 ELSE 3 END,
                    created_at ASC
                LIMIT ?
            """, (lead_id, limit)) as cur:
                rows = await cur.fetchall()
                return [self._deserialize_value_asset(dict(r)) for r in rows]

    async def mark_asset_used(self, asset_id: str, context: str = "outreach"):
        """Mark an asset as consumed in outreach/follow-up/proposal."""
        col = {
            "outreach": "used_in_outreach",
            "followup": "used_in_followup",
            "proposal": "used_in_proposal",
        }.get(context, "used_in_outreach")
        async with aiosqlite.connect(self.db_path) as db:
            await db.execute(f"UPDATE value_assets SET {col}=1 WHERE id=?", (asset_id,))
            await db.commit()

    async def has_value_assets(self, lead_id: str) -> bool:
        """Check if value assets have already been generated for this lead."""
        async with aiosqlite.connect(self.db_path) as db:
            async with db.execute(
                "SELECT COUNT(*) FROM value_assets WHERE lead_id=?", (lead_id,)
            ) as cur:
                count = (await cur.fetchone())[0]
                return count > 0

    def _deserialize_value_asset(self, row: dict) -> ValueAsset:
        for f in ("used_in_outreach", "used_in_followup", "used_in_proposal"):
            if f in row and row[f] is not None:
                row[f] = bool(row[f])
        return ValueAsset(**{k: v for k, v in row.items() if k in ValueAsset.model_fields})

    async def get_meetings_for_lead(self, lead_id: str) -> List[Meeting]:
        async with aiosqlite.connect(self.db_path) as db:
            db.row_factory = aiosqlite.Row
            async with db.execute(
                "SELECT * FROM meetings WHERE lead_id=? ORDER BY created_at DESC", (lead_id,)
            ) as cur:
                rows = await cur.fetchall()
                return [Meeting(**dict(r)) for r in rows]

    # ─────────────────────────────────────────────
    # NOTES
    # ─────────────────────────────────────────────
    async def add_note(self, note: Note) -> Note:
        async with aiosqlite.connect(self.db_path) as db:
            await db.execute("""
                INSERT INTO notes (id, lead_id, author, content, note_type, created_at)
                VALUES (?,?,?,?,?,?)
            """, (note.id, note.lead_id, note.author, note.content, note.note_type, note.created_at))
            await db.commit()
        return note

    async def get_notes(self, lead_id: str) -> List[Note]:
        async with aiosqlite.connect(self.db_path) as db:
            db.row_factory = aiosqlite.Row
            async with db.execute(
                "SELECT * FROM notes WHERE lead_id=? ORDER BY created_at", (lead_id,)
            ) as cur:
                rows = await cur.fetchall()
                return [Note(**dict(r)) for r in rows]

    # ─────────────────────────────────────────────
    # EVENTS (audit log)
    # ─────────────────────────────────────────────
    async def log_event(self, event: AgentEvent):
        async with aiosqlite.connect(self.db_path) as db:
            await db.execute("""
                INSERT INTO events (id, event_type, agent, lead_id, payload, status, created_at)
                VALUES (?,?,?,?,?,?,?)
            """, (
                event.id, event.event_type, event.agent, event.lead_id,
                json.dumps(event.payload) if event.payload else None,
                event.status, event.created_at
            ))
            await db.commit()

    # ─────────────────────────────────────────────
    # TASK QUEUE
    # ─────────────────────────────────────────────
    async def enqueue_task(self, task: Task) -> Task:
        async with aiosqlite.connect(self.db_path) as db:
            await db.execute("""
                INSERT INTO task_queue
                    (id, task_type, agent_target, lead_id, payload, priority,
                     status, max_attempts, scheduled_for, created_at)
                VALUES (?,?,?,?,?,?,?,?,?,?)
            """, (
                task.id, task.task_type, task.agent_target, task.lead_id,
                json.dumps(task.payload) if task.payload else None,
                task.priority, task.status, task.max_attempts,
                task.scheduled_for, task.created_at
            ))
            await db.commit()
        return task

    async def claim_next_task(self, agent_name: str) -> Optional[Task]:
        now = now_iso()
        async with aiosqlite.connect(self.db_path) as db:
            db.row_factory = aiosqlite.Row
            async with db.execute("""
                SELECT * FROM task_queue
                WHERE agent_target=? AND status='pending'
                AND attempts < max_attempts
                AND (scheduled_for IS NULL OR scheduled_for <= ?)
                ORDER BY priority ASC, created_at ASC
                LIMIT 1
            """, (agent_name, now)) as cur:
                row = await cur.fetchone()
                if not row:
                    return None
                task_id = row["id"]
                await db.execute("""
                    UPDATE task_queue SET status='processing', attempts=attempts+1,
                    claimed_at=?, claimed_by=? WHERE id=?
                """, (now, agent_name, task_id))
                await db.commit()
                d = dict(row)
                if d.get("payload"):
                    d["payload"] = json.loads(d["payload"])
                return Task(**d)

    async def complete_task(self, task_id: str):
        async with aiosqlite.connect(self.db_path) as db:
            await db.execute(
                "UPDATE task_queue SET status='completed', completed_at=? WHERE id=?",
                (now_iso(), task_id)
            )
            await db.commit()

    async def fail_task(self, task_id: str, error: str):
        async with aiosqlite.connect(self.db_path) as db:
            async with db.execute(
                "SELECT attempts, max_attempts FROM task_queue WHERE id=?", (task_id,)
            ) as cur:
                row = await cur.fetchone()
            if row and row[0] >= row[1]:
                status = "failed"
            else:
                status = "pending"  # retry
            await db.execute(
                "UPDATE task_queue SET status=?, error=? WHERE id=?",
                (status, error, task_id)
            )
            await db.commit()

    # ─────────────────────────────────────────────
    # ANALYTICS
    # ─────────────────────────────────────────────
    async def get_pipeline_summary(self) -> Dict[str, int]:
        async with aiosqlite.connect(self.db_path) as db:
            async with db.execute("""
                SELECT stage, COUNT(*) as count FROM leads
                WHERE do_not_contact=0 GROUP BY stage
            """) as cur:
                rows = await cur.fetchall()
                return {row[0]: row[1] for row in rows}

    async def get_outreach_stats(self, days: int = 7) -> Dict[str, Any]:
        cutoff = (datetime.utcnow() - timedelta(days=days)).isoformat()
        async with aiosqlite.connect(self.db_path) as db:
            async with db.execute("""
                SELECT
                    COUNT(*) as total_sent,
                    SUM(opened) as total_opened,
                    SUM(replied) as total_replied
                FROM outreach_messages
                WHERE status='sent' AND sent_at >= ?
            """, (cutoff,)) as cur:
                row = await cur.fetchone()
                total = row[0] or 0
                opened = row[1] or 0
                replied = row[2] or 0
                return {
                    "total_sent": total,
                    "total_opened": opened,
                    "total_replied": replied,
                    "open_rate": round(opened / total * 100, 1) if total else 0,
                    "reply_rate": round(replied / total * 100, 1) if total else 0
                }

    # ─────────────────────────────────────────────
    # WEBSITE AUDITS
    # ─────────────────────────────────────────────
    async def save_audit(self, audit: WebsiteAudit) -> WebsiteAudit:
        json_list_fields = [
            "tech_stack", "trust_signals", "missing_trust_signals",
            "priority_issues", "ux_friction_points", "outreach_hooks",
            "service_angles", "follow_up_angles"
        ]

        def ser(val):
            if isinstance(val, (list, dict)):
                return json.dumps(val)
            if isinstance(val, bool):
                return int(val)
            return val

        async with aiosqlite.connect(self.db_path) as db:
            await db.execute("""
                INSERT INTO website_audits (
                    id, company_id, domain, audit_version,
                    quality_score, opportunity_score,
                    first_impression, value_prop_clarity, cta_quality, design_assessment,
                    has_ssl, mobile_score, page_speed_signal, cms_detected,
                    has_lead_capture, lead_capture_type, trust_signals, missing_trust_signals,
                    has_meta_description, has_structured_data, has_google_analytics, seo_signal,
                    priority_issues, ux_friction_points, outreach_hooks, service_angles, follow_up_angles,
                    summary, opportunity_narrative, recommended_cta,
                    status, failure_reason, data_confidence, scraped_url,
                    created_at, refreshed_at
                ) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)
                ON CONFLICT(id) DO UPDATE SET
                    quality_score=excluded.quality_score,
                    opportunity_score=excluded.opportunity_score,
                    priority_issues=excluded.priority_issues,
                    outreach_hooks=excluded.outreach_hooks,
                    service_angles=excluded.service_angles,
                    follow_up_angles=excluded.follow_up_angles,
                    summary=excluded.summary,
                    opportunity_narrative=excluded.opportunity_narrative,
                    recommended_cta=excluded.recommended_cta,
                    status=excluded.status,
                    refreshed_at=excluded.refreshed_at
            """, (
                audit.id, audit.company_id, audit.domain, audit.audit_version,
                audit.quality_score, audit.opportunity_score,
                audit.first_impression, audit.value_prop_clarity, audit.cta_quality, audit.design_assessment,
                ser(audit.has_ssl), audit.mobile_score, audit.page_speed_signal, audit.cms_detected,
                ser(audit.has_lead_capture), audit.lead_capture_type,
                ser(audit.trust_signals), ser(audit.missing_trust_signals),
                ser(audit.has_meta_description), ser(audit.has_structured_data), ser(audit.has_google_analytics),
                audit.seo_signal,
                ser(audit.priority_issues), ser(audit.ux_friction_points),
                ser(audit.outreach_hooks), ser(audit.service_angles), ser(audit.follow_up_angles),
                audit.summary, audit.opportunity_narrative, audit.recommended_cta,
                audit.status, audit.failure_reason, audit.data_confidence, audit.scraped_url,
                audit.created_at, audit.refreshed_at
            ))
            await db.commit()
        return audit

    def _deserialize_audit(self, row: dict) -> WebsiteAudit:
        json_fields = [
            "trust_signals", "missing_trust_signals", "priority_issues",
            "ux_friction_points", "outreach_hooks", "service_angles", "follow_up_angles"
        ]
        for f in json_fields:
            if row.get(f) and isinstance(row[f], str):
                try:
                    row[f] = json.loads(row[f])
                except Exception:
                    row[f] = []
        bool_fields = ["has_ssl", "has_lead_capture", "has_meta_description", "has_structured_data", "has_google_analytics"]
        for f in bool_fields:
            if f in row and row[f] is not None:
                row[f] = bool(row[f])
        return WebsiteAudit(**{k: v for k, v in row.items() if k in WebsiteAudit.model_fields})

    async def get_audit_by_domain(self, domain: str) -> Optional[WebsiteAudit]:
        async with aiosqlite.connect(self.db_path) as db:
            db.row_factory = aiosqlite.Row
            async with db.execute(
                "SELECT * FROM website_audits WHERE domain=? ORDER BY created_at DESC LIMIT 1",
                (domain,)
            ) as cur:
                row = await cur.fetchone()
                if row:
                    return self._deserialize_audit(dict(row))
        return None

    async def get_latest_audit_for_lead(self, lead_id: str) -> Optional[WebsiteAudit]:
        """Find the most recent audit for the company linked to this lead."""
        async with aiosqlite.connect(self.db_path) as db:
            db.row_factory = aiosqlite.Row
            async with db.execute("""
                SELECT wa.* FROM website_audits wa
                JOIN companies c ON c.id = wa.company_id
                JOIN leads l ON l.company_id = c.id
                WHERE l.id = ?
                ORDER BY wa.created_at DESC LIMIT 1
            """, (lead_id,)) as cur:
                row = await cur.fetchone()
                if row:
                    return self._deserialize_audit(dict(row))
        return None

    async def get_all_leads(self, limit: int = 500) -> List[Lead]:
        async with aiosqlite.connect(self.db_path) as db:
            db.row_factory = aiosqlite.Row
            async with db.execute(
                "SELECT * FROM leads ORDER BY created_at DESC LIMIT ?", (limit,)
            ) as cur:
                rows = await cur.fetchall()
                return [self._deserialize_lead(dict(r)) for r in rows]

    # ─────────────────────────────────────────────
    # STALE / REACTIVATION QUERIES
    # ─────────────────────────────────────────────
    async def get_stale_leads(self, stage: str, days_threshold: int) -> List[Lead]:
        """Leads stuck at a given stage for longer than days_threshold."""
        cutoff = (datetime.utcnow() - timedelta(days=days_threshold)).isoformat()
        async with aiosqlite.connect(self.db_path) as db:
            db.row_factory = aiosqlite.Row
            async with db.execute("""
                SELECT * FROM leads
                WHERE stage = ? AND stage_entered_at < ?
                AND do_not_contact = 0
                AND (locked_by IS NULL OR lock_expires_at < ?)
                ORDER BY icp_score DESC, stage_entered_at ASC
            """, (stage, cutoff, now_iso())) as cur:
                rows = await cur.fetchall()
                return [self._deserialize_lead(dict(r)) for r in rows]

    async def get_leads_for_reactivation(self, days_dormant: int = 90) -> List[Lead]:
        """Closed-lost leads that have gone cold and are candidates for re-engagement."""
        cutoff = (datetime.utcnow() - timedelta(days=days_dormant)).isoformat()
        async with aiosqlite.connect(self.db_path) as db:
            db.row_factory = aiosqlite.Row
            async with db.execute("""
                SELECT * FROM leads
                WHERE stage = 'closed_lost'
                AND do_not_contact = 0
                AND stage_entered_at < ?
                AND (last_reactivation_at IS NULL OR last_reactivation_at < ?)
                AND icp_score >= 40
                ORDER BY icp_score DESC
                LIMIT 20
            """, (cutoff, cutoff)) as cur:
                rows = await cur.fetchall()
                return [self._deserialize_lead(dict(r)) for r in rows]

    async def log_reactivation(self, lead_id: str, reason: str, prev_stage: str,
                                new_stage: str, days_dormant: int):
        async with aiosqlite.connect(self.db_path) as db:
            await db.execute("""
                INSERT INTO reactivation_log (id, lead_id, reactivation_reason,
                    previous_stage, new_stage, days_dormant, created_at)
                VALUES (?,?,?,?,?,?,?)
            """, (new_id(), lead_id, reason, prev_stage, new_stage, days_dormant, now_iso()))
            await db.commit()

    # ─────────────────────────────────────────────
    # SEGMENT PERFORMANCE
    # ─────────────────────────────────────────────
    async def upsert_segment_performance(self, industry: str, service: str, country: str,
                                          **increments):
        """Increment counters for a segment. Creates if missing."""
        key = f"{industry.lower()}:{service.lower()}:{country.lower()}"
        async with aiosqlite.connect(self.db_path) as db:
            # Ensure row exists
            await db.execute("""
                INSERT OR IGNORE INTO segment_performance
                    (id, segment_key, industry, service, country, last_updated)
                VALUES (?,?,?,?,?,?)
            """, (new_id(), key, industry, service, country, now_iso()))

            # Apply increments
            for field, delta in increments.items():
                if isinstance(delta, (int, float)) and delta != 0:
                    await db.execute(
                        f"UPDATE segment_performance SET {field} = COALESCE({field},0) + ?, "
                        f"last_updated=? WHERE segment_key=?",
                        (delta, now_iso(), key)
                    )
            await db.commit()

    async def get_segment_performance(self, industry: str = None,
                                       service: str = None) -> List[Dict[str, Any]]:
        query = "SELECT * FROM segment_performance WHERE 1=1"
        params = []
        if industry:
            query += " AND industry LIKE ?"
            params.append(f"%{industry}%")
        if service:
            query += " AND service = ?"
            params.append(service)
        query += " ORDER BY replies_received DESC"

        async with aiosqlite.connect(self.db_path) as db:
            db.row_factory = aiosqlite.Row
            async with db.execute(query, params) as cur:
                rows = await cur.fetchall()
                return [dict(r) for r in rows]

    async def get_top_performing_segments(self, limit: int = 10) -> List[Dict[str, Any]]:
        """Segments ranked by reply rate (min 5 emails sent)."""
        async with aiosqlite.connect(self.db_path) as db:
            db.row_factory = aiosqlite.Row
            async with db.execute("""
                SELECT *,
                    CASE WHEN emails_sent > 0
                         THEN ROUND(CAST(replies_received AS REAL) / emails_sent * 100, 1)
                         ELSE 0 END AS reply_rate
                FROM segment_performance
                WHERE emails_sent >= 5
                ORDER BY reply_rate DESC
                LIMIT ?
            """, (limit,)) as cur:
                rows = await cur.fetchall()
                return [dict(r) for r in rows]

    # ─────────────────────────────────────────────
    # MESSAGE OUTCOMES (performance tracking)
    # ─────────────────────────────────────────────
    async def save_message_outcome(self, message_id: str, lead_id: str, service_angle: str,
                                    industry: str, touch_number: int,
                                    subject_len: int, body_len: int):
        async with aiosqlite.connect(self.db_path) as db:
            await db.execute("""
                INSERT OR IGNORE INTO message_outcomes
                    (id, message_id, lead_id, service_angle, industry, touch_number,
                     subject_len, body_len, created_at)
                VALUES (?,?,?,?,?,?,?,?,?)
            """, (new_id(), message_id, lead_id, service_angle, industry,
                  touch_number, subject_len, body_len, now_iso()))
            await db.commit()

    async def update_message_outcome(self, message_id: str, **updates):
        set_parts = ", ".join(f"{k}=?" for k in updates)
        vals = list(updates.values()) + [message_id]
        async with aiosqlite.connect(self.db_path) as db:
            await db.execute(
                f"UPDATE message_outcomes SET {set_parts} WHERE message_id=?", vals
            )
            await db.commit()

    async def get_message_performance_summary(self, industry: str = None,
                                               service_angle: str = None) -> Dict[str, Any]:
        query = """
            SELECT
                COUNT(*) as total,
                SUM(opened) as total_opened,
                SUM(replied) as total_replied,
                AVG(days_to_reply) as avg_days_to_reply,
                service_angle,
                industry
            FROM message_outcomes
            WHERE 1=1
        """
        params = []
        if industry:
            query += " AND industry LIKE ?"
            params.append(f"%{industry}%")
        if service_angle:
            query += " AND service_angle = ?"
            params.append(service_angle)
        query += " GROUP BY service_angle, industry ORDER BY total_replied DESC"

        async with aiosqlite.connect(self.db_path) as db:
            db.row_factory = aiosqlite.Row
            async with db.execute(query, params) as cur:
                rows = await cur.fetchall()
                return [dict(r) for r in rows]

    # ─────────────────────────────────────────────
    # MEETING OUTCOMES
    # ─────────────────────────────────────────────
    async def save_meeting_outcome(self, meeting_id: str, lead_id: str, industry: str,
                                    services_pitched: List[str], outcome: str,
                                    lost_reason: str = None, won_value: float = None,
                                    won_services: List[str] = None, notes: str = None):
        async with aiosqlite.connect(self.db_path) as db:
            await db.execute("""
                INSERT OR REPLACE INTO meeting_outcomes
                    (id, meeting_id, lead_id, industry, services_pitched, outcome,
                     lost_reason, won_value, won_services, notes, created_at)
                VALUES (?,?,?,?,?,?,?,?,?,?,?)
            """, (
                new_id(), meeting_id, lead_id, industry,
                json.dumps(services_pitched or []), outcome,
                lost_reason, won_value,
                json.dumps(won_services or []) if won_services else None,
                notes, now_iso()
            ))
            await db.commit()

    async def get_meeting_outcome_stats(self) -> Dict[str, Any]:
        async with aiosqlite.connect(self.db_path) as db:
            async with db.execute("""
                SELECT outcome, COUNT(*) as count FROM meeting_outcomes GROUP BY outcome
            """) as cur:
                rows = await cur.fetchall()
                outcomes = {r[0]: r[1] for r in rows}

            async with db.execute("""
                SELECT lost_reason, COUNT(*) as count FROM meeting_outcomes
                WHERE lost_reason IS NOT NULL GROUP BY lost_reason ORDER BY count DESC
            """) as cur:
                rows = await cur.fetchall()
                lost_reasons = {r[0]: r[1] for r in rows}

        return {"by_outcome": outcomes, "lost_reasons": lost_reasons}

    # ─────────────────────────────────────────────
    # OFFER MATCHES
    # ─────────────────────────────────────────────
    async def save_offer_match(self, lead_id: str, primary_service: str,
                                supporting_services: List[str], pitch_angle: str,
                                price_anchor: str, roi_narrative: str,
                                urgency_trigger: str, confidence: int) -> str:
        offer_id = new_id()
        async with aiosqlite.connect(self.db_path) as db:
            await db.execute("""
                INSERT OR REPLACE INTO offer_matches
                    (id, lead_id, primary_service, supporting_services, pitch_angle,
                     price_anchor, roi_narrative, urgency_trigger, confidence, created_at)
                VALUES (?,?,?,?,?,?,?,?,?,?)
            """, (
                offer_id, lead_id, primary_service,
                json.dumps(supporting_services or []),
                pitch_angle, price_anchor, roi_narrative, urgency_trigger,
                confidence, now_iso()
            ))
            await db.execute("UPDATE leads SET offer_match_id=? WHERE id=?",
                             (offer_id, lead_id))
            await db.commit()
        return offer_id

    async def get_offer_match(self, lead_id: str) -> Optional[Dict[str, Any]]:
        async with aiosqlite.connect(self.db_path) as db:
            db.row_factory = aiosqlite.Row
            async with db.execute(
                "SELECT * FROM offer_matches WHERE lead_id=?", (lead_id,)
            ) as cur:
                row = await cur.fetchone()
                if row:
                    d = dict(row)
                    if d.get("supporting_services"):
                        d["supporting_services"] = json.loads(d["supporting_services"])
                    return d
        return None

    # ─────────────────────────────────────────────
    # OBJECTION LIBRARY
    # ─────────────────────────────────────────────
    async def get_objection_response(self, objection_type: str,
                                      industry: str = None) -> Optional[str]:
        async with aiosqlite.connect(self.db_path) as db:
            async with db.execute("""
                SELECT response_template FROM objection_library
                WHERE objection_type = ?
                ORDER BY success_count DESC LIMIT 1
            """, (objection_type,)) as cur:
                row = await cur.fetchone()
                return row[0] if row else None

    async def seed_objection_library(self):
        """Seed initial objection responses if library is empty."""
        async with aiosqlite.connect(self.db_path) as db:
            async with db.execute("SELECT COUNT(*) FROM objection_library") as cur:
                count = (await cur.fetchone())[0]
            if count > 0:
                return

            objections = [
                ("timing", "not right now|bad time|busy|next year|later",
                 "Completely understand — timing is everything. A lot of firms we work with said the same thing, then realised that waiting was costing them enquiries every month. Would a 15-minute look at your current setup still be useful, even just to benchmark where you are?"),
                ("budget", "too expensive|can't afford|no budget|cost",
                 "Fair point — and I'd rather be transparent than waste your time. Our engagements typically pay for themselves within 60-90 days through increased enquiry volume. The question is really about whether your current setup is losing you more than the cost of fixing it. Worth a quick look?"),
                ("competitor", "already using|working with|happy with our agency|have someone",
                 "Good to hear you're already investing in this — most businesses we speak to aren't. Our approach is a bit different: we measure everything down to cost-per-enquiry and we only stay retained if the numbers justify it. Would it make sense to compare notes for 15 minutes, even just to benchmark?"),
                ("in_house", "doing it in-house|have a team|internal|marketing manager",
                 "Makes sense to keep it in-house when you can. What we often find is that in-house teams are great at execution but stretched on the strategy and tooling side — especially attribution tracking and AI lead capture. Would a quick comparison of what we're seeing across similar firms be useful?"),
                ("not_interested", "not interested|remove me|unsubscribe",
                 "No problem at all — I'll make sure you're not contacted again. If you ever want to revisit, you know where we are."),
            ]
            for obj_type, pattern, response in objections:
                await db.execute("""
                    INSERT INTO objection_library
                        (id, objection_type, objection_pattern, response_template, created_at, updated_at)
                    VALUES (?,?,?,?,?,?)
                """, (new_id(), obj_type, pattern, response, now_iso(), now_iso()))
            await db.commit()

    # ─────────────────────────────────────────────
    # PIPELINE HEALTH
    # ─────────────────────────────────────────────
    async def save_pipeline_health(self, health_score: int, bottleneck_stage: str,
                                    stale_count: int, high_intent_count: int,
                                    at_risk_count: int, recommended_actions: List[str],
                                    insights: List[str]):
        async with aiosqlite.connect(self.db_path) as db:
            await db.execute("""
                INSERT INTO pipeline_health
                    (id, snapshot_date, health_score, bottleneck_stage, stale_count,
                     high_intent_count, at_risk_count, recommended_actions, insights, created_at)
                VALUES (?,?,?,?,?,?,?,?,?,?)
            """, (
                new_id(), datetime.utcnow().date().isoformat(),
                health_score, bottleneck_stage, stale_count, high_intent_count,
                at_risk_count, json.dumps(recommended_actions), json.dumps(insights), now_iso()
            ))
            await db.commit()

    async def get_latest_pipeline_health(self) -> Optional[Dict[str, Any]]:
        async with aiosqlite.connect(self.db_path) as db:
            db.row_factory = aiosqlite.Row
            async with db.execute(
                "SELECT * FROM pipeline_health ORDER BY created_at DESC LIMIT 1"
            ) as cur:
                row = await cur.fetchone()
                if row:
                    d = dict(row)
                    for f in ["recommended_actions", "insights"]:
                        if d.get(f):
                            try:
                                d[f] = json.loads(d[f])
                            except Exception:
                                d[f] = []
                    return d
        return None

    async def get_high_intent_leads(self, min_score: int = 65) -> List[Lead]:
        """Leads with high ICP score that haven't been contacted yet."""
        async with aiosqlite.connect(self.db_path) as db:
            db.row_factory = aiosqlite.Row
            async with db.execute("""
                SELECT * FROM leads
                WHERE icp_score >= ? AND stage = 'qualified'
                AND do_not_contact = 0
                AND (locked_by IS NULL OR lock_expires_at < ?)
                ORDER BY icp_score DESC
                LIMIT 50
            """, (min_score, now_iso())) as cur:
                rows = await cur.fetchall()
                return [self._deserialize_lead(dict(r)) for r in rows]
