"""Seed scripts and 3 realistic multi-speaker role-played transcripts (Meetings A, B, and follow-up C)."""

from __future__ import annotations

from datetime import datetime, timezone
from pathlib import Path

from app.database import get_conn

MEETING_A_TRANSCRIPT = """[00:00] Consultant (Priya): Thanks for joining today, Marcus. Let's walk through what you want to improve on your Brilliant Directories site, BrightHomes Directory.
[00:24] Client (Marcus): Sure! Right now our website search isn't great. Customers tell us it takes too long to find verified home inspectors, and we'd like some filters—maybe by certification, price tier, and weekend availability. Oh, and maybe add AI search as well so people can just type normal sentences.
[01:12] Consultant (Priya): Got it. Let's separate those carefully. First, which filters are must-haves vs nice-to-haves?
[01:30] Client (Marcus): Certification type and zip-code radius are must-haves. Weekend availability would be nice-to-have. Also, on mobile phones, our search results cards look squished and the filter drawer takes three taps to open—we definitely want a cleaner mobile search experience.
[02:15] Consultant (Priya): Understood. Brilliant Directories already has built-in keyword + location search and member category/sub-category filters via Search Widgets and Form Manager, so we should check what's already configurable vs what needs custom PHP/JS widget work. What about your social media links in the footer? You mentioned those in email.
[02:45] Client (Marcus): Yes! Make sure our Facebook, Instagram, and LinkedIn links are configured in the footer and header. Also, let's include a CSV export button on the admin dashboard for weekly inspection leads—that's a must-have for our ops team.
[03:20] Consultant (Priya): Any target launch date or budget constraints?
[03:32] Client (Marcus): We'd love to launch within 3 weeks, ideally before November 15th, and keep initial scope lean so we stay under $2,500 if possible. We'll provide our social URLs and final list of 6 certifications by Friday.
"""

MEETING_B_TRANSCRIPT = """[00:00] Consultant (Priya): Hi Elena, thanks for hopping on to discuss your CraftMarket e-commerce directory workflow.
[00:18] Client (Elena): Hi! Our biggest bottleneck is checkout and order notifications. Right now members list products, but buyers want a smoother checkout flow with instant order confirmation emails and SMS alerts to the vendor.
[01:05] Consultant (Priya): Let's check what payment provider you want to use. Are you already on Stripe?
[01:18] Client (Elena): We use Stripe for membership subscriptions today, yes. For product purchases, we also want PayPal Express as a backup option, plus automatic 10% platform commission split when a customer pays a vendor.
[02:02] Consultant (Priya): Okay, standard Stripe gateway integration exists in Brilliant Directories for memberships and one-off invoices, whereas multi-vendor split payouts via Stripe Connect and PayPal Express backup + SMS notifications (e.g. Twilio) likely involve external service dependencies and custom checkout hooks.
[02:40] Client (Elena): Makes sense. We also need PDF receipts with our GST/VAT tax number attached to every confirmation email, and a webhook that sends paid orders into our Google Sheet or Zapier.
[03:15] Consultant (Priya): What is your timeline and acceptance test for go-live?
[03:28] Client (Elena): Target is 4 weeks. For acceptance, we want a test purchase of $10 to trigger vendor email + SMS within 30 seconds, generate a VAT invoice PDF, and log the order row in Zapier.
"""

MEETING_C_FOLLOWUP_TRANSCRIPT = """[00:00] Consultant (Priya): Welcome back, Marcus! Thanks for reviewing the approved baseline scope for BrightHomes Directory. You mentioned a few changes since last week?
[00:22] Client (Marcus): Yes, a couple of updates after our board call. First, good news: you can REMOVE the admin CSV export button requirement—our ops team decided to use the built-in BD export instead, so drop that from scope.
[00:55] Consultant (Priya): Noted, we'll remove the custom CSV export deliverable and reduce those hours. What else changed?
[01:10] Client (Marcus): On the mobile search experience, instead of just fixing the existing drawer, we now want a sticky bottom map/list toggle bar on mobile screens, and we want results to load dynamically without full page reload.
[01:48] Consultant (Priya): That changes the mobile UI work from CSS/widget styling to custom JavaScript/AJAX pagination + map toggle. Anything new added?
[02:08] Client (Marcus): Yes—we want a brand new "Verified Instant Quote" popup form on search result cards that calculates an instant inspection price based on home square footage and sends an automated SMS to the inspector. That wasn't in our first call.
[02:45] Consultant (Priya): Definitely—that Instant Quote calculator + SMS alert is outside the approved baseline and should be quoted as an additional change order. Also, does November 15th still hold?
[03:02] Client (Marcus): Actually we moved our marketing campaign earlier, so we now need Phase 1 live by November 5th instead of November 15th—10 days earlier.
"""


def seed_default_projects(db_path: Path | None = None) -> dict:
    """Seed two projects and the 3 role-played transcripts (A, B, and follow-up C) if empty."""
    with get_conn(db_path) as conn:
        cnt = conn.execute("SELECT COUNT(*) FROM projects").fetchone()[0]
        if cnt > 0:
            return {"inserted": 0, "total_projects": cnt}

        now = datetime.now(timezone.utc).isoformat()
        # Project 1: Website Improvements (Meeting A + Follow-up Meeting C)
        p1 = int(
            conn.execute(
                "INSERT INTO projects (client_name, project_name, hourly_rate, currency, created_at) VALUES (?, ?, 75.0, 'USD', ?)",
                ("BrightHomes Directory (Marcus)", "Website Search & Mobile UX Revamp", now),
            ).lastrowid
        )
        conn.execute(
            "INSERT INTO transcripts (project_id, meeting_label, meeting_date, raw_text, is_followup, created_at) VALUES (?, 'Meeting A — Website Improvements', '2026-10-18', ?, 0, ?)",
            (p1, MEETING_A_TRANSCRIPT, now),
        )
        conn.execute(
            "INSERT INTO transcripts (project_id, meeting_label, meeting_date, raw_text, is_followup, created_at) VALUES (?, 'Meeting C — Follow-up & Change Requests', '2026-10-25', ?, 1, ?)",
            (p1, MEETING_C_FOLLOWUP_TRANSCRIPT, now),
        )

        # Project 2: E-commerce Workflow (Meeting B)
        p2 = int(
            conn.execute(
                "INSERT INTO projects (client_name, project_name, hourly_rate, currency, created_at) VALUES (?, ?, 85.0, 'USD', ?)",
                ("CraftMarket (Elena)", "E-Commerce Checkout & Notifications", now),
            ).lastrowid
        )
        conn.execute(
            "INSERT INTO transcripts (project_id, meeting_label, meeting_date, raw_text, is_followup, created_at) VALUES (?, 'Meeting B — E-Commerce Workflow', '2026-10-20', ?, 0, ?)",
            (p2, MEETING_B_TRANSCRIPT, now),
        )

        return {"inserted": 2, "total_projects": 2, "total_transcripts": 3}
