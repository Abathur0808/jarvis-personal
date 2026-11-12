"""Contratos independientes del proveedor para Browser Intelligence."""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Protocol, runtime_checkable


@dataclass(frozen=True)
class BrowserCapabilities:
    provider: str
    browsers: tuple[str, ...] = ()
    real_profiles: bool = False
    background_tabs: bool = False
    screenshots: bool = False
    accessibility_snapshot: bool = False
    network_capture: bool = False
    requires_pairing: bool = True
    notes: tuple[str, ...] = ()


@dataclass(frozen=True)
class BrowserTab:
    id: str
    browser: str
    title: str
    url: str
    session_id: str | None = None
    metadata: dict[str, Any] = field(default_factory=dict)


@dataclass(frozen=True)
class BrowserPageContext:
    tab: BrowserTab
    text: str = ""
    accessibility_tree: str = ""
    captured_at: float | None = None
    source: str = "browser-adapter"


@runtime_checkable
class BrowserAdapter(Protocol):
    """Interfaz async; los detalles MCP/CDP/WebDriver quedan fuera del core."""

    async def capabilities(self) -> BrowserCapabilities: ...

    async def list_tabs(self) -> list[BrowserTab]: ...

    async def get_tab_context(self, tab_id: str) -> BrowserPageContext: ...

    async def open_tab(self, url: str, *, browser: str | None = None) -> BrowserTab: ...

    async def navigate(self, tab_id: str, url: str) -> BrowserTab: ...

    async def stop(self) -> None: ...
