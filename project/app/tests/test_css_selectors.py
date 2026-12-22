"""样式表防回归校验：禁止 app.css 出现重复的顶层选择器。

历史上 ``project/app/web/static/css/app.css`` 前后两段重复声明了 26 个 MD3 组件选择器，
导致修改前段规则可能被后段覆盖或因 ``!important`` 产生隐蔽冲突。
本测试解析顶层规则块，确保每个顶层选择器在文件内唯一，并核对关键合并属性未被遗漏。
"""

from collections import defaultdict
import pathlib
import re

APP_CSS = (
    pathlib.Path(__file__).resolve().parent.parent
    / "web"
    / "static"
    / "css"
    / "app.css"
)


def _strip_css_comments(css_text: str) -> str:
    """移除 CSS 块注释，同时保留换行符以维持行号一致。"""
    out = []
    i = 0
    n = len(css_text)
    in_quote = None
    while i < n:
        ch = css_text[i]
        if in_quote:
            out.append(ch)
            if ch == "\\" and i + 1 < n:
                i += 1
                out.append(css_text[i])
            elif ch == in_quote:
                in_quote = None
            i += 1
        elif ch in ("'", '"'):
            in_quote = ch
            out.append(ch)
            i += 1
        elif ch == "/" and i + 1 < n and css_text[i + 1] == "*":
            end = css_text.find("*/", i + 2)
            if end == -1:
                out.append("\n" * css_text[i:].count("\n"))
                break
            out.append("\n" * css_text[i : end + 2].count("\n"))
            i = end + 2
        else:
            out.append(ch)
            i += 1
    return "".join(out)


def _normalize_selector(selector: str) -> str:
    """规范化选择器空白，便于跨换行写法比较。"""
    collapsed = re.sub(r"\s+", " ", selector).strip()
    return re.sub(r"\s*,\s*", ", ", collapsed)


def parse_top_level_rules(css_text: str) -> list[tuple[int, str, str]]:
    """解析顶层非 @ 规则，返回 ``(起始行号, 规范化选择器, 声明体)`` 列表。"""
    clean = _strip_css_comments(css_text)
    rules: list[tuple[int, str, str]] = []
    i = 0
    n = len(clean)
    in_quote = None

    while i < n:
        while i < n and clean[i].isspace():
            i += 1
        if i >= n:
            break

        start = i
        while i < n:
            ch = clean[i]
            if in_quote:
                if ch == "\\" and i + 1 < n:
                    i += 2
                    continue
                if ch == in_quote:
                    in_quote = None
                i += 1
                continue
            if ch in ("'", '"'):
                in_quote = ch
                i += 1
                continue
            if ch in ("{", ";"):
                break
            i += 1

        if i >= n:
            break

        prelude = clean[start:i].strip()
        line_no = clean[:start].count("\n") + 1

        if clean[i] == ";":
            i += 1
            continue

        # clean[i] == "{"
        body_start = i + 1
        depth = 1
        i += 1
        while i < n and depth > 0:
            ch = clean[i]
            if in_quote:
                if ch == "\\" and i + 1 < n:
                    i += 2
                    continue
                if ch == in_quote:
                    in_quote = None
                i += 1
                continue
            if ch in ("'", '"'):
                in_quote = ch
                i += 1
                continue
            if ch == "{":
                depth += 1
            elif ch == "}":
                depth -= 1
            i += 1

        body = clean[body_start : i - 1].strip()
        if prelude and not prelude.startswith("@"):
            rules.append((line_no, _normalize_selector(prelude), body))

    return rules


def find_duplicate_top_level_selectors(css_text: str) -> dict[str, list[int]]:
    """返回出现超过一次的顶层选择器及其所有起始行号。"""
    occurrences: dict[str, list[int]] = defaultdict(list)
    for line_no, selector, _ in parse_top_level_rules(css_text):
        occurrences[selector].append(line_no)
    return {sel: lines for sel, lines in occurrences.items() if len(lines) > 1}


def _parse_declarations(body: str) -> dict[str, str]:
    decls: dict[str, str] = {}
    for part in body.split(";"):
        part = part.strip()
        if ":" in part:
            prop, val = part.split(":", 1)
            decls[prop.strip().lower()] = re.sub(r"\s+", " ", val.strip())
    return decls


def test_app_css_has_no_duplicate_top_level_selectors():
    css_text = APP_CSS.read_text(encoding="utf-8")
    duplicates = find_duplicate_top_level_selectors(css_text)
    assert not duplicates, f"app.css 存在重复顶层选择器: {duplicates}"


def test_consolidated_rules_retain_active_declarations():
    """确保合并后的 8 个关键选择器保留了原前段生效属性及 !important 优先级。"""
    css_text = APP_CSS.read_text(encoding="utf-8")
    rule_map = {
        selector: _parse_declarations(body)
        for _, selector, body in parse_top_level_rules(css_text)
    }

    expected = {
        ".navbar": {"min-height": "64px"},
        ".navbar-brand": {"font-size": "1.375rem"},
        ".navbar .nav-link": {
            "color": "var(--md-on-surface-variant) !important",
            "font-weight": "500",
            "letter-spacing": ".1px",
        },
        ".card": {
            "background-color": "var(--md-surface)",
            "overflow": "hidden",
        },
        ".table": {
            "--bs-table-bg": "transparent",
            "border-color": "var(--md-outline-variant)",
        },
        ".table > :not(caption) > * > *": {
            "background-color": "transparent",
        },
        ".form-control:focus, .form-select:focus": {
            "border-color": "transparent",
            "border-bottom": "2px solid var(--md-primary)",
            "outline": "none",
        },
        ".list-group-item": {
            "border-color": "var(--md-outline-variant)",
            "background-color": "var(--md-surface)",
        },
    }

    for selector, props in expected.items():
        assert selector in rule_map, f"缺少合并后的选择器: {selector}"
        decls = rule_map[selector]
        for prop, val in props.items():
            assert decls.get(prop) == val, (
                f"{selector} 缺少或变更了声明 {prop}: 期望 {val!r}, 实际 {decls.get(prop)!r}"
            )


def test_duplicate_selector_detector_actually_detects():
    """验证器自检：构造含重复顶层选择器的样本必须被检出，且忽略 @font-face。"""
    sample = """
    @font-face { font-family: 'Roboto'; font-weight: 400; }
    @font-face { font-family: 'Roboto'; font-weight: 500; }
    .card { background-color: #fff; }
    /* .card { color: red; } */
    .form-control,
    .form-select { border: 0; }
    .card { border-radius: 16px; }
    .form-control, .form-select { color: #111; }
    """
    duplicates = find_duplicate_top_level_selectors(sample)
    assert set(duplicates.keys()) == {".card", ".form-control, .form-select"}
    assert all(len(lines) == 2 for lines in duplicates.values())
