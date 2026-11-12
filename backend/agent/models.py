"""Modelos del motor de agente: planes, pasos y tareas."""

from __future__ import annotations

import time
import uuid
from dataclasses import dataclass, field
from enum import Enum
from typing import Any


class StepState(str, Enum):
    PENDING = "pending"
    RUNNING = "running"
    COMPLETED = "completed"
    FAILED = "failed"
    BLOCKED = "blocked"
    CANCELLED = "cancelled"


class TaskState(str, Enum):
    PLANNING = "planning"
    RUNNING = "running"
    VERIFYING = "verifying"
    COMPLETED = "completed"
    FAILED = "failed"
    CANCELLED = "cancelled"


@dataclass
class Step:
    id: str
    description: str
    tool: str
    params: dict[str, Any] = field(default_factory=dict)
    risk: str = "low"
    state: StepState = StepState.PENDING
    result: dict[str, Any] | None = None
    error: str | None = None
    attempts: int = 0
    depends_on: list[str] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "description": self.description,
            "tool": self.tool,
            "params": self.params,
            "risk": self.risk,
            "state": self.state.value,
            "result": self.result,
            "error": self.error,
            "attempts": self.attempts,
            "depends_on": self.depends_on,
        }


@dataclass
class Task:
    id: str
    user_id: str
    objective: str
    state: TaskState = TaskState.PLANNING
    steps: list[Step] = field(default_factory=list)
    summary: str = ""
    error: str | None = None
    created_at: float = field(default_factory=time.time)
    finished_at: float | None = None
    llm_calls: int = 0
    cancel_requested: bool = False

    def to_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "user_id": self.user_id,
            "objective": self.objective,
            "state": self.state.value,
            "steps": [s.to_dict() for s in self.steps],
            "summary": self.summary,
            "error": self.error,
            "created_at": self.created_at,
            "finished_at": self.finished_at,
            "llm_calls": self.llm_calls,
        }


def new_task_id() -> str:
    return uuid.uuid4().hex[:12]
