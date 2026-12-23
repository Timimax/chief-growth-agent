# Chief Growth Agent

A team of AI agents that plans, creates and follows up a company's marketing. One lead agent runs six specialists, from the first social post to the booked sales call.

I built it for an edtech company. This public version uses a fictional client, Example Academy, and offline tools. It contains no company data, branding, original prompts or customer information.

## The team

```mermaid
flowchart TD
  L[Chief Growth Agent<br>plans, delegates, reports]
  L --> S[Social media agent]
  L --> W[Webinar agent]
  L --> D[Lead tracking agent]
  L --> E[Email agent]
  L --> C[Sales agent]
  L --> A[Analytics agent]
  S -.-> S2[Search helper]
  W -.-> W2[Search helper]
  A -.-> A2[Search helper]
  S --> V[Video pipeline]
  V --> G{Spend gate}
```

Each specialist gets only the tools for its own job.

## Run it

Python 3.10 or newer. `ffmpeg` is needed for the video tests.

```bash
pip install -e ".[dev]"
python demo_team.py    # prints the team and each member's tools
python demo_gate.py    # shows the spending limit refusing and allowing a video job
python -m pytest       # 122 tests, no network
```

None of these need an API key. To watch the agents do a real task, run `python record_run.py`. It takes a Gemini key you have copied, gives the team one lead to handle and saves every step to `results/agent_run.md`. The Gemini calls are charged, but nothing is sent or posted. To use the team for real work, replace the functions in `local_tools.py` with your own services.

## One real run

[`results/agent_run.md`](results/agent_run.md) is a full recording from 23 December 2026, on `gemini-3.5-flash-lite` with the offline tools. The task was to save a lead, book a call and email a confirmation.

The sales agent tried to use a stage that does not exist. The tool refused and listed the valid ones, and the agent corrected itself on its next call. The job took 6 model calls and 22 seconds. It is one run, not a success rate.

## What is in here

| File | What it does |
| --- | --- |
| `src/cga/team.py` | The lead agent, six specialists and three search helpers |
| `record_run.py` | Runs one real task and saves what each agent did |
| `src/cga/local_tools.py` | Offline tools for leads, posts, email, webinars and calls |
| `src/cga/video.py` | Scenes, voiceover, captions, portrait and landscape export |
| `src/cga/costs/` | Prices, estimates, the spend gate and the ledger |
| `src/cga/compliance/` | Rules that catch unverified claims and promises |
| `src/cga/pipelines/` | Weekly planning and codes that link a lead to its post |
| `src/cga/providers/` | Gemini calls with retries and fallback models |

## Why video has a spending limit

At prices recorded on 17 November 2026, one image cost about $0.07. A 32-second ad cost $0.96 on the cheapest video model and $12.80 on the top one with sound. Failed runs were still charged. So every scene needs a checked price, room in the budget and approval before it is generated. Finished scenes are kept, so a retry does not pay for them again.

## Status

The first version had all six agents and 34 tools, connected to Gmail, Google Sheets, Calendar and social scheduling. I am rebuilding it to be cheaper and safer. In this repo, the agent instructions are shortened, the tools are offline stand-ins, and the spend gate, scene reuse and the preference for images over video are new. Automatic publishing is not built.

The fact checker works on patterns, so a person should still read every post.

I use Claude Code to write much of the code. I set the requirements and make the design decisions.
