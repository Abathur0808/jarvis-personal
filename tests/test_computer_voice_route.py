import asyncio
from types import SimpleNamespace

import pytest

from backend.agent.models import Task, Step, StepState, TaskState
from backend.computer.voice_route import desktop_demo_intent, run_demo, dispatch_demo
from backend.computer.desktop_demo import desktop_demo


@pytest.mark.parametrize("text", [
    "Jarvis, ejecuta la prueba de control de escritorio.",
    "Haz la prueba de control de escritorio por favor",
    "prueba de control de escritorio",
    "¡Yarbis, por favor, realiza la prueba de control de escritorio!",
])
def test_explicit_intent(text):
    assert desktop_demo_intent(text)


@pytest.mark.parametrize("text", [
    "no ejecutes la prueba de control de escritorio",
    "que es la prueba de control de escritorio",
    "ejecuta la prueba de control de escritorio y abre mi banco",
    "hola", "qué hora es",
])
def test_no_implicit_action(text):
    assert not desktop_demo_intent(text)


class Agent:
    def __init__(self, *, verified=True, state=TaskState.COMPLETED):
        self.calls = 0
        self.cancelled = []
        self.task = Task("lab", "default", "prueba de control de escritorio",
                         state=state)
        self.task.steps = [Step("s1", "demo", "computer_desktop_demo",
                                state=StepState.COMPLETED, result={"verified": verified})]
    def run(self, user_id, objective):
        self.calls += 1
        assert user_id == "default"
        assert objective == "prueba de control de escritorio"
        return self.task
    def cancel(self, task_id):
        self.cancelled.append(task_id)


@pytest.mark.asyncio
async def test_verified_voice_reply():
    agent = Agent()
    recorded = []
    result = await dispatch_demo(asyncio.get_running_loop(), agent, "default",
                                 allowed=lambda: True, cancelled=lambda: False,
                                 record_user=lambda: recorded.append(True))
    assert "he verificado" in result
    assert agent.calls == 1
    assert recorded == [True]


@pytest.mark.asyncio
async def test_no_success_without_verification():
    agent = Agent(verified=False)
    result = await run_demo(agent, "default", allowed=lambda: True,
                            cancelled=lambda: False, record_user=lambda: None)
    assert "no pude verificar" in result


@pytest.mark.asyncio
async def test_denied_and_cancelled():
    agent = Agent()
    result = await run_demo(agent, "default", allowed=lambda: False,
                            cancelled=lambda: False, record_user=lambda: pytest.fail("recorded"))
    assert agent.calls == 0
    assert "no he iniciado" in result
    agent = Agent(state=TaskState.RUNNING)
    result = await run_demo(agent, "default", allowed=lambda: True,
                            cancelled=lambda: False, record_user=lambda: None, timeout=0)
    assert agent.cancelled == ["lab"]
    assert "No puedo confirmar" in result


@pytest.mark.asyncio
async def test_cross_loop_dispatch():
    main = asyncio.get_running_loop()
    agent = Agent()
    def worker():
        return asyncio.run(dispatch_demo(main, agent, "default",
                           allowed=lambda: True, cancelled=lambda: False,
                           record_user=lambda: None))
    result = await asyncio.to_thread(worker)
    assert "he verificado" in result
    assert agent.calls == 1


def test_cancelled_fixture_never_launches():
    assert desktop_demo(cancel_check=lambda: True)["ok"] is False
