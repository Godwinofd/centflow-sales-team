"""
Calendly Integration — real meeting scheduling.

Uses Calendly v2 API to:
- List available event types
- Create scheduling links
- Listen for booking webhooks
- Fetch booked meetings
"""
import httpx
from typing import Optional, List
from config.settings import settings
from core.logger import get_logger

logger = get_logger("calendly")


class CalendlyClient:
    BASE_URL = "https://api.calendly.com"

    def __init__(self):
        self.api_key = settings.CALENDLY_API_KEY
        self.user_uri = settings.CALENDLY_USER_URI
        self.booking_link = settings.CALENDLY_LINK
        self.client = httpx.AsyncClient(
            base_url=self.BASE_URL,
            timeout=15,
            headers={"Authorization": f"Bearer {self.api_key}"}
            if self.api_key else {}
        )

    @property
    def available(self) -> bool:
        return bool(self.api_key)

    async def get_event_types(self) -> List[dict]:
        """Fetch available event types for the user."""
        if not self.available:
            return [{"scheduling_url": self.booking_link, "name": "Discovery Call"}]

        try:
            resp = await self.client.get(
                "/event_types",
                params={"user": self.user_uri, "active": True}
            )
            if resp.status_code == 200:
                return resp.json().get("collection", [])
        except Exception as e:
            logger.error(f"Calendly event types error: {e}")

        return [{"scheduling_url": self.booking_link, "name": "Discovery Call"}]

    async def get_booking_link(self, event_type: str = "discovery") -> str:
        """Get the best booking link for a given event type."""
        if not self.available:
            return self.booking_link

        event_types = await self.get_event_types()
        for et in event_types:
            if event_type.lower() in et.get("name", "").lower():
                return et.get("scheduling_url", self.booking_link)

        return self.booking_link

    async def get_scheduled_events(self, min_start_time: str = None,
                                    max_start_time: str = None,
                                    status: str = "active") -> List[dict]:
        """Fetch scheduled events (bookings) from Calendly."""
        if not self.available:
            return []

        try:
            params = {
                "user": self.user_uri,
                "status": status,
                "count": 50,
                "sort": "start_time:asc"
            }
            if min_start_time:
                params["min_start_time"] = min_start_time
            if max_start_time:
                params["max_start_time"] = max_start_time

            resp = await self.client.get("/scheduled_events", params=params)
            if resp.status_code == 200:
                return resp.json().get("collection", [])
        except Exception as e:
            logger.error(f"Calendly events error: {e}")
        return []

    async def get_event_invitees(self, event_uuid: str) -> List[dict]:
        """Get invitees (who booked) for a specific event."""
        if not self.available:
            return []

        try:
            resp = await self.client.get(f"/scheduled_events/{event_uuid}/invitees")
            if resp.status_code == 200:
                return resp.json().get("collection", [])
        except Exception as e:
            logger.error(f"Calendly invitees error: {e}")
        return []

    async def create_webhook_subscription(self, webhook_url: str, events: list = None) -> bool:
        """Register a webhook to receive booking notifications."""
        if not self.available:
            logger.info("Calendly not configured — skipping webhook registration")
            return False

        try:
            events = events or ["invitee.created", "invitee.canceled"]
            resp = await self.client.post(
                "/webhook_subscriptions",
                json={
                    "url": webhook_url,
                    "events": events,
                    "organization": self.user_uri.replace("/users/", "/organizations/"),
                    "user": self.user_uri,
                    "scope": "user"
                }
            )
            success = resp.status_code in [200, 201]
            if success:
                logger.info(f"Calendly webhook registered: {webhook_url}")
            else:
                logger.warning(f"Calendly webhook registration failed: {resp.status_code}")
            return success
        except Exception as e:
            logger.error(f"Calendly webhook error: {e}")
        return False

    def parse_booking_webhook(self, payload: dict) -> Optional[dict]:
        """
        Parse a Calendly webhook payload into a normalized booking dict.
        Called by webhook_server when a booking is received.
        """
        event = payload.get("event", "")
        if event not in ["invitee.created", "invitee.canceled"]:
            return None

        invitee = payload.get("payload", {}).get("invitee", {})
        scheduled_event = payload.get("payload", {}).get("scheduled_event", {})

        return {
            "event_type": event,
            "invitee_name": invitee.get("name", ""),
            "invitee_email": invitee.get("email", ""),
            "invitee_timezone": invitee.get("timezone", ""),
            "start_time": scheduled_event.get("start_time", ""),
            "end_time": scheduled_event.get("end_time", ""),
            "meeting_link": scheduled_event.get("location", {}).get("join_url", ""),
            "event_uuid": scheduled_event.get("uri", "").split("/")[-1],
            "questions_answers": invitee.get("questions_and_answers", []),
            "canceled": event == "invitee.canceled"
        }
