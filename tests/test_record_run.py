"""The recorder keeps what the agents did. A scripted model stands in for Gemini."""
import asyncio
import sys
from pathlib import Path

import pytest

pytest.importorskip("google.adk")
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from google.adk.models import BaseLlm, LlmResponse  # noqa: E402
from google.genai import types  # noqa: E402

import record_run  # noqa: E402


class Scripted(BaseLlm):
    model: str = "scripted"
    turns: list = []

    async def generate_content_async(self, llm_request, stream=False):
        turn = self.turns.pop(0)
        if isinstance(turn, Exception):
            raise turn
        part = types.Part(text=turn) if isinstance(turn, str) else types.Part(
            function_call=types.FunctionCall(name=turn[0], args=turn[1]))
        yield LlmResponse(content=types.Content(role="model", parts=[part]),
                          usage_metadata=types.GenerateContentResponseUsageMetadata(
                              prompt_token_count=100, candidates_token_count=10))


def test_records_hand_offs_tools_and_totals():
    model = Scripted(turns=[
        ("transfer_to_agent", {"agent_name": "lead_tracking_agent"}),
        ("add_lead", {"name": "Sam", "email": "sam@example.com", "source": "Instagram", "interest": "course"}),
        ("transfer_to_agent", {"agent_name": "sales_assistant_agent"}),
        ("schedule_consultation", {"lead_email": "sam@example.com", "when": "Tuesday 10:00"}),
        "Sam is saved and booked."])
    rec, tools = asyncio.run(record_run.run(model))
    assert rec.error == ""
    assert (rec.calls, rec.tokens_in, rec.tokens_out) == (5, 500, 50)
    assert tools.leads["sam@example.com"]["status"] == "Consultation Scheduled"
    text = record_run.report(rec, tools, "scripted", "today")
    assert "**lead_tracking_agent** calls `add_lead(" in text
    assert "**sales_assistant_agent** says: Sam is saved and booked." in text


def test_a_failed_run_is_reported():
    rec, tools = asyncio.run(record_run.run(Scripted(turns=[RuntimeError("no quota")])))
    assert "no quota" in rec.error
    assert "stopped early" in record_run.report(rec, tools, "scripted", "today")


KEY = "AIzaFAKE_" + "x1-" * 10


@pytest.mark.parametrize("text", [KEY, f"  {KEY}\n", KEY + KEY, "\x16" + KEY, f'"{KEY}"'])
def test_a_messy_key_is_cleaned(text):
    assert record_run.clean_key(text) == KEY


@pytest.mark.parametrize("text", ["", "python record_run.py", "https://aistudio.google.com/apikey?x=1&y=2", "short"])
def test_other_copied_text_is_not_a_key(text):
    assert record_run.clean_key(text) == ""


def test_a_busy_server_restarts_the_task_from_empty():
    waited = []

    async def sleep(seconds):
        waited.append(seconds)

    add = ("add_lead", {"name": "Sam", "email": "sam@example.com", "source": "Instagram", "interest": "course"})
    model = Scripted(turns=[("transfer_to_agent", {"agent_name": "lead_tracking_agent"}), add,
                            RuntimeError("503 UNAVAILABLE."),
                            ("transfer_to_agent", {"agent_name": "lead_tracking_agent"}), add, "Saved."])
    rec, tools, tries = asyncio.run(record_run.run_until_done(model, lambda *_: None, waits=(30,), sleep=sleep))
    assert (rec.error, tries, waited) == ("", 2, [30])
    assert rec.calls == 3 and len(tools.leads) == 1
    assert "This is try 2" in record_run.report(rec, tools, "scripted", "today", tries)


def test_other_errors_are_not_retried():
    model = Scripted(turns=[RuntimeError("400 Bad Request.")])
    rec, _, tries = asyncio.run(record_run.run_until_done(model, lambda *_: None, waits=(30,)))
    assert tries == 1 and "400" in rec.error
