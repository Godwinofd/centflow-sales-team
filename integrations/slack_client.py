"""
Slack Client — human review notifications.

Sends review requests to a Slack channel when:
- A Tier 2 lead needs outreach approval
- A reply needs human handling
- A stale lead needs attention
- A deal is at high-value stage
"""
import httpx
from typing import Optional
from config.settings import settings
from core.logger import get_logger

logger = get_logger("slack")


class SlackClient:
    def __init__(self):
        self.token = settings.SLACK_BOT_TOKEN
        self.channel = settings.SLACK_REVIEW_CHANNEL
        self.client = httpx.AsyncClient(
            base_url="https://slack.com/api",
            headers={"Authorization": f"Bearer {self.token}"},
            timeout=10
        )

    @property
    def available(self) -> bool:
        return bool(self.token)

    async def send_message(self, text: str, blocks: list = None) -> bool:
        if not self.available:
            logger.info(f"[SLACK SIMULATION] {self.channel}: {text[:100]}")
            return True

        try:
            payload = {"channel": self.channel, "text": text}
            if blocks:
                payload["blocks"] = blocks

            resp = await self.client.post("/chat.postMessage", json=payload)
            data = resp.json()
            if data.get("ok"):
                return True
            else:
                logger.error(f"Slack error: {data.get('error')}")
        except Exception as e:
            logger.error(f"Slack send error: {e}")
        return False

    async def notify_review_required(self, lead_name: str, lead_id: str,
                                      reason: str, stage: str,
                                      icp_score: int = 0, preview: str = "") -> bool:
        """Send a human review request to Slack."""
        blocks = [
            {
                "type": "header",
                "text": {"type": "plain_text", "text": "⚠️ Lead Needs Review"}
            },
            {
                "type": "section",
                "fields": [
                    {"type": "mrkdwn", "text": f"*Lead:* {lead_name}"},
                    {"type": "mrkdwn", "text": f"*Stage:* {stage}"},
                    {"type": "mrkdwn", "text": f"*ICP Score:* {icp_score}/100"},
                    {"type": "mrkdwn", "text": f"*Reason:* {reason}"},
                ]
            }
        ]

        if preview:
            blocks.append({
                "type": "section",
                "text": {"type": "mrkdwn", "text": f"*Message Preview:*\n```{preview[:300]}```"}
            })

        blocks.append({
            "type": "actions",
            "elements": [
                {
                    "type": "button",
                    "text": {"type": "plain_text", "text": "✅ Approve"},
                    "style": "primary",
                    "value": f"approve:{lead_id}",
                    "action_id": "approve_lead"
                },
                {
                    "type": "button",
                    "text": {"type": "plain_text", "text": "❌ Reject"},
                    "style": "danger",
                    "value": f"reject:{lead_id}",
                    "action_id": "reject_lead"
                }
            ]
        })

        return await self.send_message(
            text=f"⚠️ Review required: {lead_name} | {reason}",
            blocks=blocks
        )

    async def notify_reply_received(self, lead_name: str, lead_id: str,
                                     intent: str, reply_preview: str) -> bool:
        """Notify when a prospect replies and needs human attention."""
        emoji = {
            "positive": "🎉", "question": "❓", "objection": "⚠️",
            "referral": "🔀", "unclear": "🤔"
        }.get(intent, "📬")

        return await self.send_message(
            text=f"{emoji} Reply from {lead_name} — Intent: {intent}\n{reply_preview[:200]}"
        )

    async def notify_meeting_booked(self, lead_name: str, company: str,
                                     meeting_time: str, meeting_link: str) -> bool:
        return await self.send_message(
            text=f"🗓️ *Meeting booked!*\n{lead_name} ({company})\n{meeting_time}\n{meeting_link}"
        )

    async def send_daily_digest(self, digest_text: str) -> bool:
        return await self.send_message(text=digest_text)
