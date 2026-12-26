"""Responsive navigation, sticky toolbar offset, and narrow-viewport layout tests."""

import pathlib
import re

APP_DIR = pathlib.Path(__file__).resolve().parent.parent
WEB_DIR = APP_DIR / "web"
TEMPLATES_DIR = WEB_DIR / "templates"
APP_CSS_PATH = WEB_DIR / "static" / "css" / "app.css"
MENU_JS_PATH = WEB_DIR / "static" / "js" / "menu.js"


def _strip_css_comments(css: str) -> str:
    return re.sub(r"/\*.*?\*/", "", css, flags=re.S)


def test_base_html_has_bootstrap_collapsible_navbar():
    html = (TEMPLATES_DIR / "base.html").read_text(encoding="utf-8")

    assert 'class="navbar navbar-expand-lg' in html
    assert 'class="navbar-toggler"' in html
    assert 'data-bs-toggle="collapse"' in html
    assert 'data-bs-target="#mainNavbar"' in html
    assert 'aria-controls="mainNavbar"' in html
    assert 'aria-expanded="false"' in html
    assert 'aria-label="' in html
    assert 'class="collapse navbar-collapse" id="mainNavbar"' in html

    # Both nav lists (role links and user/logout section) must be inside #mainNavbar
    collapse_idx = html.index('id="mainNavbar"')
    first_nav_idx = html.index('class="navbar-nav me-auto"')
    user_nav_idx = html.index('navbar-user-nav')
    assert collapse_idx < first_nav_idx < user_nav_idx


def test_me_html_wraps_points_table_in_table_responsive():
    html = (TEMPLATES_DIR / "me.html").read_text(encoding="utf-8")
    assert re.search(
        r'<div\s+class="table-responsive\s+table-flush">\s*<table\s+class="table mb-0">',
        html,
        flags=re.S,
    ), "Points ledger table in me.html must be wrapped in .table-responsive.table-flush"


def test_manager_html_wraps_recipe_editor_table_for_horizontal_scroll():
    html = (TEMPLATES_DIR / "manager.html").read_text(encoding="utf-8")
    assert re.search(
        r'<div\s+class="recipe-editor-table-wrap">\s*<table\s+class="recipe-editor-table">',
        html,
        flags=re.S,
    ), "recipe-editor-table in manager.html must be wrapped in .recipe-editor-table-wrap"


def test_app_css_defines_sticky_tokens_and_deduplicates_menu_group():
    css = _strip_css_comments(APP_CSS_PATH.read_text(encoding="utf-8"))

    assert re.search(r"--navbar-height\s*:\s*64px\s*;", css)
    assert re.search(r"--menu-toolbar-height\s*:", css)
    assert re.search(r"--sticky-menu-offset\s*:", css)

    toolbar_match = re.search(r"\.menu-toolbar\s*\{([^}]*)\}", css)
    assert toolbar_match, "Missing .menu-toolbar rule"
    assert re.search(r"top\s*:\s*var\(--navbar-height\)", toolbar_match.group(1))

    menu_group_rules = re.findall(r"\.menu-group\s*\{([^}]*)\}", css)
    assert len(menu_group_rules) == 1, f"Expected 1 .menu-group rule, found {len(menu_group_rules)}"
    assert "scroll-margin-top" in menu_group_rules[0]
    assert "var(--sticky-menu-offset)" in menu_group_rules[0]


def test_app_css_has_three_tier_responsive_breakpoints_and_mobile_rules():
    css = _strip_css_comments(APP_CSS_PATH.read_text(encoding="utf-8"))

    assert "@media (max-width: 991.98px)" in css
    assert "@media (max-width: 767.98px)" in css
    assert "@media (max-width: 575.98px)" in css

    # Stocker tabs horizontal scroll
    stocker_tabs = re.search(r"\.stocker-tabs\s*\{([^}]*)\}", css)
    assert stocker_tabs
    assert "flex-wrap: nowrap" in stocker_tabs.group(1)
    assert "overflow-x: auto" in stocker_tabs.group(1)

    # Manager drawer uses 100dvh with 100vh fallback
    drawer = re.search(r"\.manager-drawer\s*\{([^}]*)\}", css)
    assert drawer
    assert "height: 100vh;" in drawer.group(1)
    assert "height: 100dvh;" in drawer.group(1)

    # Recipe editor scroll wrapper
    recipe_wrap = re.search(r"\.recipe-editor-table-wrap\s*\{([^}]*)\}", css)
    assert recipe_wrap
    assert "overflow-x: auto" in recipe_wrap.group(1)

    # Right-side scroll shadow hint for responsive tables
    assert "background-attachment: local, scroll" in css


def test_menu_js_computes_dynamic_sticky_offset_for_intersection_observer():
    js = MENU_JS_PATH.read_text(encoding="utf-8")
    assert "computeStickyOffset" in js
    assert "--sticky-menu-offset" in js
    assert '"-96px 0px -65% 0px"' not in js
