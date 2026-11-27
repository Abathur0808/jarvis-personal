import pytest
from backend.computer.desktop_demo import fixture_ref
from backend.computer.adapters import ComputerError
from backend.brain.tools import ToolRegistry
from backend.agent.planner import plan_objective


def snapshot():
    return {"complete": True, "snapshot_id": "s123", "tree": {
        "children": [{"name": "JARVIS Test Button", "role": "button",
                      "available_actions": ["Click"], "ref_id": "@s123:e1"}]}}


def test_fixture_requires_unique_fresh_clickable_ref():
    good = snapshot()
    assert fixture_ref(good) == "@s123:e1"
    good["tree"]["children"][0]["ref_id"] = "@stale:e1"
    with pytest.raises(ComputerError):
        fixture_ref(good)
    good = snapshot()
    good["tree"]["children"] *= 2
    with pytest.raises(ComputerError):
        fixture_ref(good)


@pytest.mark.asyncio
async def test_demo_requires_explicit_objective(monkeypatch):
    monkeypatch.setenv("JARVIS_COMPUTER_USE", "1")
    registry = ToolRegistry()
    async def model(*args, **kwargs):
        return '{"steps":[{"tool":"computer_desktop_demo","params":{}}]}'
    steps, calls = await plan_objective("prueba de control de escritorio", registry, model)
    assert calls == 0
    assert len(steps) == 1 and steps[0].tool == "computer_desktop_demo"
    assert steps[0].risk == "medium"
    steps, calls = await plan_objective("hola", registry, model)
    assert not steps


def test_demo_disabled_by_default(monkeypatch):
    monkeypatch.delenv("JARVIS_COMPUTER_USE", raising=False)
    assert ToolRegistry().get("computer_desktop_demo") is None
