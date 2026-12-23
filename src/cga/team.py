"""The agent team: one lead, six specialists and three search helpers (Google ADK).

The lead plans the week and hands work to specialists. Each specialist only gets
the tools for its own job, so the email agent cannot post and the social agent
cannot touch lead records.

    attract   social media, webinars
    capture   leads
    nurture   email
    convert   sales
    improve   analytics

Search helpers are separate agents because Google Search is kept away from the
specialists' own tools. A specialist calls its helper as a tool.

Tools are passed in, so the same team runs on the local tools in `local_tools.py`
or on real services. Every list parameter is `list[str]`: ADK rejects a bare list.
"""

from __future__ import annotations

from typing import Any, Callable, Mapping

from google.adk.agents import Agent
from google.adk.tools import google_search
from google.adk.tools.agent_tool import AgentTool
from google.genai import types

from .brand import Brand

RETRY = types.GenerateContentConfig(
    http_options=types.HttpOptions(
        retry_options=types.HttpRetryOptions(initial_delay=2, attempts=5)))

# name: (what it does, how it should work, the tools it may use, search topic or None)
SPECIALISTS: dict[str, tuple[str, str, tuple[str, ...], str | None]] = {
    "social_media_agent": (
        "Plans posts, writes captions, makes images and short videos, and schedules them.",
        "Search for current topics first. Write hook, value, then call to action. "
        "Prefer an image. Use video only when the idea needs movement, because it costs far more.",
        ("generate_image", "generate_video_ad", "schedule_post", "get_scheduled_posts"),
        "current topics, content formats and hashtags for the audience"),
    "webinar_agent": (
        "Plans webinars, invites people and follows up with attendees and no-shows.",
        "Research the topic before you choose it. Always create the event before inviting anyone.",
        ("create_webinar", "get_upcoming_webinars", "send_webinar_invites", "send_email"),
        "webinar topics and skills in demand"),
    "lead_tracking_agent": (
        "Records every lead and moves it through its stages without duplicates.",
        "Save new leads at once. If the email exists, update that record. "
        "Send consultation requests to sales and webinar sign-ups to email.",
        ("add_lead", "update_lead_status", "get_all_leads"), None),
    "email_marketing_agent": (
        "Writes nurture, reminder, follow-up and re-engagement emails.",
        "One clear subject and one call to action per email.",
        ("send_email", "send_bulk_email"), None),
    "sales_assistant_agent": (
        "Books consultations and follows up until a lead decides.",
        "Update the lead's status after every contact. Never promise a result.",
        ("schedule_consultation", "get_upcoming_consultations", "send_email", "update_lead_status"),
        None),
    "analytics_agent": (
        "Reports what worked and recommends what to change.",
        "Use recorded data only. Compare it with outside benchmarks and say what is missing.",
        ("get_all_leads", "get_upcoming_consultations"),
        "marketing benchmarks and competitors"),
}

LEAD_INSTRUCTION = """You lead growth for {brand}. {description}
Audience: {audience}

Each week: plan the campaigns, give each specialist a clear task, watch new leads,
sign-ups and bookings, do more of what works, and finish with a short report.

Your specialists:
{team}

Hand each task to the specialist that owns it. Never invent figures or results."""


def build_team(brand: Brand, tools: Mapping[str, Callable[..., Any]], model: str) -> Agent:
    """Build the lead agent. `tools` maps each tool name to a function."""
    needed = {name for spec in SPECIALISTS.values() for name in spec[2]}
    missing = sorted(needed - set(tools))
    if missing:
        raise ValueError(f"missing tools: {', '.join(missing)}")

    specialists = []
    for name, (role, rules, tool_names, topic) in SPECIALISTS.items():
        agent_tools: list[Any] = [tools[t] for t in tool_names]
        if topic:
            helper = Agent(
                name=name.replace("_agent", "_search_agent"), model=model,
                description=f"Searches Google for {topic}.",
                instruction=f"Search for {topic}. Return short findings with their sources.",
                tools=[google_search], generate_content_config=RETRY)
            agent_tools.append(AgentTool(agent=helper))
        specialists.append(Agent(
            name=name, model=model, description=role,
            instruction=f"You work for {brand.name}. {role}\n{rules}\nVoice: {brand.voice.summary}",
            tools=agent_tools, generate_content_config=RETRY))

    return Agent(
        name="chief_growth_agent", model=model,
        description="Plans the week and coordinates the growth team.",
        instruction=LEAD_INSTRUCTION.format(
            brand=brand.name, description=brand.description, audience=brand.audience,
            team="\n".join(f"- {n}: {s[0]}" for n, s in SPECIALISTS.items())),
        sub_agents=specialists, generate_content_config=RETRY)
