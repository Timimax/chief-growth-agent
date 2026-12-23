"""The agent team's structure and its local tools. No model is called."""

import pytest

from cga.brand import load_brand
from cga.local_tools import LocalTools

pytest.importorskip("google.adk")
from google.adk.tools.agent_tool import AgentTool  # noqa: E402

from cga.team import SPECIALISTS, build_team  # noqa: E402


@pytest.fixture
def team(settings):
    return build_team(load_brand(settings.brands_dir, settings.brand), LocalTools().as_tools(), "test-model")


def test_one_lead_and_six_specialists(team):
    assert team.name == "chief_growth_agent"
    assert [a.name for a in team.sub_agents] == list(SPECIALISTS) and len(team.sub_agents) == 6


def test_three_specialists_have_a_search_helper(team):
    helpers = [t.agent.name for a in team.sub_agents for t in a.tools if isinstance(t, AgentTool)]
    assert helpers == ["social_media_search_agent", "webinar_search_agent", "analytics_search_agent"]


def test_specialists_only_get_their_own_tools(team):
    names = {a.name: {getattr(t, "__name__", "") for t in a.tools} for a in team.sub_agents}
    assert "schedule_post" not in names["email_marketing_agent"]
    assert "add_lead" not in names["social_media_agent"]
    assert [n for n, t in names.items() if "generate_video_ad" in t] == ["social_media_agent"]


def test_missing_tool_is_reported(settings):
    tools = LocalTools().as_tools()
    del tools["add_lead"]
    with pytest.raises(ValueError, match="add_lead"):
        build_team(load_brand(settings.brands_dir, settings.brand), tools, "test-model")


def test_a_lead_moves_from_post_to_booked_call():
    t = LocalTools()
    t.schedule_post(["instagram"], "Start with soil.", "Monday 09:00")
    assert t.add_lead("Sam", "Sam@Example.com", "instagram", "Garden Design").startswith("Added")
    assert t.add_lead("Sam", "sam@example.com", "webinar", "Garden Design").startswith("Updated")
    t.send_webinar_invites(t.create_webinar("Soil basics", "Friday"), ["sam@example.com"])
    t.schedule_consultation("sam@example.com", "Tuesday 10:00")
    assert len(t.get_all_leads()) == 1 and len(t.outbox) == 1
    assert t.get_all_leads()[0]["status"] == "Consultation Scheduled"
