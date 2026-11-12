from __future__ import annotations

from PIL import Image

from backend.perception.screen import ScreenAdapter


class FakeImageGrab:
    @staticmethod
    def grab(*, all_screens: bool = False):
        return Image.new("RGB", (160, 90), (12, 34, 56))


def test_capabilities_are_opt_in_and_never_continuous():
    adapter = ScreenAdapter()
    caps = adapter.capabilities()
    assert caps["capture_once"] is True
    assert caps["continuous_capture"] is False
    assert caps["persistent_storage"] is False


async def test_capture_once_returns_image_in_memory(monkeypatch):
    import backend.perception.screen as screen_module

    monkeypatch.setattr(screen_module, "ImageGrab", FakeImageGrab)
    capture = await ScreenAdapter().capture_once()
    assert capture.image.size == (160, 90)
    assert (capture.width, capture.height, capture.mode) == (160, 90, "RGB")
    assert capture.all_screens is False


async def test_capture_all_screens_flag_is_forwarded(monkeypatch):
    import backend.perception.screen as screen_module

    calls = []

    class RecordingGrab:
        @staticmethod
        def grab(*, all_screens: bool = False):
            calls.append(all_screens)
            return Image.new("RGB", (320, 180))

    monkeypatch.setattr(screen_module, "ImageGrab", RecordingGrab)
    await ScreenAdapter().capture_once(all_screens=True)
    assert calls == [True]


async def test_stop_is_safe_and_idempotent():
    adapter = ScreenAdapter()
    assert await adapter.stop() is None
    assert await adapter.stop() is None
