import os
from dotenv import load_dotenv

load_dotenv()

class Settings:
    # Anthropic
    ANTHROPIC_API_KEY: str = os.getenv("ANTHROPIC_API_KEY", "")
    CLAUDE_MODEL: str = os.getenv("CLAUDE_MODEL", "claude-sonnet-4-6")

    # Database
    DATABASE_PATH: str = os.getenv("DATABASE_PATH", "./data/centflow.db")

    # SMTP (primary email sender)
    SMTP_HOST: str = os.getenv("SMTP_HOST", "smtp.gmail.com")
    SMTP_PORT: int = int(os.getenv("SMTP_PORT", "587"))
    SMTP_USER: str = os.getenv("SMTP_USER", "")
    SMTP_PASSWORD: str = os.getenv("SMTP_PASSWORD", "")
    SMTP_FROM_NAME: str = os.getenv("SMTP_FROM_NAME", "Alex from Centflow")
    SMTP_FROM_EMAIL: str = os.getenv("SMTP_FROM_EMAIL", "")

    # Instantly.ai (alternative sender)
    INSTANTLY_API_KEY: str = os.getenv("INSTANTLY_API_KEY", "")
    INSTANTLY_CAMPAIGN_ID: str = os.getenv("INSTANTLY_CAMPAIGN_ID", "")
    INSTANTLY_WORKSPACE_ID: str = os.getenv("INSTANTLY_WORKSPACE_ID", "")

    # Enrichment APIs
    APOLLO_API_KEY: str = os.getenv("APOLLO_API_KEY", "")
    CLEARBIT_API_KEY: str = os.getenv("CLEARBIT_API_KEY", "")
    HUNTER_API_KEY: str = os.getenv("HUNTER_API_KEY", "")
    PAGESPEED_API_KEY: str = os.getenv("PAGESPEED_API_KEY", "")
    COMPANIES_HOUSE_API_KEY: str = os.getenv("COMPANIES_HOUSE_API_KEY", "")

    # Calendar
    CALENDLY_API_KEY: str = os.getenv("CALENDLY_API_KEY", "")
    CALENDLY_USER_URI: str = os.getenv("CALENDLY_USER_URI", "")
    CALENDLY_LINK: str = os.getenv("CALENDLY_LINK", "https://calendly.com/centflow/discovery")

    # Slack
    SLACK_BOT_TOKEN: str = os.getenv("SLACK_BOT_TOKEN", "")
    SLACK_REVIEW_CHANNEL: str = os.getenv("SLACK_REVIEW_CHANNEL", "centflow-sales-review")

    # Webhook server
    WEBHOOK_HOST: str = os.getenv("WEBHOOK_HOST", "0.0.0.0")
    WEBHOOK_PORT: int = int(os.getenv("WEBHOOK_PORT", "8765"))
    WEBHOOK_SECRET: str = os.getenv("WEBHOOK_SECRET", "centflow-webhook-secret")

    # System controls
    LOG_LEVEL: str = os.getenv("LOG_LEVEL", "INFO")
    HUMAN_APPROVAL_REQUIRED: bool = os.getenv("HUMAN_APPROVAL_REQUIRED", "true").lower() == "true"
    DAILY_OUTREACH_LIMIT: int = int(os.getenv("DAILY_OUTREACH_LIMIT", "50"))
    MAX_SEQUENCE_TOUCHES: int = int(os.getenv("MAX_SEQUENCE_TOUCHES", "5"))
    MIN_HOURS_BETWEEN_TOUCHES: int = int(os.getenv("MIN_HOURS_BETWEEN_TOUCHES", "72"))
    SCRAPE_DELAY_SECONDS: float = float(os.getenv("SCRAPE_DELAY_SECONDS", "2"))

    # V2: Pipeline intelligence thresholds
    STALE_LEAD_DAYS = {            # Days at stage before considered stale
        "lead_found":       2,
        "lead_enriched":    2,
        "qualified":        3,
        "contacted":        5,
        "responded":        2,
        "meeting_booked":   7,
        "proposal_sent":   14,
    }
    HIGH_VALUE_ICP_SCORE: int = int(os.getenv("HIGH_VALUE_ICP_SCORE", "70"))
    REACTIVATION_COOLDOWN_DAYS: int = int(os.getenv("REACTIVATION_COOLDOWN_DAYS", "90"))
    LEARNING_CYCLE_HOURS: int = int(os.getenv("LEARNING_CYCLE_HOURS", "24"))
    OFFER_MATCH_MIN_CONFIDENCE: int = int(os.getenv("OFFER_MATCH_MIN_CONFIDENCE", "60"))
    PIPELINE_INTELLIGENCE_INTERVAL_HOURS: int = int(
        os.getenv("PIPELINE_INTELLIGENCE_INTERVAL_HOURS", "6"))
    ENABLE_MULTI_CHANNEL: bool = os.getenv("ENABLE_MULTI_CHANNEL", "false").lower() == "true"
    LINKEDIN_OUTREACH_ENABLED: bool = os.getenv("LINKEDIN_OUTREACH_ENABLED", "false").lower() == "true"

    @property
    def smtp_configured(self) -> bool:
        return bool(self.SMTP_USER and self.SMTP_PASSWORD)

    @property
    def instantly_configured(self) -> bool:
        return bool(self.INSTANTLY_API_KEY)

    @property
    def apollo_configured(self) -> bool:
        return bool(self.APOLLO_API_KEY)

    @property
    def hunter_configured(self) -> bool:
        return bool(self.HUNTER_API_KEY)

    @property
    def calendly_configured(self) -> bool:
        return bool(self.CALENDLY_API_KEY)

settings = Settings()
