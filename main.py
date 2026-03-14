"""
Centflow AI Sales System — Main CLI Entry Point

Run  python main.py guide  for a full system explanation and workflow recipes.

Quick reference:
  python main.py guide                          # Full system guide + workflow recipes
  python main.py run                            # Start fully autonomous system
  python main.py run-campaigns                  # Run outbound campaigns (source→send)
  python main.py pipeline                       # Show pipeline status
  python main.py leads                          # List all leads
  python main.py lead-detail <lead_id>          # Full profile for one lead
  python main.py assets <lead_id>               # Value assets generated for a lead
  python main.py report                         # Analytics report
  python main.py campaign                       # Start a targeted campaign
  python main.py inbound                        # Process an inbound lead
  python main.py simulate-reply <lead_id>       # Simulate a prospect reply
  python main.py approve <lead_id>              # Approve lead for outreach
  python main.py digest                         # Daily pipeline digest
  python main.py status                         # Live system health
"""
import sys
import asyncio
import typer
from rich.console import Console

# Force UTF-8 output on Windows to support Unicode/emoji in terminal
if sys.stdout.encoding and sys.stdout.encoding.lower() != 'utf-8':
    sys.stdout.reconfigure(encoding='utf-8', errors='replace')
if sys.stderr.encoding and sys.stderr.encoding.lower() != 'utf-8':
    sys.stderr.reconfigure(encoding='utf-8', errors='replace')
from rich.table import Table
from rich.panel import Panel
from rich import print as rprint
from typing import Optional

app = typer.Typer(help="Centflow AI Sales System")
console = Console()



def get_repo():
    from database.repository import Repository
    return Repository()


def get_all_agents(repo):
    from agents.orchestrator_agent import OrchestratorAgent
    from agents.lead_sourcing_agent import LeadSourcingAgent
    from agents.lead_enrichment_agent import LeadEnrichmentAgent
    from agents.icp_qualification_agent import ICPQualificationAgent
    from agents.outreach_personalization_agent import OutreachPersonalizationAgent
    from agents.outreach_execution_agent import OutreachExecutionAgent
    from agents.follow_up_agent import FollowUpAgent
    from agents.appointment_setter_agent import AppointmentSetterAgent
    from agents.crm_manager_agent import CRMManagerAgent
    from agents.analytics_agent import AnalyticsAgent

    return [
        OrchestratorAgent(repo),
        LeadSourcingAgent(repo),
        LeadEnrichmentAgent(repo),
        ICPQualificationAgent(repo),
        OutreachPersonalizationAgent(repo),
        OutreachExecutionAgent(repo),
        FollowUpAgent(repo),
        AppointmentSetterAgent(repo),
        CRMManagerAgent(repo),
        AnalyticsAgent(repo),
    ]


async def _init():
    repo = get_repo()
    await repo.init_db()
    return repo


# ─────────────────────────────────────────────
# RUN — full autonomous system
# ─────────────────────────────────────────────
@app.command()
def run(
    poll_interval: float = typer.Option(3.0, help="Seconds between task polls per worker"),
    no_dashboard: bool = typer.Option(False, "--no-dashboard", help="Disable live dashboard"),
    no_webhook: bool = typer.Option(False, "--no-webhook", help="Disable webhook server"),
    webhook_port: int = typer.Option(8080, help="Webhook server port"),
):
    """Start the full autonomous AI sales system (scheduler + workers + monitor + dashboard)."""
    async def _run():
        from database.repository import Repository
        from core.system import CentflowSystem

        repo = Repository()
        system = CentflowSystem(
            repo=repo,
            enable_dashboard=not no_dashboard,
            enable_webhook=not no_webhook,
            webhook_port=webhook_port,
            poll_interval=poll_interval,
        )
        try:
            await system.run()
        except KeyboardInterrupt:
            pass

    asyncio.run(_run())


# ─────────────────────────────────────────────
# STATUS — live system status snapshot
# ─────────────────────────────────────────────
@app.command()
def status():
    """Show current system health, workers, and alerts."""
    async def _run():
        import json
        from database.repository import Repository
        from core.monitor import Monitor
        from core.worker import WorkerPool

        repo = Repository()
        await repo.init_db()

        # Build a temporary monitor to pull DB-backed metrics
        monitor = Monitor(repo)
        await monitor._collect_metrics()

        health = monitor.get_health_summary()

        sys_status = health.get("status", "unknown")
        color = {"healthy": "green", "degraded": "yellow", "critical": "red"}.get(sys_status, "white")
        console.print(Panel(
            f"Status: [{color}]{sys_status.upper()}[/{color}]   "
            f"Uptime: {health.get('uptime_minutes', 0)}m",
            title="Centflow System Health"
        ))

        # Pipeline
        pipeline = health.get("pipeline", {})
        if pipeline:
            table = Table(title="Pipeline", border_style="magenta")
            table.add_column("Stage", style="cyan")
            table.add_column("Count", justify="right")
            for stage, count in pipeline.items():
                if count:
                    table.add_row(stage, str(count))
            console.print(table)

        # Outreach today
        ot = health.get("outreach_today", {})
        console.print(
            f"\n[bold]Outreach today:[/bold] "
            f"Sent {ot.get('sent', 0)} | "
            f"Opened {ot.get('opened', 0)} ({ot.get('open_rate', '0%')}) | "
            f"Replied {ot.get('replied', 0)} ({ot.get('reply_rate', '0%')}) | "
            f"Daily limit: {ot.get('daily_limit_pct', '0%')}"
        )

        # Alerts
        alerts = health.get("alerts", {})
        if alerts.get("critical") or alerts.get("warnings"):
            console.print(
                f"\n[bold red]Alerts:[/bold red] "
                f"{alerts.get('critical', 0)} critical, "
                f"{alerts.get('warnings', 0)} warnings"
            )
            for a in alerts.get("recent", []):
                lvl = a.get("level", "info")
                c = {"critical": "red", "warning": "yellow"}.get(lvl, "cyan")
                console.print(f"  [{c}][{lvl.upper()}][/{c}] {a.get('code')}: {a.get('message')}")

    asyncio.run(_run())


# ─────────────────────────────────────────────
# CAMPAIGN — start outbound prospecting
# ─────────────────────────────────────────────
@app.command()
def campaign(
    name: str = typer.Option("UK & Ireland Service Businesses", help="Campaign name"),
    industry: str = typer.Option("legal, dental, recruitment, estate agents, accountancy, construction", help="Target industry"),
    location: str = typer.Option("UK and Ireland", help="Target location"),
    size: str = typer.Option("5-100 employees", help="Target company size"),
    service: str = typer.Option("website_design,seo_retainer,paid_media,ai_automation", help="Primary service to pitch"),
    leads: int = typer.Option(5, help="Number of leads to source")
):
    """Launch an outbound prospecting campaign."""
    async def _run():
        repo = await _init()
        from agents.lead_sourcing_agent import LeadSourcingAgent
        from database.models import Task

        agent = LeadSourcingAgent(repo)
        campaign_data = {
            "name": name,
            "target_industry": industry,
            "target_location": location,
            "target_size": size,
            "service_focus": service,
            "leads_target": leads
        }

        console.print(Panel(
            f"[bold]Campaign:[/bold] {name}\n"
            f"Industry: {industry} | Location: {location}\n"
            f"Targeting {leads} leads for {service}",
            title="📋 Campaign Brief"
        ))

        task = Task(
            task_type="source_leads",
            agent_target="lead_sourcing_agent",
            payload=campaign_data
        )
        await repo.enqueue_task(task)

        # Process immediately
        await agent.process_next_task()

        # Now run enrichment + scoring
        from agents.lead_enrichment_agent import LeadEnrichmentAgent
        from agents.icp_qualification_agent import ICPQualificationAgent

        enricher = LeadEnrichmentAgent(repo)
        scorer = ICPQualificationAgent(repo)

        console.print("\n[cyan]Running enrichment...[/cyan]")
        while await enricher.process_next_task():
            pass

        console.print("[cyan]Running ICP scoring...[/cyan]")
        while await scorer.process_next_task():
            pass

        # Show pipeline
        summary = await repo.get_pipeline_summary()
        _print_pipeline(summary)

    asyncio.run(_run())


# ─────────────────────────────────────────────
# INBOUND — simulate an inbound lead
# ─────────────────────────────────────────────
@app.command()
def inbound(
    name: str = typer.Option("Sarah Johnson", help="Contact name"),
    email: str = typer.Option("sarah@brightcommerce.co.uk", help="Contact email"),
    company: str = typer.Option("Bright Commerce", help="Company name"),
    message: str = typer.Option("Interested in a website redesign for our online store", help="Their message")
):
    """Process an inbound lead from the website form."""
    async def _run():
        repo = await _init()
        from agents.orchestrator_agent import OrchestratorAgent

        orchestrator = OrchestratorAgent(repo)
        await orchestrator._process_inbound({
            "name": name,
            "email": email,
            "company": company,
            "message": message
        })

        # Run enrichment immediately
        from agents.lead_enrichment_agent import LeadEnrichmentAgent
        from agents.icp_qualification_agent import ICPQualificationAgent
        enricher = LeadEnrichmentAgent(repo)
        scorer = ICPQualificationAgent(repo)

        console.print("[cyan]Fast-tracking inbound lead through enrichment...[/cyan]")
        while await enricher.process_next_task():
            pass
        while await scorer.process_next_task():
            pass

        summary = await repo.get_pipeline_summary()
        _print_pipeline(summary)

    asyncio.run(_run())


# ─────────────────────────────────────────────
# PIPELINE — view pipeline status
# ─────────────────────────────────────────────
@app.command()
def pipeline():
    """Show current pipeline status."""
    async def _run():
        repo = await _init()
        summary = await repo.get_pipeline_summary()
        stats = await repo.get_outreach_stats(days=7)
        leads_needing_review = await repo.get_leads_needing_review()

        _print_pipeline(summary)

        console.print("\n[bold]7-Day Outreach Stats:[/bold]")
        console.print(f"  Sent: {stats['total_sent']} | "
                      f"Opened: {stats['total_opened']} ({stats['open_rate']}%) | "
                      f"Replied: {stats['total_replied']} ({stats['reply_rate']}%)")

        if leads_needing_review:
            console.print(f"\n[yellow]⚠ {len(leads_needing_review)} leads need human review:[/yellow]")
            for lead in leads_needing_review:
                console.print(f"  → {lead.display_name} | {lead.stage} | {lead.human_review_reason}")

    asyncio.run(_run())


# ─────────────────────────────────────────────
# APPROVE — approve a lead for outreach
# ─────────────────────────────────────────────
@app.command()
def approve(
    lead_id: str = typer.Argument(help="Lead ID to approve"),
    action: str = typer.Option("outreach", help="Action to approve")
):
    """Approve a lead for outreach or other action."""
    async def _run():
        repo = await _init()
        from agents.orchestrator_agent import OrchestratorAgent
        from database.models import Task

        orchestrator = OrchestratorAgent(repo)
        task = Task(
            task_type="human_approved",
            agent_target="orchestrator_agent",
            lead_id=lead_id,
            payload={"action": action}
        )
        await repo.enqueue_task(task)
        await orchestrator.process_next_task()

        # Run outreach
        from agents.outreach_execution_agent import OutreachExecutionAgent
        executor = OutreachExecutionAgent(repo)
        while await executor.process_next_task():
            pass

        console.print(f"[green]✓ Lead {lead_id} approved and outreach executed[/green]")

    asyncio.run(_run())


# ─────────────────────────────────────────────
# DIGEST — run daily digest
# ─────────────────────────────────────────────
@app.command()
def digest():
    """Generate the daily pipeline digest."""
    async def _run():
        repo = await _init()
        from agents.crm_manager_agent import CRMManagerAgent
        from database.models import Task

        agent = CRMManagerAgent(repo)
        task = Task(task_type="daily_digest", agent_target="crm_manager_agent")
        await repo.enqueue_task(task)
        await agent.process_next_task()

    asyncio.run(_run())


# ─────────────────────────────────────────────
# REPORT — analytics report
# ─────────────────────────────────────────────
@app.command()
def report():
    """Generate analytics report."""
    async def _run():
        repo = await _init()
        from agents.analytics_agent import AnalyticsAgent
        from database.models import Task

        agent = AnalyticsAgent(repo)
        task = Task(task_type="generate_report", agent_target="analytics_agent")
        await repo.enqueue_task(task)
        await agent.process_next_task()

    asyncio.run(_run())


# ─────────────────────────────────────────────
# DEMO — full end-to-end demo
# ─────────────────────────────────────────────
@app.command()
def demo(
    leads: int = typer.Option(3, help="Number of demo leads to generate")
):
    """Run a full end-to-end demo of the system."""
    async def _run():
        repo = await _init()

        console.print(Panel(
            "[bold cyan]CENTFLOW AI SALES SYSTEM — DEMO[/bold cyan]\n"
            "This will simulate the full pipeline:\n"
            "• Source leads → Enrich → Score → Generate outreach\n"
            "• Display results at each stage",
            title="🎬 Demo Mode"
        ))

        # 1. Source leads
        console.print("\n[bold]Step 1: Sourcing leads...[/bold]")
        from agents.lead_sourcing_agent import LeadSourcingAgent
        from database.models import Task

        sourcer = LeadSourcingAgent(repo)
        task = Task(
            task_type="source_leads",
            agent_target="lead_sourcing_agent",
            payload={
                "name": "Demo Campaign — UK & Ireland Service Businesses",
                "target_industry": "service businesses (legal, healthcare, recruitment, construction, estate agents, consultancy)",
                "target_location": "UK and Ireland",
                "target_size": "5-100 employees",
                "service_focus": "website_design,seo_retainer,paid_media,ai_automation",
                "leads_target": leads
            }
        )
        await repo.enqueue_task(task)
        await sourcer.process_next_task()
        console.print(f"[green]✓ {leads} leads sourced[/green]")

        # 2. Enrich
        console.print("\n[bold]Step 2: Enriching leads...[/bold]")
        from agents.lead_enrichment_agent import LeadEnrichmentAgent
        enricher = LeadEnrichmentAgent(repo)
        processed = 0
        while await enricher.process_next_task():
            processed += 1
        console.print(f"[green]✓ {processed} leads enriched[/green]")

        # 3. Score
        console.print("\n[bold]Step 3: ICP scoring...[/bold]")
        from agents.icp_qualification_agent import ICPQualificationAgent
        scorer = ICPQualificationAgent(repo)
        processed = 0
        while await scorer.process_next_task():
            processed += 1
        console.print(f"[green]✓ {processed} leads scored[/green]")

        # 4. Generate outreach (for Tier 1 leads)
        console.print("\n[bold]Step 4: Generating outreach...[/bold]")
        from agents.outreach_personalization_agent import OutreachPersonalizationAgent
        personalizer = OutreachPersonalizationAgent(repo)
        processed = 0
        while await personalizer.process_next_task():
            processed += 1
        console.print(f"[green]✓ {processed} outreach messages generated[/green]")

        # 5. Show results
        console.print("\n[bold]Step 5: Pipeline summary[/bold]")
        summary = await repo.get_pipeline_summary()
        _print_pipeline(summary)

        # 6. Show leads needing review
        review_leads = await repo.get_leads_needing_review()
        if review_leads:
            console.print(f"\n[yellow]📋 {len(review_leads)} messages ready for human review:[/yellow]")
            for lead in review_leads:
                console.print(f"  → {lead.display_name} ({lead.email}) | {lead.stage} | Score: {lead.icp_score}")
                history = await repo.get_outreach_history(lead.id)
                if history:
                    latest = history[-1]
                    console.print(f"    Subject: {latest.subject}")
                    console.print(f"    Preview: {latest.body[:150]}...")

        console.print(Panel(
            "[green]Demo complete![/green]\n"
            "Run [bold]python main.py approve <lead_id>[/bold] to approve outreach\n"
            "Run [bold]python main.py pipeline[/bold] to see full pipeline\n"
            "Run [bold]python main.py run[/bold] to start the full agent system",
            title="✅ Done"
        ))

    asyncio.run(_run())


# ─────────────────────────────────────────────
# HELPERS
# ─────────────────────────────────────────────
def _print_pipeline(summary: dict):
    from database.models import PipelineStage

    stage_order = [
        PipelineStage.LEAD_FOUND, PipelineStage.LEAD_ENRICHED, PipelineStage.QUALIFIED,
        PipelineStage.CONTACTED, PipelineStage.RESPONDED, PipelineStage.MEETING_BOOKED,
        PipelineStage.PROPOSAL_SENT, PipelineStage.CLOSED_WON, PipelineStage.CLOSED_LOST,
        PipelineStage.DISQUALIFIED
    ]

    table = Table(title="Centflow Pipeline", border_style="blue", show_lines=True)
    table.add_column("Stage", style="cyan", width=20)
    table.add_column("Count", justify="center", style="bold")
    table.add_column("Bar", width=30)

    max_count = max(summary.values()) if summary else 1
    for stage in stage_order:
        count = summary.get(stage, 0)
        bar_width = int((count / max_count) * 20) if max_count > 0 else 0
        bar = "█" * bar_width + "░" * (20 - bar_width)
        color = "green" if stage == PipelineStage.CLOSED_WON else \
                "red" if stage in [PipelineStage.CLOSED_LOST, PipelineStage.DISQUALIFIED] else "white"
        table.add_row(stage, str(count), f"[{color}]{bar}[/{color}]")

    console.print(table)


# ─────────────────────────────────────────────
# FLOW — show example lead flow
# ─────────────────────────────────────────────
@app.command()
def flow():
    """Show an example lead flow through the system."""
    import subprocess, sys
    subprocess.run([sys.executable, "examples/lead_flow_example.py"])


# ─────────────────────────────────────────────
# LEADS — list all leads
# ─────────────────────────────────────────────
@app.command()
def leads(
    stage: str = typer.Option("", help="Filter by stage"),
    limit: int = typer.Option(20, help="Max leads to show")
):
    """List all leads in the CRM with details."""
    async def _run():
        repo = await _init()
        all_leads = await repo.get_all_leads(limit=limit)

        if stage:
            all_leads = [l for l in all_leads if l.stage == stage]

        table = Table(title=f"Leads ({len(all_leads)})", border_style="blue", show_lines=True)
        table.add_column("Name", style="cyan", width=22)
        table.add_column("Email", width=28)
        table.add_column("Stage", width=16)
        table.add_column("Score", justify="center", width=7)
        table.add_column("Tier", width=8)
        table.add_column("Pain Tags", width=30)

        for lead in all_leads:
            score_color = "green" if lead.icp_score >= 70 else "yellow" if lead.icp_score >= 50 else "red"
            pain_str = ", ".join((lead.pain_point_tags or [])[:3])
            table.add_row(
                lead.display_name[:22],
                (lead.email or "—")[:28],
                lead.stage,
                f"[{score_color}]{lead.icp_score}[/{score_color}]",
                lead.icp_tier or "—",
                pain_str[:30]
            )

        console.print(table)

    asyncio.run(_run())


# ─────────────────────────────────────────────
# TEST-SEND — test email send for a lead
# ─────────────────────────────────────────────
@app.command()
def test_send(lead_id: str = typer.Argument(help="Lead ID to test send for")):
    """Test email send infrastructure for a lead (dry run)."""
    async def _run():
        repo = await _init()
        lead = await repo.get_lead(lead_id)
        if not lead:
            console.print(f"[red]Lead {lead_id} not found[/red]")
            return

        from integrations.email_sender import EmailClient
        client = EmailClient()

        console.print(f"Testing send for: {lead.display_name} <{lead.email}>")
        console.print(f"Provider status: SMTP={'configured' if client.smtp.available else 'not configured'} | "
                      f"Instantly={'configured' if client.instantly.available else 'not configured'}")

        result = await client.send(
            to_email=lead.email or "test@example.com",
            subject="[TEST] Centflow Sales System Test",
            body="This is a test email from the Centflow AI Sales System.",
            dry_run=True
        )
        console.print(f"[green]✓ Dry run result: {result.provider} | {result.message_id}[/green]")

    asyncio.run(_run())


# ─────────────────────────────────────────────
# SIMULATE-REPLY — simulate an inbound reply
# ─────────────────────────────────────────────
@app.command()
def simulate_reply(
    lead_id: str = typer.Argument(help="Lead ID"),
    reply: str = typer.Option("Sounds interesting, happy to have a quick chat", help="Reply text")
):
    """Simulate an inbound reply from a prospect (for testing)."""
    async def _run():
        repo = await _init()
        lead = await repo.get_lead(lead_id)
        if not lead:
            console.print(f"[red]Lead {lead_id} not found[/red]")
            return

        console.print(f"Simulating reply from {lead.display_name}: '{reply[:80]}'")

        from database.models import Task
        task = Task(
            task_type="classify_reply",
            agent_target="follow_up_agent",
            lead_id=lead_id,
            payload={"reply_content": reply},
            priority=1
        )
        await repo.enqueue_task(task)

        from agents.follow_up_agent import FollowUpAgent
        agent = FollowUpAgent(repo)
        await agent.process_next_task()

        # If positive, run appointment setter
        lead_updated = await repo.get_lead(lead_id)
        if lead_updated and lead_updated.stage == "responded":
            from agents.appointment_setter_agent import AppointmentSetterAgent
            appt_agent = AppointmentSetterAgent(repo)
            while await appt_agent.process_next_task():
                pass

        console.print(f"[green]✓ Reply processed. Lead stage: {lead_updated.stage if lead_updated else 'unknown'}[/green]")

    asyncio.run(_run())


# ─────────────────────────────────────────────
# GUIDE — system explanation + workflow recipes
# ─────────────────────────────────────────────
@app.command()
def guide():
    """Full system explanation, all commands, and workflow recipes."""
    from rich.text import Text

    # ── Header ─────────────────────────────────────────────────────────
    console.print(Panel(
        "[bold cyan]CENTFLOW AI SALES SYSTEM[/bold cyan]\n"
        "Autonomous multi-agent outbound sales platform for UK & Ireland service businesses.\n"
        "Centflow's services: [bold]Website Design[/bold] · [bold]SEO Retainer[/bold] · "
        "[bold]Paid Media[/bold] · [bold]AI Automation[/bold]",
        title="Welcome to Centflow", border_style="cyan"
    ))

    # ── Architecture ────────────────────────────────────────────────────
    console.print("\n[bold underline]SYSTEM ARCHITECTURE[/bold underline]")
    console.print("17 specialised agents work together in a continuous pipeline:\n")

    agents_table = Table(border_style="dim", show_lines=True, expand=True)
    agents_table.add_column("#", width=3, style="dim")
    agents_table.add_column("Agent", style="cyan", width=32)
    agents_table.add_column("Mission", width=60)

    agent_rows = [
        ("1",  "orchestrator_agent",            "Routes tasks, manages pipeline stage transitions, escalates to human when needed"),
        ("2",  "lead_sourcing_agent",            "Finds prospects via Vibe MCP, Google Maps, or LinkedIn scraping"),
        ("3",  "lead_enrichment_agent",          "Enriches leads: email lookup, LinkedIn, company data, tech stack"),
        ("4",  "website_audit_agent",            "Audits prospect website: speed, SEO, UX, CTAs, trust signals, CMS"),
        ("5",  "redesign_prediction_agent",      "Scores 0-100 redesign likelihood from 4 signal categories (no API call for score)"),
        ("6",  "icp_qualification_agent",        "100-point ICP scoring: pain signals, audit score, industry tier, growth signals"),
        ("7",  "offer_matching_agent",           "Maps lead to best Centflow service + ROI narrative + urgency trigger"),
        ("8",  "value_asset_generator_agent",    "Generates 5 typed, reusable insights per lead (tier_1/2 only) for outreach"),
        ("9",  "outreach_personalization_agent", "Writes personalised email copy using audit hooks, offer match, value assets"),
        ("10", "outreach_execution_agent",       "Sends via SMTP or Instantly.ai, respects daily limits and DNC list"),
        ("11", "follow_up_agent",                "Multi-touch follow-up sequences + classifies inbound replies by intent"),
        ("12", "appointment_setter_agent",       "Books discovery calls when positive intent detected (confidence >= 70%)"),
        ("13", "crm_manager_agent",              "Keeps CRM clean: merges duplicates, flags stale leads, runs daily digest"),
        ("14", "analytics_agent",               "Generates pipeline reports, outreach stats, ICP distribution analysis"),
        ("15", "sales_learning_agent",           "Records outcomes, tracks what's working, feeds signals back to scoring"),
        ("16", "proposal_agent",                 "Generates tailored proposals with value assets for meeting-booked leads"),
        ("17", "scheduler",                      "Timers for follow-ups, re-engagement (90 days), daily digest, re-scoring"),
    ]
    for row in agent_rows:
        agents_table.add_row(*row)
    console.print(agents_table)

    # ── Pipeline Flow ───────────────────────────────────────────────────
    console.print("\n[bold underline]PIPELINE STAGES[/bold underline]")
    console.print(
        "  [dim]lead_found[/dim] → [dim]lead_enriched[/dim] → [cyan]website_audit[/cyan] → "
        "[cyan]redesign_prediction[/cyan] → [yellow]qualified[/yellow] → [yellow]offer_matched[/yellow] → "
        "[green]value_assets[/green] → [green]contacted[/green] → [green]responded[/green] → "
        "[bold green]meeting_booked[/bold green] → [bold green]closed_won[/bold green]\n"
    )
    console.print("  ICP Tiers:  [bold green]Tier 1[/bold green] >= 72pts  "
                  "[yellow]Tier 2[/yellow] >= 50pts  "
                  "[dim]Tier 3[/dim] >= 32pts  "
                  "[red]Disqualified[/red] < 32pts")
    console.print("  Value Assets run for: Tier 1/2 leads OR redesign_score >= 60 OR opportunity_score >= 65\n")

    # ── All Commands ────────────────────────────────────────────────────
    console.print("\n[bold underline]ALL COMMANDS[/bold underline]\n")

    cmd_table = Table(border_style="dim", show_lines=True, expand=True)
    cmd_table.add_column("Command", style="bold cyan", width=40)
    cmd_table.add_column("What it does", width=55)

    commands = [
        # Autonomous
        ("python main.py run",
         "Start the FULL autonomous system — workers, scheduler, dashboard, webhooks. Runs until you stop it."),
        ("python main.py run --no-dashboard",
         "Run autonomously without the live Rich dashboard (useful for server/background mode)."),
        ("python main.py run --poll-interval 5",
         "Run with a 5-second poll interval per worker (default: 3s)."),
        ("python main.py run-campaigns",
         "Run 10 pre-configured outbound campaigns (source→audit→score→outreach). Stops at 50 emails sent."),
        # Sourcing
        ("python main.py campaign",
         "Launch a targeted prospecting campaign. Uses defaults: UK service businesses."),
        ("python main.py campaign --industry dental --location Glasgow --leads 20",
         "Source 20 dental leads in Glasgow and run them through enrichment + ICP scoring."),
        ("python main.py inbound",
         "Process a test inbound lead through fast-track enrichment and scoring."),
        ("python main.py inbound --name 'Jane Smith' --email jane@co.uk --company 'Acme Ltd'",
         "Process a specific inbound enquiry from website form data."),
        # Viewing
        ("python main.py pipeline",
         "Show live pipeline counts by stage + 7-day outreach stats + leads needing review."),
        ("python main.py leads",
         "List all leads: name, email, stage, ICP score, tier, pain tags."),
        ("python main.py leads --stage qualified --limit 50",
         "Filter leads by stage (e.g. qualified, contacted, responded)."),
        ("python main.py lead-detail <lead_id>",
         "Full profile for one lead: scores, signals, audit summary, value assets, outreach history."),
        ("python main.py assets <lead_id>",
         "Show all value assets generated for a lead (type, headline, impact, used status)."),
        # Outreach
        ("python main.py approve <lead_id>",
         "Approve a lead for outreach (when HUMAN_APPROVAL_REQUIRED=true). Routes to execution."),
        ("python main.py simulate-reply <lead_id>",
         "Simulate a positive reply from a prospect — tests follow-up + appointment setter routing."),
        ("python main.py simulate-reply <lead_id> --reply 'Not interested thanks'",
         "Simulate a negative reply — tests DNC flagging and intent classification."),
        ("python main.py test-send <lead_id>",
         "Dry-run the email send infrastructure for a lead (no real email sent)."),
        # Reporting
        ("python main.py report",
         "Generate full analytics report: conversion rates, ICP distribution, outreach performance."),
        ("python main.py digest",
         "Run the daily pipeline digest (same as scheduled midnight task)."),
        ("python main.py status",
         "Live system health snapshot: pipeline counts, outreach today, active alerts."),
        # Misc
        ("python main.py demo --leads 5",
         "End-to-end demo: source 5 leads, enrich, score, generate outreach, show results."),
        ("python main.py flow",
         "Show an example lead flow walkthrough from the examples/ folder."),
        ("python main.py guide",
         "This screen."),
    ]
    for cmd, desc in commands:
        cmd_table.add_row(cmd, desc)
    console.print(cmd_table)

    # ── Workflow Recipes ─────────────────────────────────────────────────
    console.print("\n[bold underline]WORKFLOW RECIPES[/bold underline]\n")

    recipes = [
        (
            "Launch a full autonomous campaign (recommended)",
            [
                "python main.py run",
                "# System sources, enriches, audits, scores, and emails — fully automatic.",
                "# Ctrl+C to stop. Check python main.py pipeline to monitor progress.",
            ]
        ),
        (
            "Run a targeted outbound push (10 campaigns, 50 emails)",
            [
                "python main.py run-campaigns",
                "# Runs: solicitors/Liverpool, dental/Glasgow, estate agents/London, +7 more.",
                "# Stops automatically once 50 emails have been sent.",
            ]
        ),
        (
            "Source and score leads for a specific niche",
            [
                "python main.py campaign --industry 'mortgage brokers' --location 'Manchester' --leads 30",
                "# Then check results:",
                "python main.py leads --stage qualified",
            ]
        ),
        (
            "Process an inbound website enquiry",
            [
                "python main.py inbound --name 'Tom Hughes' --email tom@example.co.uk --company 'Hughes Legal'",
                "# Lead is enriched and scored immediately.",
                "# If human approval is on: python main.py approve <lead_id>",
            ]
        ),
        (
            "Review what's in the pipeline before approving outreach",
            [
                "python main.py pipeline              # Stage counts + review queue",
                "python main.py leads --stage qualified",
                "python main.py lead-detail <lead_id> # Full profile before approving",
                "python main.py approve <lead_id>     # Send it",
            ]
        ),
        (
            "Investigate a specific lead (full profile + assets)",
            [
                "python main.py lead-detail <lead_id>",
                "python main.py assets <lead_id>",
                "# Shows: ICP score, redesign score, audit findings, value assets, outreach history",
            ]
        ),
        (
            "Simulate a full reply-to-booking flow",
            [
                "python main.py simulate-reply <lead_id> --reply 'Yes happy to chat this week'",
                "# FollowUpAgent classifies intent → AppointmentSetterAgent books call",
                "python main.py pipeline  # Check lead moved to meeting_booked",
            ]
        ),
        (
            "Monitor system health + performance",
            [
                "python main.py status   # Live health snapshot",
                "python main.py report   # Full analytics report",
                "python main.py digest   # Daily summary (same as midnight cron)",
            ]
        ),
        (
            "Run headless on a server (no dashboard)",
            [
                "PYTHONIOENCODING=utf-8 python main.py run --no-dashboard --poll-interval 5",
                "# Or run run_campaigns.py directly for a single-shot batch:",
                "PYTHONIOENCODING=utf-8 python run_campaigns.py",
            ]
        ),
    ]

    for i, (title, steps) in enumerate(recipes, 1):
        console.print(f"  [bold yellow]{i}. {title}[/bold yellow]")
        for step in steps:
            if step.startswith("#"):
                console.print(f"     [dim]{step}[/dim]")
            else:
                console.print(f"     [cyan]{step}[/cyan]")
        console.print()

    # ── Config tips ──────────────────────────────────────────────────────
    console.print("[bold underline]KEY SETTINGS[/bold underline] (config/settings.py)\n")
    console.print("  [bold]HUMAN_APPROVAL_REQUIRED[/bold]  = True/False  — require manual approval before sending")
    console.print("  [bold]DAILY_EMAIL_LIMIT[/bold]        = 50           — max emails per day")
    console.print("  [bold]MAX_SEQUENCE_TOUCHES[/bold]     = 4            — follow-ups before marking cold")
    console.print("  [bold]INSTANTLY_API_KEY[/bold]        = ...          — Instantly.ai sending provider")
    console.print("  [bold]SMTP_HOST[/bold] / [bold]SMTP_USER[/bold]       = ...          — fallback SMTP config")
    console.print("  [bold]ANTHROPIC_API_KEY[/bold]        = ...          — required for all AI agents\n")


# ─────────────────────────────────────────────
# LEAD-DETAIL — full profile for one lead
# ─────────────────────────────────────────────
@app.command()
def lead_detail(lead_id: str = typer.Argument(help="Lead ID")):
    """Show full profile for a single lead: scores, signals, audit, assets, outreach history."""
    async def _run():
        repo = await _init()
        lead = await repo.get_lead(lead_id)
        if not lead:
            console.print(f"[red]Lead not found: {lead_id}[/red]")
            return

        # Fetch company
        import aiosqlite
        async with aiosqlite.connect(repo.db_path) as db:
            db.row_factory = aiosqlite.Row
            async with db.execute("SELECT * FROM companies WHERE id=?", (lead.company_id or "",)) as cur:
                row = await cur.fetchone()
                company = dict(row) if row else {}

        # Header
        tier_color = {"tier_1": "green", "tier_2": "yellow", "tier_3": "white", "disqualified": "red"}.get(
            lead.icp_tier or "", "white"
        )
        console.print(Panel(
            f"[bold]{lead.display_name}[/bold]  {lead.title or ''}\n"
            f"Email: {lead.email or '—'}   Stage: [cyan]{lead.stage}[/cyan]\n"
            f"ICP Score: [bold]{lead.icp_score}[/bold]   Tier: [{tier_color}]{lead.icp_tier or '—'}[/{tier_color}]   "
            f"Opportunity: {lead.opportunity_score or '—'}",
            title=f"Lead: {lead_id[:16]}...", border_style="cyan"
        ))

        # Company
        if company:
            console.print(f"\n[bold]Company:[/bold] {company.get('name')} | "
                          f"{company.get('industry')} | {company.get('location')} | "
                          f"{company.get('website_url') or '—'}")

        # ICP Signals
        console.print(f"\n[bold]ICP Signals:[/bold]")
        console.print(f"  Pain tags:       {', '.join(lead.pain_point_tags or []) or '—'}")
        console.print(f"  Buying signals:  {', '.join(lead.buying_signal_tags or []) or '—'}")
        console.print(f"  Growth signals:  {', '.join(lead.growth_signals or []) or '—'}")
        console.print(f"  Recommended:     {', '.join(lead.recommended_services or []) or '—'}")
        if lead.scoring_rationale:
            console.print(f"  Rationale:       [dim]{lead.scoring_rationale[:200]}[/dim]")

        # Redesign prediction
        if lead.redesign_likelihood_score is not None:
            band_color = "green" if lead.redesign_likelihood_score >= 70 else \
                         "yellow" if lead.redesign_likelihood_score >= 50 else "dim"
            console.print(f"\n[bold]Redesign Prediction:[/bold]")
            console.print(f"  Score: [{band_color}]{lead.redesign_likelihood_score}/100[/{band_color}]   "
                          f"Horizon: {lead.redesign_time_horizon or '—'}")
            if lead.redesign_signals_detected:
                console.print(f"  Signals: {', '.join(lead.redesign_signals_detected[:6])}")

        # Website audit
        audit = await repo.get_latest_audit_for_lead(lead_id)
        if audit:
            console.print(f"\n[bold]Website Audit:[/bold]")
            console.print(f"  Quality: {audit.quality_score or '—'}/100   "
                          f"Opportunity: {audit.opportunity_score or '—'}/100   "
                          f"Speed: {audit.page_speed_signal or '—'}   "
                          f"SEO: {audit.seo_signal or '—'}")
            console.print(f"  Design: {audit.design_assessment or '—'}   "
                          f"CTA: {audit.cta_quality or '—'}   "
                          f"Lead capture: {audit.has_lead_capture}")
            if audit.outreach_hooks:
                console.print(f"  Outreach hooks: {', '.join(audit.outreach_hooks[:3])}")
            if audit.priority_issues:
                top = audit.priority_issues[0]
                console.print(f"  Top issue: [yellow]{top.get('issue', '')}[/yellow] — {top.get('recommendation', '')[:100]}")

        # Value assets
        assets = await repo.get_value_assets(lead_id)
        if assets:
            console.print(f"\n[bold]Value Assets ({len(assets)}):[/bold]")
            for a in assets:
                used = []
                if a.used_in_outreach:
                    used.append("outreach")
                if a.used_in_followup:
                    used.append("followup")
                if a.used_in_proposal:
                    used.append("proposal")
                used_str = f"  [dim](used: {', '.join(used)})[/dim]" if used else ""
                impact_color = {"high": "red", "medium": "yellow", "low": "dim"}.get(a.impact_estimate or "", "white")
                console.print(f"  [{impact_color}]{a.asset_type}[/{impact_color}]  {a.headline}{used_str}")

        # Outreach history
        history = await repo.get_outreach_history(lead_id)
        if history:
            console.print(f"\n[bold]Outreach History ({len(history)} messages):[/bold]")
            for msg in history:
                status_color = {"sent": "green", "draft": "yellow", "approved": "cyan", "failed": "red"}.get(
                    msg.status, "white"
                )
                console.print(f"  Touch #{msg.touch_number}  [{status_color}]{msg.status}[/{status_color}]  "
                              f"Subject: {msg.subject[:60]}")
                console.print(f"           [dim]{msg.body[:120]}...[/dim]")

        # Notes
        async with aiosqlite.connect(repo.db_path) as db:
            db.row_factory = aiosqlite.Row
            async with db.execute(
                "SELECT * FROM lead_notes WHERE lead_id=? ORDER BY created_at DESC LIMIT 5",
                (lead_id,)
            ) as cur:
                notes = [dict(r) for r in await cur.fetchall()]
        if notes:
            console.print(f"\n[bold]Recent Notes ({len(notes)}):[/bold]")
            for n in notes:
                console.print(f"  [dim]{n.get('created_at', '')[:16]}[/dim]  {n.get('content', '')[:120]}")

    asyncio.run(_run())


# ─────────────────────────────────────────────
# ASSETS — view value assets for a lead
# ─────────────────────────────────────────────
@app.command()
def assets(lead_id: str = typer.Argument(help="Lead ID")):
    """Show all value assets generated for a lead."""
    async def _run():
        repo = await _init()
        lead = await repo.get_lead(lead_id)
        if not lead:
            console.print(f"[red]Lead not found: {lead_id}[/red]")
            return

        asset_list = await repo.get_value_assets(lead_id)
        if not asset_list:
            console.print(f"[yellow]No value assets found for {lead.display_name}[/yellow]")
            console.print("[dim]Assets are generated for Tier 1/2 leads, redesign_score >= 60, or opportunity_score >= 65[/dim]")
            return

        console.print(Panel(
            f"[bold]{lead.display_name}[/bold]   ICP Score: {lead.icp_score}   Tier: {lead.icp_tier or '—'}",
            title=f"Value Assets ({len(asset_list)})", border_style="cyan"
        ))

        for i, a in enumerate(asset_list, 1):
            impact_color = {"high": "bold red", "medium": "yellow", "low": "dim"}.get(a.impact_estimate or "", "white")
            used_parts = []
            if a.used_in_outreach:
                used_parts.append("[cyan]outreach[/cyan]")
            if a.used_in_followup:
                used_parts.append("[green]followup[/green]")
            if a.used_in_proposal:
                used_parts.append("[magenta]proposal[/magenta]")
            used_line = "  Used in: " + " · ".join(used_parts) if used_parts else "  [dim]Not yet used[/dim]"

            console.print(f"\n[bold]{i}. {a.asset_type}[/bold]   Impact: [{impact_color}]{a.impact_estimate or '—'}[/{impact_color}]   "
                          f"Service: {a.service_angle or '—'}")
            console.print(f"   [bold]Headline:[/bold] {a.headline}")
            console.print(f"   [bold]Observation:[/bold] {a.observation}")
            console.print(f"   [bold]Improvement:[/bold] {a.improvement}")
            console.print(used_line)

    asyncio.run(_run())


# ─────────────────────────────────────────────
# RUN-CAMPAIGNS — batch outbound campaigns
# ─────────────────────────────────────────────
@app.command()
def run_campaigns():
    """Run all 10 pre-configured outbound campaigns until 50 emails sent."""
    import subprocess
    import os
    env = os.environ.copy()
    env["PYTHONIOENCODING"] = "utf-8"
    subprocess.run(
        [sys.executable, "run_campaigns.py"],
        env=env
    )


if __name__ == "__main__":
    app()
