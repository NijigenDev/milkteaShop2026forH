"""Static theme and asset regression tests for MD3 styling and vendored icons.

Guards against regressions in:
  1. Bootstrap Icons referenced in HTML templates vs. vendored bootstrap-icons.min.css
  2. Bootstrap 5.3 --bs-btn-* token coverage on MD3 button variants
  3. Navbar active link color precedence (no !important on .navbar .nav-link color)
  4. Inline <code> casing preservation inside uppercase section headings
  5. Vertical flex centering on .btn-sm
  6. Keyboard :focus-visible rings on inputs and interactive controls
"""

import pathlib
import re

APP_DIR = pathlib.Path(__file__).resolve().parent.parent
WEB_DIR = APP_DIR / "web"
TEMPLATES_DIR = WEB_DIR / "templates"
APP_CSS_PATH = WEB_DIR / "static" / "css" / "app.css"
ICONS_CSS_PATH = WEB_DIR / "static" / "vendor" / "bootstrap-icons" / "bootstrap-icons.min.css"


def _strip_css_comments(css: str) -> str:
    return re.sub(r"/\*.*?\*/", "", css, flags=re.S)


def _css_blocks(css: str) -> list[tuple[str, str]]:
    cleaned = _strip_css_comments(css)
    return [
        (" ".join(sel.split()), body)
        for sel, body in re.findall(r"([^{}@]+)\{([^{}]*)\}", cleaned)
    ]


def test_all_template_bootstrap_icons_exist_in_vendored_css():
    icons_css = ICONS_CSS_PATH.read_text(encoding="utf-8")
    defined_icons = set(re.findall(r"\.(bi-[a-z0-9-]+):{1,2}before", icons_css))
    assert defined_icons, "Failed to parse icon definitions from bootstrap-icons.min.css"

    missing = []
    for template in sorted(TEMPLATES_DIR.rglob("*.html")):
        text = template.read_text(encoding="utf-8")
        for icon in sorted(set(re.findall(r"\bbi-[a-z0-9-]+\b", text))):
            if icon not in defined_icons:
                missing.append(f"{template.relative_to(APP_DIR)}: {icon}")

    assert not missing, f"Templates reference missing Bootstrap Icons: {missing}"


def test_button_variants_define_bootstrap_state_tokens():
    blocks = _css_blocks(APP_CSS_PATH.read_text(encoding="utf-8"))
    required_tokens = (
        "--bs-btn-color",
        "--bs-btn-bg",
        "--bs-btn-border-color",
        "--bs-btn-hover-bg",
        "--bs-btn-active-bg",
        "--bs-btn-disabled-bg",
        "--bs-btn-focus-shadow-rgb",
    )

    for variant in (
        ".btn-primary",
        ".btn-outline-primary",
        ".btn-outline-success",
        ".btn-outline-secondary",
        ".btn-outline-danger",
    ):
        matched_bodies = [
            body
            for sel, body in blocks
            if variant in [part.strip() for part in sel.split(",")]
        ]
        assert matched_bodies, f"Missing CSS rule for {variant}"
        combined = "\n".join(matched_bodies)
        for token in required_tokens:
            assert token in combined, f"{variant} is missing Bootstrap token {token}"


def test_btn_sm_centers_content_with_inline_flex():
    blocks = _css_blocks(APP_CSS_PATH.read_text(encoding="utf-8"))
    btn_sm_bodies = [body for sel, body in blocks if sel == ".btn-sm"]
    assert len(btn_sm_bodies) == 1, f"Expected a single .btn-sm rule, found {len(btn_sm_bodies)}"
    body = btn_sm_bodies[0]
    assert re.search(r"display\s*:\s*inline-flex\b", body)
    assert re.search(r"align-items\s*:\s*center\b", body)
    assert re.search(r"justify-content\s*:\s*center\b", body)


def test_navbar_nav_link_does_not_force_important_color():
    blocks = _css_blocks(APP_CSS_PATH.read_text(encoding="utf-8"))
    nav_link_blocks = [
        (sel, body)
        for sel, body in blocks
        if ".navbar .nav-link" in sel
    ]
    assert nav_link_blocks, "Missing .navbar .nav-link rules"
    for sel, body in nav_link_blocks:
        assert not re.search(r"(?<![a-z-])color\s*:[^;]*!important", body), (
            f"{sel} must not use !important on color"
        )
    active_blocks = [body for sel, body in blocks if sel == ".navbar .nav-link.active"]
    assert active_blocks, "Missing .navbar .nav-link.active rule"
    assert "--md-on-primary-container" in active_blocks[0]


def test_inline_code_preserves_original_casing():
    blocks = _css_blocks(APP_CSS_PATH.read_text(encoding="utf-8"))
    code_bodies = [body for sel, body in blocks if sel == "code"]
    assert code_bodies, "Missing code rule in app.css"
    assert re.search(r"text-transform\s*:\s*none\b", "\n".join(code_bodies))


def test_focus_visible_rings_and_no_bare_input_outline_suppression():
    css = _strip_css_comments(APP_CSS_PATH.read_text(encoding="utf-8"))
    blocks = _css_blocks(css)

    for required_selector in (
        ".drink-card:focus-visible",
        ".navbar .nav-link:focus-visible",
        ".chip:focus-visible",
        ".chip:has(input:focus-visible)",
        ".fold-summary:focus-visible",
        ".cart-bar-summary:focus-visible",
        ".btn:focus-visible",
        ".form-control:focus-visible",
        ".md-input:focus-visible",
    ):
        matched = [
            body
            for sel, body in blocks
            if required_selector in [part.strip() for part in sel.split(",")]
        ]
        assert matched, f"Missing :focus-visible rule for {required_selector}"
        assert "outline:" in "\n".join(matched) or "outline :" in "\n".join(matched)

    for forbidden_selector in (".form-control:focus", ".form-select:focus", ".md-input"):
        for sel, body in blocks:
            if forbidden_selector in [part.strip() for part in sel.split(",")]:
                assert not re.search(r"outline\s*:\s*(none|0)\b", body), (
                    f"{sel} must not suppress focus outlines with outline: none"
                )


def test_core_component_selectors_are_deduplicated():
    blocks = _css_blocks(APP_CSS_PATH.read_text(encoding="utf-8"))
    for selector in (
        ".navbar",
        ".navbar-brand",
        ".navbar .nav-link",
        ".card",
        ".card-title",
        ".table",
        ".btn-sm",
        ".badge",
        ".alert-info",
        ".list-group-item",
        ".menu-section",
        ".menu-group",
        ".tabular-nums",
    ):
        count = sum(1 for sel, _ in blocks if sel == selector)
        assert count == 1, f"Expected 1 rule for {selector}, found {count}"


def test_app_css_has_balanced_braces_and_no_orphaned_top_level_declarations():
    cleaned = _strip_css_comments(APP_CSS_PATH.read_text(encoding="utf-8"))
    depth = 0
    top_level_buf: list[str] = []
    in_string: str | None = None
    escaped = False

    for idx, ch in enumerate(cleaned):
        if in_string:
            if escaped:
                escaped = False
            elif ch == "\\":
                escaped = True
            elif ch == in_string:
                in_string = None
            continue

        if ch in ('"', "'"):
            in_string = ch
            continue

        if ch == "{":
            if depth == 0:
                prelude = "".join(top_level_buf).strip()
                assert ";" not in prelude, (
                    f"Found orphaned top-level CSS declaration before '{{': {prelude!r}"
                )
                top_level_buf.clear()
            depth += 1
        elif ch == "}":
            depth -= 1
            assert depth >= 0, f"Unmatched closing brace '}}' at offset {idx}"
        elif depth == 0:
            top_level_buf.append(ch)

    assert depth == 0, f"Unclosed '{{' in app.css (remaining depth: {depth})"
    trailing = "".join(top_level_buf).strip()
    assert not trailing, f"Found trailing orphaned top-level CSS text: {trailing!r}"


def test_cart_sheet_footer_and_summary_rules_are_parsed():
    blocks = _css_blocks(APP_CSS_PATH.read_text(encoding="utf-8"))
    footer_bodies = [body for sel, body in blocks if sel == ".cart-sheet .offcanvas-footer"]
    assert len(footer_bodies) == 1, (
        f"Expected 1 .cart-sheet .offcanvas-footer rule, found {len(footer_bodies)}"
    )
    footer_body = footer_bodies[0]
    assert re.search(r"flex-wrap\s*:\s*wrap\b", footer_body)
    assert re.search(r"align-items\s*:\s*center\b", footer_body)
    assert re.search(r"gap\s*:\s*\.5rem\s+\.75rem\b", footer_body)

    summary_bodies = [body for sel, body in blocks if sel == ".cart-sheet-summary"]
    assert len(summary_bodies) == 1, (
        f"Expected 1 .cart-sheet-summary rule, found {len(summary_bodies)}"
    )
    assert re.search(r"display\s*:\s*inline-flex\b", summary_bodies[0])


def test_app_css_contains_no_important_overrides():
    cleaned = _strip_css_comments(APP_CSS_PATH.read_text(encoding="utf-8"))
    matches = re.findall(r"!important", cleaned, flags=re.I)
    assert not matches, f"app.css must not contain !important overrides (found {len(matches)})"


def test_templates_contain_no_inline_style_attributes():
    offenders = []
    for template in sorted(TEMPLATES_DIR.rglob("*.html")):
        text = template.read_text(encoding="utf-8")
        for lineno, line in enumerate(text.splitlines(), start=1):
            if re.search(r"\bstyle\s*=", line, flags=re.I):
                offenders.append(f"{template.relative_to(APP_DIR)}:{lineno}: {line.strip()}")
    assert not offenders, "Templates must not use inline style attributes:\n" + "\n".join(offenders)
