"""Give the team one real task and save what every agent did.

Run: python record_run.py
Needs a Gemini API key. If GOOGLE_API_KEY is not set, it is read from what you
copied, so there is nothing to paste. The key is never saved or shown. The tools are the offline ones, so nothing is sent or
posted. The Gemini calls are real, so they are charged like any other call.
"""
from __future__ import annotations

import asyncio
import getpass
import logging
import os
import re
import sys
import time
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT / "src"))

if __name__ == "__main__":
    print("Loading Google's agent library. The first time can take a few minutes...", flush=True)

from google import genai  # noqa: E402
from google.adk.agents.run_config import RunConfig  # noqa: E402
from google.adk.runners import InMemoryRunner  # noqa: E402
from google.genai import types  # noqa: E402

from cga.brand import load_brand  # noqa: E402
from cga.local_tools import LocalTools  # noqa: E402
from cga.team import build_team  # noqa: E402

MODEL = os.environ.get("CGA_MODEL", "gemini-3.8-flash")
MAX_CALLS = 25  # stops a run that goes round in circles
WAITS = (30, 60, 120, 240)  # seconds between tries when Google is busy
TASK = ("Sam Example (sam@example.com) commented on our Instagram post and wants to talk to "
        "someone about the course. Save Sam as a lead, book a consultation for Tuesday at 10:00, "
        "and email Sam a confirmation. Then tell me what was done.")


@dataclass
class Record:
    steps: list[tuple[str, str]] = field(default_factory=list)
    tokens_in: int = 0
    tokens_out: int = 0
    calls: int = 0
    seconds: float = 0.0
    error: str = ""


async def run(model, task: str = TASK, show=lambda who, what: None) -> tuple[Record, LocalTools]:
    tools, rec, start = LocalTools(), Record(), time.monotonic()
    lead = build_team(load_brand(ROOT / "brands", "example-academy"), tools.as_tools(), model)
    runner = InMemoryRunner(agent=lead, app_name="cga")
    session = await runner.session_service.create_session(app_name="cga", user_id="demo")
    message = types.Content(role="user", parts=[types.Part(text=task)])

    def add(who: str, what: str) -> None:
        rec.steps.append((who, what))
        show(who, what)

    try:
        async for event in runner.run_async(user_id="demo", session_id=session.id, new_message=message,
                                            run_config=RunConfig(max_llm_calls=MAX_CALLS)):
            if event.usage_metadata:
                rec.calls += 1
                rec.tokens_in += event.usage_metadata.prompt_token_count or 0
                rec.tokens_out += ((event.usage_metadata.candidates_token_count or 0)
                                   + (event.usage_metadata.thoughts_token_count or 0))
            for part in (event.content.parts if event.content and event.content.parts else []):
                if part.function_call:
                    args = ", ".join(f"{k}={v!r}" for k, v in (part.function_call.args or {}).items())
                    add(event.author, f"calls `{part.function_call.name}({args})`")
                elif part.function_response:
                    result = (part.function_response.response or {}).get("result")
                    if result is not None:
                        add(event.author, f"gets back `{result}`")
                elif part.text and part.text.strip() and not part.thought:
                    add(event.author, "says: " + " ".join(part.text.split()))
    except Exception as exc:  # a failed run is still worth keeping
        rec.error = f"{type(exc).__name__}: {exc}"
    rec.seconds = time.monotonic() - start
    return rec, tools


def busy(error: str) -> bool:
    """True when Google is overloaded or rate limiting, so trying again can work."""
    return bool(re.search(r"\b(503|429) ", error)) or "UNAVAILABLE" in error


async def run_until_done(model, show, waits=WAITS, sleep=asyncio.sleep) -> tuple[Record, LocalTools, int]:
    """Start the whole task again, with empty records, while Google is busy."""
    for tries, wait in enumerate((*waits, None), 1):
        rec, tools = await run(model, show=show)
        if not busy(rec.error) or wait is None:
            return rec, tools, tries
        print(f"Google is busy. Starting again in {wait} seconds, leave this window open...", flush=True)
        await sleep(wait)
    raise AssertionError("unreachable")


def report(rec: Record, tools: LocalTools, model: str, when: str, tries: int = 1) -> str:
    out = ["# One recorded run", "",
           f"Recorded {when} with `{model}` by `record_run.py`. The client and lead are fictional and the "
           "tools are offline, so nothing was sent. The agents' decisions are the model's own and unedited.", "",
           "**Task:** " + TASK, "", "## What each agent did", ""]
    if tries > 1:
        out[2] += f" This is try {tries}: the earlier ones were cut off because Google's servers were busy."
    out += [f"{i}. **{who}** {what}" for i, (who, what) in enumerate(rec.steps, 1)]
    if rec.error:
        out += ["", f"**The run stopped early:** {rec.error}"]
    out += ["", "## What was left at the end", "", f"- Leads: `{tools.get_all_leads()}`",
            f"- Booked calls: `{tools.consultations}`", f"- Emails in the local outbox: `{tools.outbox}`", "",
            f"{rec.calls} model calls, {rec.tokens_in:,} tokens in, {rec.tokens_out:,} tokens out, "
            f"{rec.seconds:.0f} seconds.", ""]
    return "\n".join(out)


def clean_key(text: str) -> str:
    """The key without stray characters, or "" if the text cannot be a key."""
    key = "".join(c for c in text if c.isprintable()).strip().strip("\"'")
    half = len(key) // 2
    if key and key[:half] == key[half:]:  # pasted twice
        key = key[:half]
    return key if re.fullmatch(r"[A-Za-z0-9_.\-]{30,200}", key) else ""


def copied_text() -> str:
    try:
        import tkinter
        window = tkinter.Tk()
        window.withdraw()
        try:
            return window.clipboard_get()
        finally:
            window.destroy()
    except Exception:  # no clipboard here, or it is empty
        return getpass.getpass("Could not read the clipboard. Paste the key here instead: ")


def ask_for_key() -> str:
    for _ in range(5):
        input("Copy your Gemini API key in the browser, come back here and press Enter. Do not paste it. ")
        key = clean_key(copied_text())
        if key:
            print(f"Got a key with {len(key)} characters.", flush=True)
            return key
        print("What you copied does not look like a key. Copy only the key and try again.\n", flush=True)
    return ""


def main() -> int:
    logging.disable(logging.CRITICAL)  # errors are reported in one line below
    key = clean_key(os.environ.get("GOOGLE_API_KEY", "")) or ask_for_key()
    if not key:
        print("No key, so nothing was run.")
        return 1
    os.environ["GOOGLE_API_KEY"] = key
    os.environ.pop("GEMINI_API_KEY", None)
    try:
        client = genai.Client(api_key=key)
        client.models.get(model=MODEL)  # free check before the paid run
    except Exception as exc:
        print("Google did not accept the key or the model:", str(exc).replace(key, "[key removed]")[:400])
        return 1
    print("The key works. Running the agents...", flush=True)
    rec, tools, tries = asyncio.run(run_until_done(
        MODEL, show=lambda who, what: print(f"  {who} {what}", flush=True)))
    if rec.error:
        print("The run stopped early:", rec.error.replace(key, "[key removed]")[:400])
        if busy(rec.error):
            print("Google stayed busy. Nothing is broken: run this again later.")
        return 1
    text = report(rec, tools, MODEL, datetime.now().strftime("%d %B %Y"), tries).replace(key, "[key removed]")
    path = ROOT / "results" / "agent_run.md"
    path.parent.mkdir(exist_ok=True)
    path.write_text(text, encoding="utf-8")
    print("Saved to", path)
    print("Finished.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
