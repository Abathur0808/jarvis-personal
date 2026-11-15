from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]


def test_onboarding_switches_only_real_holographic_views():
    app = (ROOT / "frontend/js/app.js").read_text(encoding="utf-8")
    start = app.index("function showOnboardingView()")
    end = app.index("function updateOnboardingUI()", start)
    navigation = app[start:end]

    assert 'querySelectorAll(".holo-view")' in navigation
    assert 'querySelectorAll(".holo-nav-item")' in navigation
    assert ".hud-tab" not in navigation
    assert 'querySelectorAll(".view")' not in navigation


def test_onboarding_status_poll_does_not_steal_navigation():
    app = (ROOT / "frontend/js/app.js").read_text(encoding="utf-8")
    start = app.index("async function checkOnboardingStatus")
    end = app.index("async function startOnboarding", start)
    status_check = app[start:end]

    assert "openIfPending = false" in status_check
    assert "if (openIfPending && status.status !== \"completed\") showOnboardingView();" in status_check
    assert "showOnboardingView();" not in status_check.replace(
        "if (openIfPending && status.status !== \"completed\") showOnboardingView();", ""
    )


def test_onboarding_view_has_its_own_vertical_scroll_and_layout():
    css = (ROOT / "frontend/css/holographic.css").read_text(encoding="utf-8")
    assert "#view-onboarding" in css
    assert "overflow-y: auto" in css
    assert ".holo-onboarding-content" in css
    assert ".holo-onboarding-actions" in css


def test_biometric_capture_is_bounded_and_reports_listening_processing():
    manager = (ROOT / "backend/voice/onboarding/manager.py").read_text(encoding="utf-8")
    assert "done.wait, capture_timeout" in manager
    assert "add_capture_listener" in manager
    assert "remove_capture_listener" in manager
    assert "🎙️ ESCUCHANDO: repite la frase" in manager
    assert "Procesando audio y verificando" in manager
    assert "He reconocido su voz en la muestra" in manager
    assert '"capture_active": self._capture_active' in manager
    assert '"capture_progress": self._capture_progress' in manager


def test_communication_channel_remains_visible_at_responsive_breakpoints():
    css = (ROOT / "frontend/css/holographic.css").read_text(encoding="utf-8")
    repair = css.split("MARK 8 regression repair: el canal nunca debe desaparecer", 1)[1]
    assert ".holo-chat-panel" in repair
    assert "display: flex" in repair
    assert "grid-template-rows" in repair


def test_onboarding_ui_uses_backend_running_and_failure_states():
    app = (ROOT / "frontend/js/app.js").read_text(encoding="utf-8")
    assert 'status.is_running ?? status.status === "in_progress"' in app
    assert '["in_progress", "failed", "paused"].includes(onboardingState.status)' in app
    assert 'post("/onboarding/cancel")' in app


def test_biometric_samples_are_transcribed_before_profile_training():
    manager = (ROOT / "backend/voice/onboarding/manager.py").read_text(encoding="utf-8")
    assert "accepted_transcript = transcript" in manager
    assert "No la guardaré como parte de tu perfil de voz." in manager
    assert "sd.wait(timeout=" not in manager
    assert "add_capture_listener" in manager


def test_onboarding_step_dots_use_current_holographic_markup():
    app = (ROOT / "frontend/js/app.js").read_text(encoding="utf-8")
    html = (ROOT / "frontend/index.html").read_text(encoding="utf-8")
    assert 'querySelectorAll(".holo-step-dot")' in app
    assert 'querySelectorAll(".step-dot")' not in app
    assert 'class="holo-step-dot' in html


def test_onboarding_ui_displays_live_capture_meters():
    app = (ROOT / "frontend/js/app.js").read_text(encoding="utf-8")
    html = (ROOT / "frontend/index.html").read_text(encoding="utf-8")
    css = (ROOT / "frontend/css/holographic.css").read_text(encoding="utf-8")
    assert "status.capture_active" in app
    assert "onboarding-capture-progress" in app
    assert "onboarding-capture-level" in app
    assert 'id="onboarding-capture-progress"' in html
    assert 'id="onboarding-capture-level"' in html
    assert ".holo-capture-meters" in css


def test_resistance_ui_cannot_pass_when_capture_was_missing():
    app = (ROOT / "frontend/js/app.js").read_text(encoding="utf-8")
    assert "value[name].captured === true" in app
    assert "const allCaptured = complete && expected.every(" in app
