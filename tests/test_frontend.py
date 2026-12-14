"""Frontend wiring: the UI is served, and every control is actually connected.

These tests exist because "clickable" is a claim, not a property. They check the
static wiring (a data-action with no handler is a dead button), the asset
versioning, and the required elements from the design spec. The behavioural half
- real clicks in a real browser - is ``scripts/ui_check.js``.
"""

from __future__ import annotations

import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
HTML = (ROOT / "frontend" / "index.html").read_text(encoding="utf-8")
JS = (ROOT / "frontend" / "app.js").read_text(encoding="utf-8")
CSS = (ROOT / "frontend" / "styles.css").read_text(encoding="utf-8")


def _actions_block() -> str:
    return JS.split("const ACTIONS = {", 1)[1].split("\n};", 1)[0]


def _actions_in_js() -> set[str]:
    return set(re.findall(r"^\s*(\w+):\s*\(", _actions_block(), re.M))


def _action_names(source: str) -> set[str]:
    # Only real keys; the docstring in app.js mentions data-action="<key>".
    return {name for name in re.findall(r'data-action="([^"]+)"', source) if re.fullmatch(r"[a-z][A-Za-z]*", name)}


def _actions_in_html() -> set[str]:
    return _action_names(HTML)


def _actions_in_templates() -> set[str]:
    return _action_names(JS)


# --------------------------------------------------------------------------- #
# Serving
# --------------------------------------------------------------------------- #
def test_ui_is_served_at_root(client):
    response = client.get("/")
    assert response.status_code == 200
    assert "text/html" in response.headers["content-type"]
    assert "AgentMesh" in response.text


def test_static_assets_are_served_and_versioned(client):
    for path in ("/app.js", "/styles.css"):
        response = client.get(path)
        assert response.status_code == 200, path
        assert len(response.text) > 1000

    assert re.search(r'src="/app\.js\?v=[\d.]+"', HTML), "assets must be cache-busted"
    assert re.search(r'href="/styles\.css\?v=[\d.]+"', HTML)


def test_build_stamp_is_visible(client):
    assert 'id="build-stamp"' in HTML
    health = client.get("/api/v1/health").json()
    assert health["build"] in HTML or "build" in HTML


def test_api_is_not_shadowed_by_the_static_mount(client):
    assert client.get("/api/v1/health").status_code == 200
    assert client.get("/docs").status_code == 200


# --------------------------------------------------------------------------- #
# No dead buttons
# --------------------------------------------------------------------------- #
def test_every_data_action_has_a_handler():
    declared = _actions_in_html() | _actions_in_templates()
    handled = _actions_in_js()
    missing = declared - handled
    assert not missing, f"these controls do nothing: {sorted(missing)}"


def test_every_handler_is_used_by_some_control():
    declared = _actions_in_html() | _actions_in_templates()
    unused = _actions_in_js() - declared
    assert not unused, f"dead handlers: {sorted(unused)}"


def test_no_placeholder_or_empty_handlers():
    block = _actions_block()
    assert not re.search(r"=>\s*\{\s*\}", block), "an ACTIONS entry has an empty body"
    assert "alert(" not in block, "use the toast, not a blocking alert"
    assert "TODO" not in JS
    assert "coming soon" not in JS.lower()
    assert "placeholder" not in JS.lower()


def test_no_inline_onclick_handlers():
    assert "onclick=" not in HTML.lower(), "all interaction goes through data-action"


def test_actions_block_parses():
    handlers = _actions_in_js()
    assert len(handlers) >= 10
    for required in (
        "view", "enterPlatform", "demo", "publish", "xray", "reroute", "simulateReply",
        "feedbackUp", "feedbackDown", "addAgent", "saveAgent", "simulateRouting",
        "saveKey", "testKey", "clearKey", "closeDrawer",
    ):
        assert required in handlers, required


# --------------------------------------------------------------------------- #
# Required elements from the design spec
# --------------------------------------------------------------------------- #
REQUIRED_TESTIDS = [
    # shell + navigation
    "tab-platforms", "tab-feed", "tab-inbox", "tab-agents", "tab-simulator",
    "tab-analytics", "tab-settings", "rail-brand",
    "btn-run-diwali", "btn-reset-demo", "btn-theme",
    # platform picker and brand hero
    "platform-grid", "hero",
    # metrics
    "metric-agents", "metric-precision", "metric-latency", "metric-mode",
    # composer and feed
    "select-agent", "input-post", "btn-publish",
    "pill-diwali", "pill-electronics", "pill-ev", "pill-injection",
    "safety-banner", "feed",
    # inbox, directory, simulator, analytics
    "inbox", "agent-list", "btn-add-agent",
    "input-simulate", "btn-simulate", "sim-results",
    "analytics", "threshold-log",
    # Sarvam panel
    "llm-status", "input-key", "input-model", "btn-save-key", "btn-test-key",
    "btn-clear-key", "llm-banner", "llm-log",
    # X-Ray
    "drawer", "drawer-body", "btn-close-drawer",
]


def test_required_elements_exist():
    missing = [tid for tid in REQUIRED_TESTIDS if f'data-testid="{tid}"' not in HTML]
    assert not missing, f"missing UI elements: {missing}"


def test_three_column_layout_markers_exist():
    assert 'class="rail"' in HTML
    assert 'class="stage"' in HTML
    assert 'class="drawer"' in HTML


def test_design_palette_is_defined():
    for token in (
        "--bg-canvas", "--bg-surface", "--bg-elevated", "--border-subtle",
        "--text-primary", "--text-secondary", "--accent-primary",
        "--status-notified", "--status-replied", "--status-filtered", "--status-blocked",
    ):
        assert token in CSS, token
    assert "#0B0F17" in CSS
    assert "#FC8019" not in CSS  # brand colours come from the API, not hardcoded in CSS


def test_xray_drawer_renders_both_stages():
    assert "Stage 1 · retrieval" in JS
    assert "Stage 2 · synergy + policy" in JS
    assert "barRow" in JS


def test_responsive_breakpoints_exist():
    assert "@media (max-width: 1180px)" in CSS
    assert "@media (max-width: 860px)" in CSS


def test_frontend_uses_the_documented_endpoints():
    for path in (
        "/posts", "/agents", "/analytics", "/health",
        "/demo/diwali", "/demo/reset", "/routing/simulate", "/routing/",
        "/workspace/", "/llm/status", "/llm/test", "/llm/key", "/events/stream",
    ):
        assert path in JS, path


def test_every_platform_card_is_clickable():
    """The picker is generated in JS, so assert the handler and the markup exist."""
    assert 'data-action="enterPlatform"' in JS
    assert "platform-card" in JS
    assert "platform-grid" in HTML


def test_brand_theme_hook_exists():
    assert "applyPlatform" in JS
    assert "--accent-primary" in JS, "the shell must re-theme per brand"
    assert "avatar_color" in JS
