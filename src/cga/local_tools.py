"""Offline stand-ins for the team's tools. Nothing is sent, posted or charged.

The private system connects these same jobs to email, a calendar, a lead sheet
and a social scheduler. Here everything stays in memory so the flow can be tested.
"""

from __future__ import annotations

from dataclasses import dataclass, field

STAGES = ("New Lead", "Contacted", "Webinar Registered", "Consultation Scheduled",
          "Consultation Completed", "Enrolled", "Not Interested")


@dataclass
class LocalTools:
    leads: dict[str, dict[str, str]] = field(default_factory=dict)
    posts: list[dict[str, str]] = field(default_factory=list)
    outbox: list[dict[str, str]] = field(default_factory=list)
    webinars: list[dict[str, str]] = field(default_factory=list)
    consultations: list[dict[str, str]] = field(default_factory=list)

    # leads
    def add_lead(self, name: str, email: str, source: str, interest: str) -> str:
        """Record a lead. A repeated email updates the existing record."""
        key = email.strip().lower()
        known = key in self.leads
        stage = self.leads[key]["status"] if known else STAGES[0]
        self.leads[key] = {"name": name, "email": key, "source": source,
                           "interest": interest, "status": stage}
        return f"{'Updated' if known else 'Added'} {key}"

    def update_lead_status(self, email: str, new_status: str) -> str:
        """Move a lead to another stage."""
        key = email.strip().lower()
        if new_status not in STAGES:
            return f"Unknown stage. Use one of: {', '.join(STAGES)}"
        if key not in self.leads:
            return f"No lead with email {key}"
        self.leads[key]["status"] = new_status
        return f"{key} is now {new_status}"

    def get_all_leads(self) -> list[dict[str, str]]:
        """Return every lead."""
        return list(self.leads.values())

    # content
    def generate_image(self, idea: str) -> str:
        """Describe an image to make for a post."""
        return f"[image placeholder: {idea}]"

    def generate_video_ad(self, concept: str, voiceover_script: str) -> str:
        """Request a video ad. Video is expensive, so it always waits for approval."""
        return "Waiting for budget approval. See cga.video.make_ad."

    def schedule_post(self, platforms: list[str], caption: str, when: str) -> str:
        """Queue a post on one or more platforms."""
        self.posts += [{"platform": p, "caption": caption, "when": when} for p in platforms]
        return f"Queued on {', '.join(platforms)} for {when}"

    def get_scheduled_posts(self) -> list[dict[str, str]]:
        """Return queued posts."""
        return self.posts

    # email
    def send_email(self, to: str, subject: str, body: str) -> str:
        """Put one email in the outbox."""
        self.outbox.append({"to": to, "subject": subject, "body": body})
        return f"Email to {to} is in the local outbox"

    def send_bulk_email(self, recipients: list[str], subject: str, body: str) -> str:
        """Put the same email in the outbox for several people."""
        return "\n".join(self.send_email(r, subject, body) for r in recipients)

    # webinars and calls
    def create_webinar(self, title: str, when: str) -> str:
        """Create a webinar and return its id."""
        self.webinars.append({"id": f"w{len(self.webinars) + 1}", "title": title, "when": when})
        return self.webinars[-1]["id"]

    def get_upcoming_webinars(self) -> list[dict[str, str]]:
        """Return planned webinars."""
        return self.webinars

    def send_webinar_invites(self, webinar_id: str, emails: list[str]) -> str:
        """Invite people to a webinar that already exists."""
        match = next((w for w in self.webinars if w["id"] == webinar_id), None)
        if match is None:
            return f"No webinar {webinar_id}"
        return self.send_bulk_email(emails, f"You're invited: {match['title']}", match["when"])

    def schedule_consultation(self, lead_email: str, when: str) -> str:
        """Book a call and move the lead to the right stage."""
        self.consultations.append({"email": lead_email.lower(), "when": when})
        return self.update_lead_status(lead_email, "Consultation Scheduled")

    def get_upcoming_consultations(self) -> list[dict[str, str]]:
        """Return booked calls."""
        return self.consultations

    def as_tools(self) -> dict[str, object]:
        """Every public method, by name, ready for build_team."""
        return {n: getattr(self, n) for n in dir(self)
                if not n.startswith("_") and n != "as_tools" and callable(getattr(self, n))}
