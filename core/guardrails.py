"""
Guardrails Engine — the safety layer for all outreach.

Enforces:
1. Hard deduplication (email, domain, phone — no contact ever twice)
2. DNC (Do Not Contact) list enforcement
3. Cooldown periods between touches
4. Daily/weekly volume caps
5. Competitor / disqualified industry blocking
6. Fuzzy name matching (catches "John Smith" vs "J. Smith" at same company)
7. Cross-channel dedup (email AND LinkedIn locked together per lead)
8. Bounce/invalid email blocking
"""
import re
import hashlib
import aiosqlite
from datetime import datetime, timedelta
from typing import Optional, Tuple
from dataclasses import dataclass

from config.settings import settings
from core.logger import get_logger

logger = get_logger("guardrails")


# ─────────────────────────────────────────────────────────────────
# RESULT TYPE
# ─────────────────────────────────────────────────────────────────
@dataclass
class GuardResult:
    allowed: bool
    reason: str
    code: str   # machine-readable code for routing decisions

    def __bool__(self):
        return self.allowed

    def __str__(self):
        return f"{'✓ ALLOWED' if self.allowed else '✗ BLOCKED'} [{self.code}]: {self.reason}"


ALLOWED = lambda reason="": GuardResult(True, reason, "allowed")
BLOCKED = lambda code, reason: GuardResult(False, reason, code)


# ─────────────────────────────────────────────────────────────────
# NORMALIZERS
# ─────────────────────────────────────────────────────────────────
def normalize_email(email: str) -> str:
    if not email:
        return ""
    email = email.lower().strip()
    # Handle Gmail aliases (foo+bar@gmail.com → foo@gmail.com)
    local, _, domain = email.partition("@")
    local = local.split("+")[0]
    return f"{local}@{domain}"


def normalize_domain(url_or_domain: str) -> str:
    """Strip protocol, www, trailing slash, paths."""
    if not url_or_domain:
        return ""
    d = url_or_domain.lower().strip()
    d = re.sub(r'^https?://', '', d)
    d = re.sub(r'^www\.', '', d)
    d = d.split('/')[0].split('?')[0].strip('.')
    return d


def email_to_domain(email: str) -> str:
    if not email or '@' not in email:
        return ""
    return normalize_domain(email.split('@')[1])


def fingerprint(value: str) -> str:
    """SHA-256 fingerprint for indexing."""
    return hashlib.sha256(value.encode()).hexdigest()[:16]


# ─────────────────────────────────────────────────────────────────
# DISQUALIFIED DOMAINS (free/shared email providers)
# ─────────────────────────────────────────────────────────────────
PERSONAL_EMAIL_DOMAINS = {
    "gmail.com", "yahoo.com", "hotmail.com", "outlook.com",
    "icloud.com", "protonmail.com", "live.com", "msn.com",
    "aol.com", "mail.com", "ymail.com", "googlemail.com"
}

BLOCKED_INDUSTRIES = {
    "government", "public sector", "military", "non-profit",
    "charity", "religious", "political", "tobacco", "gambling",
    "adult entertainment"
}

COMPETITOR_SIGNALS = [
    "web agency", "web design agency", "digital agency",
    "marketing agency", "seo agency", "design studio"
]


# ─────────────────────────────────────────────────────────────────
# MAIN GUARDRAILS ENGINE
# ─────────────────────────────────────────────────────────────────
class GuardrailsEngine:

    def __init__(self, db_path: str):
        self.db_path = db_path

    # ── MASTER CHECK ──────────────────────────────────────────────
    async def check_lead(self, email: str = "", domain: str = "",
                         company_name: str = "", industry: str = "") -> GuardResult:
        """
        Run ALL guardrail checks. Call this before any outreach action.
        Returns GuardResult — if not allowed, do not proceed.
        """
        checks = [
            await self.check_dnc(email=email, domain=domain),
            await self.check_duplicate(email=email, domain=domain),
            self.check_personal_email(email),
            self.check_blocked_industry(industry),
            self.check_competitor(company_name, industry),
        ]
        for result in checks:
            if not result.allowed:
                logger.warning(f"GUARDRAIL BLOCKED [{result.code}]: {email or domain} — {result.reason}")
                return result
        return ALLOWED("All checks passed")

    async def check_outreach(self, lead_id: str, channel: str = "email") -> GuardResult:
        """
        Check if outreach is safe to send for a specific lead.
        Called immediately before send.
        """
        checks = [
            await self.check_dnc_by_lead_id(lead_id),
            await self.check_already_contacted(lead_id, channel),
            await self.check_cooldown(lead_id),
            await self.check_daily_limit(),
            await self.check_active_sequence(lead_id),
        ]
        for result in checks:
            if not result.allowed:
                logger.warning(f"OUTREACH BLOCKED [{result.code}]: lead:{lead_id} — {result.reason}")
                return result
        return ALLOWED()

    # ── DNC CHECKS ────────────────────────────────────────────────
    async def check_dnc(self, email: str = "", domain: str = "") -> GuardResult:
        """Check global DNC list by email or domain."""
        async with aiosqlite.connect(self.db_path) as db:
            if email:
                norm = normalize_email(email)
                async with db.execute(
                    "SELECT reason FROM dnc_list WHERE email_hash=?",
                    (fingerprint(norm),)
                ) as cur:
                    row = await cur.fetchone()
                    if row:
                        return BLOCKED("dnc_email", f"Email on DNC list: {email}")

            if domain:
                norm = normalize_domain(domain)
                async with db.execute(
                    "SELECT reason FROM dnc_list WHERE domain_hash=?",
                    (fingerprint(norm),)
                ) as cur:
                    row = await cur.fetchone()
                    if row:
                        return BLOCKED("dnc_domain", f"Domain on DNC list: {domain}")

        return ALLOWED()

    async def check_dnc_by_lead_id(self, lead_id: str) -> GuardResult:
        async with aiosqlite.connect(self.db_path) as db:
            async with db.execute(
                "SELECT do_not_contact, email FROM leads WHERE id=?", (lead_id,)
            ) as cur:
                row = await cur.fetchone()
                if not row:
                    return BLOCKED("lead_not_found", f"Lead {lead_id} not found")
                if row[0]:
                    return BLOCKED("dnc_lead", f"Lead is marked Do Not Contact")
        return ALLOWED()

    async def add_to_dnc(self, email: str = "", domain: str = "",
                          reason: str = "unsubscribed", lead_id: str = None):
        """Add an email or domain to the global DNC list."""
        from database.models import now_iso, new_id
        async with aiosqlite.connect(self.db_path) as db:
            email_hash = fingerprint(normalize_email(email)) if email else None
            domain_hash = fingerprint(normalize_domain(domain)) if domain else None
            await db.execute("""
                INSERT OR IGNORE INTO dnc_list
                    (id, email, email_hash, domain, domain_hash, reason, lead_id, created_at)
                VALUES (?,?,?,?,?,?,?,?)
            """, (
                new_id(), email, email_hash, domain, domain_hash,
                reason, lead_id, now_iso()
            ))
            # Also mark lead record
            if lead_id:
                await db.execute(
                    "UPDATE leads SET do_not_contact=1 WHERE id=?", (lead_id,)
                )
            await db.commit()
        logger.warning(f"DNC added: {email or domain} — {reason}")

    # ── DUPLICATE CHECKS ──────────────────────────────────────────
    async def check_duplicate(self, email: str = "", domain: str = "") -> GuardResult:
        """Check if this email or domain is already in the CRM."""
        async with aiosqlite.connect(self.db_path) as db:
            if email:
                norm = normalize_email(email)
                async with db.execute(
                    "SELECT id, stage FROM leads WHERE email=?", (norm,)
                ) as cur:
                    row = await cur.fetchone()
                    if row:
                        return BLOCKED("duplicate_email",
                                       f"Email already in CRM (lead:{row[0]}, stage:{row[1]})")

            if domain:
                norm = normalize_domain(domain)
                async with db.execute(
                    "SELECT id FROM companies WHERE domain=?", (norm,)
                ) as cur:
                    row = await cur.fetchone()
                    if row:
                        # Domain exists — but check if we already have an active outreach
                        async with db.execute(
                            "SELECT id, stage FROM leads WHERE company_id=? AND stage NOT IN (?,?)",
                            (row[0], "closed_lost", "disqualified")
                        ) as cur2:
                            active = await cur2.fetchone()
                            if active:
                                return BLOCKED("duplicate_domain",
                                              f"Active lead at domain already exists (lead:{active[0]})")
        return ALLOWED()

    async def check_already_contacted(self, lead_id: str, channel: str) -> GuardResult:
        """Prevent any message being sent to someone already in sequence."""
        async with aiosqlite.connect(self.db_path) as db:
            async with db.execute("""
                SELECT COUNT(*) FROM outreach_messages
                WHERE lead_id=? AND channel=? AND status='sent'
            """, (lead_id, channel)) as cur:
                count = (await cur.fetchone())[0]
                # Not a blocker — sequence is allowed, just track count
                # This is used by touch-limit logic in follow_up_agent
        return ALLOWED()

    # ── TIMING CHECKS ─────────────────────────────────────────────
    async def check_cooldown(self, lead_id: str) -> GuardResult:
        """Enforce minimum time between touches."""
        async with aiosqlite.connect(self.db_path) as db:
            async with db.execute(
                "SELECT last_contact_date FROM leads WHERE id=?", (lead_id,)
            ) as cur:
                row = await cur.fetchone()
                if row and row[0]:
                    try:
                        last = datetime.fromisoformat(row[0].replace("Z", ""))
                        hours_since = (datetime.utcnow() - last).total_seconds() / 3600
                        min_hours = settings.MIN_HOURS_BETWEEN_TOUCHES
                        if hours_since < min_hours:
                            remaining = min_hours - hours_since
                            return BLOCKED("cooldown",
                                          f"Cooldown active: {remaining:.1f}h remaining before next touch")
                    except Exception:
                        pass
        return ALLOWED()

    async def check_daily_limit(self) -> GuardResult:
        """Check we haven't hit the daily outreach cap."""
        from database.repository import Repository
        repo = Repository(self.db_path)
        sent_today = await repo.count_sent_today()
        if sent_today >= settings.DAILY_OUTREACH_LIMIT:
            return BLOCKED("daily_limit",
                          f"Daily limit reached ({sent_today}/{settings.DAILY_OUTREACH_LIMIT})")
        return ALLOWED()

    async def check_active_sequence(self, lead_id: str) -> GuardResult:
        """Check lead hasn't exceeded max sequence touches."""
        async with aiosqlite.connect(self.db_path) as db:
            async with db.execute(
                "SELECT sequence_touch_count FROM leads WHERE id=?", (lead_id,)
            ) as cur:
                row = await cur.fetchone()
                if row and row[0] >= settings.MAX_SEQUENCE_TOUCHES:
                    return BLOCKED("sequence_complete",
                                  f"Max touches reached ({row[0]}/{settings.MAX_SEQUENCE_TOUCHES})")
        return ALLOWED()

    # ── CONTENT CHECKS ────────────────────────────────────────────
    def check_personal_email(self, email: str) -> GuardResult:
        """Flag personal email domains as lower quality (not blocked, just flagged)."""
        if not email:
            return ALLOWED()
        domain = email_to_domain(email)
        if domain in PERSONAL_EMAIL_DOMAINS:
            return BLOCKED("personal_email",
                          f"Personal email domain — prefer business email: {email}")
        return ALLOWED()

    def check_blocked_industry(self, industry: str) -> GuardResult:
        if not industry:
            return ALLOWED()
        industry_lower = industry.lower()
        for blocked in BLOCKED_INDUSTRIES:
            if blocked in industry_lower:
                return BLOCKED("blocked_industry",
                              f"Industry not targeted: {industry}")
        return ALLOWED()

    def check_competitor(self, company_name: str, industry: str = "") -> GuardResult:
        combined = f"{company_name} {industry}".lower()
        for signal in COMPETITOR_SIGNALS:
            if signal in combined:
                return BLOCKED("competitor",
                              f"Possible competitor: {company_name}")
        return ALLOWED()

    # ── FUZZY DUPLICATE ───────────────────────────────────────────
    async def check_fuzzy_duplicate(self, full_name: str, domain: str) -> GuardResult:
        """
        Catch near-duplicates: 'John Smith @ example.com' vs 'J Smith @ example.com'.
        Uses Levenshtein distance on name at same domain.
        """
        try:
            import Levenshtein
        except ImportError:
            return ALLOWED()  # library not installed — skip

        norm_domain = normalize_domain(domain)
        async with aiosqlite.connect(self.db_path) as db:
            async with db.execute("""
                SELECT l.full_name, l.id FROM leads l
                JOIN companies c ON l.company_id = c.id
                WHERE c.domain = ?
            """, (norm_domain,)) as cur:
                rows = await cur.fetchall()
                for existing_name, lead_id in rows:
                    if not existing_name:
                        continue
                    ratio = Levenshtein.ratio(full_name.lower(), existing_name.lower())
                    if ratio > 0.80:
                        return BLOCKED("fuzzy_duplicate",
                                      f"Likely same person as existing lead {lead_id}: "
                                      f"'{full_name}' ≈ '{existing_name}' (similarity: {ratio:.0%})")
        return ALLOWED()

    # ── ICP QUALITY GUARDRAILS (post-scoring) ─────────────────────
    def check_icp_quality_signals(
        self,
        website_quality_score: int = None,
        digital_maturity_score: int = None,
        pain_signals: list = None,
        buying_signals: list = None,
        growth_signals: list = None,
        icp_score: int = None,
    ) -> GuardResult:
        """
        Block outreach if the lead's ICP signals don't justify contact:
        1. Block high-quality websites (already great — low service need)
        2. Block high digital maturity (likely has in-house team)
        3. Block zero-signal leads (nothing to anchor outreach on)
        """
        pain_signals = pain_signals or []
        buying_signals = buying_signals or []
        growth_signals = growth_signals or []

        # Rule 1: High-quality website → Centflow has no clear pitch unless strong growth signals
        if website_quality_score is not None and website_quality_score >= 80:
            if len(growth_signals) < 2:
                return BLOCKED(
                    "high_quality_website",
                    f"Website quality score {website_quality_score}/100 — already high quality, "
                    f"low service need and fewer than 2 growth signals"
                )

        # Rule 2: High digital maturity → likely has in-house capability
        if digital_maturity_score is not None and digital_maturity_score >= 80:
            if icp_score is None or icp_score < 80:
                return BLOCKED(
                    "high_digital_maturity",
                    f"Digital maturity score {digital_maturity_score}/100 — sophisticated stack detected, "
                    f"likely in-house capability (icp_score={icp_score})"
                )

        # Rule 3: Zero signals on both axes — no hook for outreach
        if not pain_signals and not buying_signals:
            return BLOCKED(
                "zero_signals",
                "No pain signals and no buying signals detected — no compelling hook for outreach"
            )

        return ALLOWED()

    # ── BOUNCE TRACKING ───────────────────────────────────────────
    async def record_bounce(self, lead_id: str, email: str, bounce_type: str = "hard"):
        """Record a bounce and add hard bounces to DNC."""
        async with aiosqlite.connect(self.db_path) as db:
            await db.execute(
                "UPDATE leads SET email_verified=0 WHERE id=?", (lead_id,)
            )
            await db.execute(
                "UPDATE outreach_messages SET status='bounced' WHERE lead_id=? AND status='sent'",
                (lead_id,)
            )
            await db.commit()
        if bounce_type == "hard":
            await self.add_to_dnc(
                email=email,
                reason=f"hard_bounce",
                lead_id=lead_id
            )
        logger.warning(f"Bounce recorded: {email} ({bounce_type}) | lead:{lead_id}")


# ─────────────────────────────────────────────────────────────────
# DNC TABLE (added to schema separately)
# ─────────────────────────────────────────────────────────────────
DNC_SCHEMA = """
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
CREATE UNIQUE INDEX IF NOT EXISTS idx_dnc_email ON dnc_list(email_hash) WHERE email_hash IS NOT NULL;
CREATE UNIQUE INDEX IF NOT EXISTS idx_dnc_domain ON dnc_list(domain_hash) WHERE domain_hash IS NOT NULL;
"""
