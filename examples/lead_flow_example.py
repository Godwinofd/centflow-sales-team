"""
Complete Lead Flow Examples
============================

This file demonstrates two complete lead flows through the Centflow AI Sales System:

  Flow A: Outbound Cold Lead (sourced via Apollo/Google)
  Flow B: Inbound Warm Lead (from website form)

Each flow shows:
  - The exact agent-to-agent messages (Task objects)
  - The CRM state at each step
  - The decisions made by each agent
  - The guardrail checks triggered
  - The outreach copy generated

Run this file to see a live simulation:
  python examples/lead_flow_example.py
"""
import asyncio
import json
from rich.console import Console
from rich.panel import Panel
from rich.table import Table
from rich.syntax import Syntax
from rich import print as rprint

console = Console()


# ═══════════════════════════════════════════════════════════════
# EXAMPLE AGENT-TO-AGENT MESSAGES (Task objects)
# ═══════════════════════════════════════════════════════════════

EXAMPLE_MESSAGES = {

    "1_lead_created": {
        "from": "lead_sourcing_agent",
        "to": "lead_enrichment_agent",
        "task": {
            "task_type": "enrich_lead",
            "agent_target": "lead_enrichment_agent",
            "lead_id": "abc-123",
            "payload": {
                "company_id": "comp-456",
                "website_url": "https://brightbaskets.co.uk"
            },
            "priority": 5
        },
        "crm_state": {
            "stage": "lead_found",
            "icp_score": 0,
            "enrichment_completeness": 0,
            "pain_point_tags": [],
            "buying_signal_tags": []
        },
        "description": "Lead Sourcing Agent found a UK e-commerce company and triggers Enrichment Agent"
    },

    "2_enrichment_complete": {
        "from": "lead_enrichment_agent",
        "to": "icp_qualification_agent",
        "task": {
            "task_type": "score_lead",
            "agent_target": "icp_qualification_agent",
            "lead_id": "abc-123",
            "payload": {"company_id": "comp-456"},
            "priority": 4
        },
        "crm_state": {
            "stage": "lead_enriched",
            "enrichment_completeness": 82,
            "website_performance_score": 34,
            "pain_point_tags": ["bad_performance", "no_seo", "DIY_website_builder", "no_analytics"],
            "buying_signal_tags": ["has_ecommerce", "right_size_company"],
            "emails_found": ["sarah@brightbaskets.co.uk"],
            "cms": "Wix",
            "pagespeed_mobile": 34
        },
        "description": "Enrichment Agent found: Wix site, 34/100 PageSpeed, no analytics, has e-commerce"
    },

    "3_icp_scored": {
        "from": "icp_qualification_agent",
        "to": "outreach_personalization_agent",
        "task": {
            "task_type": "generate_outreach",
            "agent_target": "outreach_personalization_agent",
            "lead_id": "abc-123",
            "payload": {
                "touch_number": 1,
                "outreach_angle": (
                    "Their Wix site is loading very slowly on mobile (34/100 PageSpeed) "
                    "which is hurting their e-commerce conversion rate. "
                    "They're clearly active in the market but the site is holding them back."
                ),
                "recommended_services": ["website_redesign", "ecommerce_build", "cro"]
            },
            "priority": 3
        },
        "crm_state": {
            "stage": "qualified",
            "icp_score": 78,
            "icp_tier": "tier_1",
            "scoring_rationale": (
                "Strong ICP match: UK e-commerce retailer with £2M revenue and clear "
                "website performance pain. Wix site limits their growth. Decision maker "
                "is the founder with direct purchasing authority."
            ),
            "human_review_required": False,
            "priority": "high"
        },
        "description": "ICP Agent scored 78/100 — Tier 1, auto-approved for outreach"
    },

    "4_outreach_generated": {
        "from": "outreach_personalization_agent",
        "to": "outreach_execution_agent",
        "task": {
            "task_type": "send_outreach",
            "agent_target": "outreach_execution_agent",
            "lead_id": "abc-123",
            "payload": {"message_id": "msg-789"}
        },
        "message_generated": {
            "subject": "Bright Baskets — your checkout is losing you sales",
            "body": (
                "Hi Sarah,\n\n"
                "Ran a quick test on brightbaskets.co.uk — your mobile site scores 34/100 "
                "on Google's speed test, which typically translates to 20-30% of basket "
                "abandonment happening before anyone reaches the checkout.\n\n"
                "We've rebuilt similar Wix e-commerce sites for UK retailers and typically "
                "get them to 85+ within 6 weeks. Happy to share what that looked like for "
                "a homeware brand similar to yours?\n\n"
                "Worth a quick 10-min call if so — no pitch, just the specifics.\n\n"
                "Alex\nCentflow"
            ),
            "personalization_elements": [
                "Specific PageSpeed score (34/100) from real test",
                "Wix platform identified from website analysis",
                "E-commerce / basket abandonment angle specific to their business model",
                "Homeware category reference from website content analysis"
            ],
            "quality_score": 5
        },
        "crm_state": {
            "stage": "qualified",
            "outreach_status": "approved",
            "human_review_required": False
        },
        "description": "Personalization Agent generated a highly specific email referencing real data points"
    },

    "5_outreach_sent": {
        "from": "outreach_execution_agent",
        "to": "follow_up_agent",
        "task": {
            "task_type": "check_followup",
            "agent_target": "follow_up_agent",
            "lead_id": "abc-123",
            "payload": {"next_touch_number": 2},
            "scheduled_for": "2026-03-16T08:00:00"  # 3 days from now
        },
        "guardrails_checked": [
            "check_dnc → ALLOWED",
            "check_already_contacted → ALLOWED (first touch)",
            "check_cooldown → ALLOWED (no previous contact)",
            "check_daily_limit → ALLOWED (12/50 sent today)",
            "check_active_sequence → ALLOWED (touch 1 of 5)"
        ],
        "send_result": {
            "success": True,
            "provider": "instantly",
            "message_id": "inst-abc123xyz"
        },
        "crm_state": {
            "stage": "contacted",
            "sequence_touch_count": 1,
            "last_contact_date": "2026-03-13T09:15:00",
            "next_contact_date": "2026-03-16T08:00:00",
            "next_action_type": "follow_up_2"
        },
        "description": "Email sent via Instantly.ai. Follow-up scheduled for 3 days."
    },

    "6_reply_received": {
        "from": "webhook_server",
        "to": "follow_up_agent",
        "task": {
            "task_type": "classify_reply",
            "agent_target": "follow_up_agent",
            "lead_id": "abc-123",
            "payload": {
                "reply_content": (
                    "Hi Alex, thanks for reaching out. The timing is actually pretty good — "
                    "we've been talking about rebuilding the site for a while. "
                    "Could you send over some examples of what you've done for similar brands? "
                    "And what sort of budget are we talking?"
                ),
                "from_email": "sarah@brightbaskets.co.uk"
            },
            "priority": 1
        },
        "crm_state": {
            "stage": "responded",
        },
        "description": "Reply received via Instantly webhook → immediately classified by Follow-Up Agent"
    },

    "7_reply_classified": {
        "from": "follow_up_agent",
        "to": "appointment_setter_agent",
        "task": {
            "task_type": "set_appointment",
            "agent_target": "appointment_setter_agent",
            "lead_id": "abc-123",
            "payload": {
                "reply_content": "...Hi Alex, thanks for reaching out...",
                "suggested_response": (
                    "Hi Sarah, great to hear — yes, happy to share some examples. "
                    "Rather than me sending a deck that might not be relevant, "
                    "would a quick call work? I can show you exactly what we did "
                    "for a couple of UK homeware e-commerce brands.\n\n"
                    "Grab 15 mins here: https://calendly.com/centflow/discovery\n\nAlex"
                )
            },
            "priority": 1
        },
        "classification": {
            "intent": "positive",
            "confidence": 88,
            "summary": "Prospect is interested and ready to learn more — asking for examples and budget",
            "requires_human": False,
            "next_action": "book_meeting"
        },
        "description": "Follow-Up Agent classified: POSITIVE (88% confidence) → routes to Appointment Setter"
    },

    "8_meeting_booked": {
        "from": "webhook_server",
        "to": "appointment_setter_agent",
        "event": "calendly.invitee.created",
        "booking": {
            "invitee_name": "Sarah Johnson",
            "invitee_email": "sarah@brightbaskets.co.uk",
            "start_time": "2026-03-18T10:00:00Z",
            "end_time": "2026-03-18T10:30:00Z",
            "meeting_link": "https://meet.google.com/abc-xyz-123",
            "event_uuid": "event-uuid-here"
        },
        "crm_state": {
            "stage": "meeting_booked",
            "meeting_status": "scheduled"
        },
        "meeting_brief_generated": {
            "company_summary": "Bright Baskets is a UK homeware e-commerce brand selling "
                               "sustainable storage products. Founded 2019, ~15 employees, "
                               "est. £2M revenue.",
            "contact_summary": "Sarah Johnson, Co-Founder. Has direct purchasing authority. "
                               "Active on LinkedIn. Previously in retail management.",
            "pain_points": [
                "Wix site with 34/100 mobile PageSpeed",
                "No Google Analytics — flying blind on conversion data",
                "E-commerce running on Wix which limits customisation",
                "No content marketing strategy",
                "No structured data / SEO foundation"
            ],
            "recommended_services": ["website_redesign", "ecommerce_build", "seo_retainer"],
            "buying_signals": ["has_ecommerce", "right_size_company"],
            "suggested_questions": [
                "What does your current conversion rate look like — do you track that?",
                "Is Wix something you chose or something you inherited? What are the main frustrations?",
                "What's driving the timing — is there a specific moment you want the new site live by?",
                "Who else is involved in a decision like this?",
                "What does success look like 12 months after a new site launches?"
            ],
            "things_to_listen_for": [
                "Mentions of a specific timeline (replatform urgency)",
                "How much they know about their own conversion rate (analytics maturity)",
                "Whether they're comparing agencies (competitive situation)",
                "Whether they have a budget figure in mind"
            ]
        },
        "description": "Calendly webhook received — meeting booked, brief auto-generated for AE"
    }
}


# ═══════════════════════════════════════════════════════════════
# GUARDRAIL CHECK EXAMPLES
# ═══════════════════════════════════════════════════════════════

GUARDRAIL_EXAMPLES = [
    {
        "scenario": "Duplicate email in CRM",
        "input": {"email": "sarah@brightbaskets.co.uk", "domain": "brightbaskets.co.uk"},
        "result": "BLOCKED [duplicate_email]: Email already in CRM (lead:abc-123, stage:contacted)",
        "action": "Skip — do not create duplicate lead"
    },
    {
        "scenario": "Domain already in active sequence",
        "input": {"domain": "brightbaskets.co.uk"},
        "result": "BLOCKED [duplicate_domain]: Active lead at domain already exists",
        "action": "Skip — existing lead still in pipeline"
    },
    {
        "scenario": "Cooldown period active",
        "input": {"lead_id": "abc-123", "channel": "email"},
        "result": "BLOCKED [cooldown]: Cooldown active: 48.3h remaining before next touch",
        "action": "Skip — will retry when scheduled_for time is reached"
    },
    {
        "scenario": "Daily limit reached",
        "input": {"channel": "email"},
        "result": "BLOCKED [daily_limit]: Daily limit reached (50/50)",
        "action": "Reschedule for tomorrow at 8:00 AM"
    },
    {
        "scenario": "Lead unsubscribed",
        "input": {"lead_id": "xyz-789"},
        "result": "BLOCKED [dnc_lead]: Lead is marked Do Not Contact",
        "action": "Cancel all pending tasks for this lead, never contact again"
    },
    {
        "scenario": "Fuzzy duplicate detected",
        "input": {"full_name": "S. Johnson", "domain": "brightbaskets.co.uk"},
        "result": "BLOCKED [fuzzy_duplicate]: Likely same person as lead abc-123: 'S. Johnson' ≈ 'Sarah Johnson' (similarity: 83%)",
        "action": "Skip — merge or flag for manual review"
    },
    {
        "scenario": "Competitor company",
        "input": {"company_name": "Digital Boost Web Agency", "industry": "web design agency"},
        "result": "BLOCKED [competitor]: Possible competitor: Digital Boost Web Agency",
        "action": "Disqualify immediately"
    },
    {
        "scenario": "Clean lead — all checks pass",
        "input": {"email": "mark@newretailco.co.uk", "domain": "newretailco.co.uk",
                  "company_name": "New Retail Co", "industry": "e-commerce"},
        "result": "ALLOWED: All checks passed",
        "action": "Proceed to enrichment"
    }
]


# ═══════════════════════════════════════════════════════════════
# OUTREACH COPY EXAMPLES (per touch)
# ═══════════════════════════════════════════════════════════════

OUTREACH_EXAMPLES = {
    "touch_1_cold": {
        "context": "First cold email to e-commerce brand with slow Wix site",
        "subject": "Bright Baskets — your checkout is losing you sales",
        "body": """Hi Sarah,

Ran a quick test on brightbaskets.co.uk — your mobile site scores 34/100 on Google's speed test, which typically means 20-30% of shoppers abandon before reaching checkout.

We've rebuilt Wix e-commerce sites for UK homeware brands and typically get them to 85+ within 6 weeks.

Worth a quick 10-min call to see if the numbers make sense for you?

Alex
Centflow"""
    },

    "touch_2_insight": {
        "context": "Follow-up #2 — adding value with a relevant industry insight",
        "subject": "Quick question about Bright Baskets",
        "body": """Hi Sarah,

Just following up — wanted to add something useful rather than just nudge.

Google's latest Core Web Vitals update last month pushed mobile performance even higher as a ranking factor for e-commerce. Sites below 50/100 are now seeing 15-20% organic traffic decline on average.

For a homeware store with your product range, that's significant lost revenue per month from organic alone.

Happy to show you what fixing that looks like in practice — takes 20 minutes to walk through.

Alex"""
    },

    "touch_3_case_study": {
        "context": "Follow-up #3 — relevant case study",
        "subject": "What happened when Pebble Home left Wix",
        "body": """Hi Sarah,

Third and final follow-up from me.

Quick story: Pebble Home (UK homeware, similar size to Bright Baskets) moved off Wix last year. Within 8 weeks of launch: mobile PageSpeed went 31→91, organic traffic up 34%, average order value up 18% due to better checkout UX.

Not suggesting your results would be identical — but the direction tends to be consistent.

If the timing isn't right, completely understand. If it is, 15 mins on a call would answer most questions.

Alex
Centflow"""
    },

    "touch_4_different_angle": {
        "context": "Follow-up #4 — completely different angle",
        "subject": "Quick question",
        "body": """Hi Sarah,

Different question from my previous notes — are you planning to run any paid social or Google Shopping campaigns this year?

Reason I ask: with your current site speed, any paid traffic you send is losing 30-40% of its conversion potential before people even load the page properly. The ad spend gets wasted upstream.

Might be useful context regardless of whether we work together.

Alex"""
    },

    "touch_5_breakup": {
        "context": "Break-up email — final touch",
        "subject": "Closing the loop",
        "body": """Hi Sarah,

I'll stop nudging after this one — clearly the timing isn't right and I don't want to be a nuisance.

If you're ever revisiting the website in the future, happy to reconnect then.

One last thing in case it's useful: Google's free PageSpeed test at pagespeed.web.dev will always show you where the site stands.

Best of luck with the summer season.

Alex
Centflow"""
    }
}


# ═══════════════════════════════════════════════════════════════
# LIVE DEMO RUNNER
# ═══════════════════════════════════════════════════════════════

async def run_flow_a_demo():
    """Demonstrate Flow A: Cold outbound lead."""
    console.print(Panel(
        "[bold cyan]FLOW A: Cold Outbound Lead[/bold cyan]\n"
        "Sarah Johnson, Co-Founder at Bright Baskets (brightbaskets.co.uk)\n"
        "Sourced via Apollo → Enriched → Scored 78/100 → Outreach → Reply → Meeting",
        title="📋 Lead Flow Demonstration"
    ))

    for step_key, step in EXAMPLE_MESSAGES.items():
        console.print(f"\n[bold]Step {step_key}: {step['description']}[/bold]")
        console.print(f"[dim]{step['from']} → {step['to']}[/dim]")

        # Show task
        task_json = json.dumps(step["task"], indent=2)
        console.print(Syntax(task_json, "json", theme="monokai", line_numbers=False))

        # Show CRM state change
        if "crm_state" in step:
            table = Table(show_header=False, box=None, padding=(0, 2))
            table.add_column("Field", style="cyan")
            table.add_column("Value", style="white")
            for k, v in step["crm_state"].items():
                table.add_row(k, str(v)[:80])
            console.print(Panel(table, title="CRM State", border_style="dim"))

        # Show outreach copy if present
        if "message_generated" in step:
            msg = step["message_generated"]
            console.print(Panel(
                f"[bold]Subject:[/bold] {msg['subject']}\n\n"
                f"{msg['body']}\n\n"
                f"[dim]Personalization: {', '.join(msg['personalization_elements'][:2])}...[/dim]",
                title="✉️ Generated Email",
                border_style="green"
            ))

        if "guardrails_checked" in step:
            console.print("[dim]Guardrails: " + " | ".join(step["guardrails_checked"]) + "[/dim]")

        if "meeting_brief_generated" in step:
            brief = step["meeting_brief_generated"]
            console.print(Panel(
                f"[bold]Pain Points:[/bold]\n" +
                "\n".join(f"  • {p}" for p in brief["pain_points"]) +
                f"\n\n[bold]Discovery Questions:[/bold]\n" +
                "\n".join(f"  {i+1}. {q}" for i, q in enumerate(brief["suggested_questions"])),
                title="📋 AE Meeting Brief",
                border_style="yellow"
            ))

        await asyncio.sleep(0.3)

    console.print("\n[bold green]✓ Flow A Complete — Lead moved from cold prospect to booked meeting[/bold green]")


async def run_guardrails_demo():
    """Show all guardrail scenarios."""
    console.print(Panel(
        "[bold red]GUARDRAILS DEMONSTRATION[/bold red]\n"
        "Every outreach action is blocked unless ALL these checks pass.",
        title="🛡️ Dedup & Safety Checks"
    ))

    table = Table(title="Guardrail Scenarios", border_style="red", show_lines=True)
    table.add_column("Scenario", style="white", width=30)
    table.add_column("Result", width=50)
    table.add_column("Action", style="dim", width=30)

    for example in GUARDRAIL_EXAMPLES:
        color = "green" if "ALLOWED" in example["result"] else "red"
        table.add_row(
            example["scenario"],
            f"[{color}]{example['result'][:60]}[/{color}]",
            example["action"]
        )

    console.print(table)


async def show_outreach_sequence():
    """Show the full 5-touch outreach sequence."""
    console.print(Panel(
        "[bold]COMPLETE 5-TOUCH OUTREACH SEQUENCE[/bold]\n"
        "Bright Baskets — Sarah Johnson — No replies through touch 4",
        title="📧 Outreach Sequence"
    ))

    touch_labels = {
        "touch_1_cold": ("Day 0", "First touch"),
        "touch_2_insight": ("Day 3", "Value-add follow-up"),
        "touch_3_case_study": ("Day 10", "Case study"),
        "touch_4_different_angle": ("Day 17", "Different angle"),
        "touch_5_breakup": ("Day 25", "Break-up email"),
    }

    for key, (day, label) in touch_labels.items():
        msg = OUTREACH_EXAMPLES[key]
        console.print(f"\n[bold cyan]{day} — {label}[/bold cyan]")
        console.print(Panel(
            f"[bold]Subject:[/bold] {msg['subject']}\n\n{msg['body']}",
            title=f"Touch: {key.replace('_', ' ').title()}",
            border_style="blue"
        ))
        await asyncio.sleep(0.2)


if __name__ == "__main__":
    async def main():
        console.print("\n[bold]═══ CENTFLOW AI SALES SYSTEM — EXAMPLE FLOWS ═══[/bold]\n")

        choice = console.input(
            "[cyan]Show: [1] Full lead flow  [2] Guardrails  [3] Outreach sequence  [4] All\n> [/cyan]"
        ).strip()

        if choice in ["1", "4"]:
            await run_flow_a_demo()
        if choice in ["2", "4"]:
            await run_guardrails_demo()
        if choice in ["3", "4"]:
            await show_outreach_sequence()

    asyncio.run(main())
