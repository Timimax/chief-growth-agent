"""Print the agent team and what each member may do. No key or network needed.

Run: python demo_team.py
"""
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT / "src"))

from cga.brand import load_brand  # noqa: E402
from cga.local_tools import LocalTools  # noqa: E402
from cga.team import build_team  # noqa: E402

lead = build_team(load_brand(ROOT / "brands", "example-academy"), LocalTools().as_tools(), "gemini-3.8-flash")
print(lead.name)
for agent in lead.sub_agents:
    print(f"\n  {agent.name}: {agent.description}")
    print("    tools:", ", ".join(getattr(t, "name", None) or t.__name__ for t in agent.tools))
