"""Write a Design Document's page and its Committed bundle from the skill's template.

Usage:
  python3 render_design.py page --out <index.html>
  python3 render_design.py bundle --data <data.json> --out <directory>

`page` writes the page a Refiner publishes: the template with `tokens.css` inlined whole.
`bundle` reads the `data.json` of a pinned version and writes `design.md`, `index.md`,
`log.md` and a self-contained `design.html` into the directory, which the skill names as the
`design/<slug>/` root of the Node the Change designs. `design.html` carries the pinned data and
loads nothing over the network.

The script reads only the files it names and imports only the standard library.
"""

from __future__ import annotations

import argparse
import json
import re
import sys
from collections.abc import Mapping, Sequence
from pathlib import Path

SKILL_ROOT = Path(__file__).resolve().parents[1]
TEMPLATE = SKILL_ROOT / "assets" / "design-document.html"
TOKENS = SKILL_ROOT / "assets" / "tokens.css"
TOKENS_MARKER = "/* @tokens: the page writer inlines assets/tokens.css here. */"
SCRIPT_OPEN = "<script>"
REMOTE_IMPORT = re.compile(r"^\s*@import\s+url\([^)]*\)\s*;\s*$", re.MULTILINE)
COLLECTIONS = ("meta", "sections", "issues")


class RenderError(Exception):
    """An input the script cannot use; the message names it."""


def page(template: str, tokens: str) -> str:
    """Return the page a Refiner publishes, with `tokens.css` inlined whole."""
    if template.count(TOKENS_MARKER) != 1:
        raise RenderError("the template holds the tokens marker not exactly once")
    return template.replace(TOKENS_MARKER, tokens)


def offline_tokens(tokens: str) -> str:
    """Return `tokens.css` without the remote font import, so the page loads nothing."""
    return REMOTE_IMPORT.sub("", tokens)


def embedded_data(data: Mapping[str, object]) -> str:
    """Return the pinned data as a JSON script element that no closing tag can end."""
    text = json.dumps(data, ensure_ascii=False, sort_keys=True)
    text = text.replace("<", "\\u003c").replace(">", "\\u003e").replace("&", "\\u0026")
    return '<script type="application/json" id="design-data">' + text + "</script>\n"


def design_html(template: str, tokens: str, data: Mapping[str, object]) -> str:
    """Return the self-contained `design.html` of a pinned `data.json`."""
    html = page(template, offline_tokens(tokens))
    if html.count(SCRIPT_OPEN) != 1:
        raise RenderError("the template holds its script element not exactly once")
    return html.replace(SCRIPT_OPEN, embedded_data(data) + SCRIPT_OPEN)


def documents(data: Mapping[str, object], name: str) -> list[dict[str, object]]:
    """Return the documents of one collection, each its `data` with its `id`."""
    collection = data.get(name)
    if not isinstance(collection, Mapping):
        raise RenderError(f"data.json holds no collection {name!r}")
    items = collection.get("items")
    if not isinstance(items, list):
        raise RenderError(f"the collection {name!r} holds no items list")
    out: list[dict[str, object]] = []
    for item in items:
        if not isinstance(item, Mapping) or not isinstance(item.get("data"), Mapping):
            raise RenderError(f"an item of {name!r} holds no data object")
        out.append({"id": item.get("id"), **item["data"]})
    return out


def meta_of(data: Mapping[str, object]) -> dict[str, object]:
    for document in documents(data, "meta"):
        if document.get("id") == "doc":
            return document
    raise RenderError("the collection 'meta' holds no document 'doc'")


def strings(value: object) -> list[str]:
    return [str(item) for item in value] if isinstance(value, list) else []


def design_md(data: Mapping[str, object]) -> str:
    """Return `design.md`: every section and every issue the data holds."""
    meta = meta_of(data)
    change = meta.get("change") if isinstance(meta.get("change"), Mapping) else {}
    lines = [
        "---",
        "type: Design Document",
        f"title: {json.dumps(str(meta.get('title', '')), ensure_ascii=False)}",
        f"state: {json.dumps(str(meta.get('state', '')), ensure_ascii=False)}",
        "---",
        "",
        f"# {meta.get('title', '')}",
        "",
        f"- State: {meta.get('state', '')}",
        f"- Change: [{change.get('label', '')}]({change.get('url', '')})",
        f"- Decider: {meta.get('decider', '')}",
        f"- Author: {meta.get('author', '')}",
        f"- Base: {meta.get('base', '')}",
        "",
        f"**Objective:** {meta.get('objective', '')}",
        "",
    ]
    issues = sorted(documents(data, "issues"), key=lambda issue: int(str(issue.get("n", 0))))
    open_issues = [issue for issue in issues if issue.get("status") != "resolved"]
    resolved = [issue for issue in issues if issue.get("status") == "resolved"]
    lines += ["## Open issues", ""]
    lines += [line for issue in open_issues for line in issue_lines(issue)] or ["None.", ""]
    for section in sorted(documents(data, "sections"), key=lambda section: int(str(section.get("order", 0)))):
        lines += [f"## {section.get('title', '')}", ""]
        for paragraph in strings(section.get("paragraphs")):
            lines += [paragraph, ""]
        items = strings(section.get("items"))
        if items:
            lines += [f"- {item}" for item in items] + [""]
        if section.get("pre"):
            lines += ["```text", str(section["pre"]), "```", ""]
        for paragraph in strings(section.get("after")):
            lines += [paragraph, ""]
    lines += ["## Resolved issues", ""]
    lines += [line for issue in resolved for line in issue_lines(issue)] or ["None.", ""]
    return "\n".join(lines).rstrip("\n") + "\n"


def issue_lines(issue: Mapping[str, object]) -> list[str]:
    lines = [f"### {issue.get('n', '')}. {issue.get('title', '')}", "", f"**Question:** {issue.get('question', '')}", ""]
    options = issue.get("options") if isinstance(issue.get("options"), list) else []
    for index, option in enumerate(options):
        if not isinstance(option, Mapping):
            continue
        letter = chr(65 + index)
        recommended = " (recommended)" if option.get("id") == issue.get("recommended") else ""
        lines += [f"**{letter}. {option.get('label', '')}**{recommended}", ""]
        rows = option.get("rows") if isinstance(option.get("rows"), list) else []
        lines += [f"- {row[0]}: {row[1]}" for row in rows if isinstance(row, list) and len(row) == 2] + [""]
    if issue.get("why"):
        lines += [f"**Recommendation:** {issue['why']}", ""]
    if issue.get("decision"):
        decided = ", ".join(str(issue[key]) for key in ("decidedBy", "decidedAt") if issue.get(key))
        lines += [f"**Decision:** {issue['decision']}" + (f" ({decided})" if decided else ""), ""]
    return lines


def index_md(data: Mapping[str, object]) -> str:
    meta = meta_of(data)
    return (
        f"# {meta.get('title', '')}\n\n"
        f"- [design.md](design.md): the Design Document, {meta.get('state', '')}.\n"
        "- [design.html](design.html): the same document as a page that renders offline.\n"
        "- [log.md](log.md): its dated log, newest first.\n"
    )


def log_md(data: Mapping[str, object]) -> str:
    entries = strings(meta_of(data).get("log"))
    return "# Log\n\n" + ("".join(f"- {entry}\n" for entry in entries) or "None.\n")


def bundle(template: str, tokens: str, data: Mapping[str, object]) -> dict[str, str]:
    """Return each file of the Committed bundle by its name."""
    return {
        "design.md": design_md(data),
        "index.md": index_md(data),
        "log.md": log_md(data),
        "design.html": design_html(template, tokens, data),
    }


def read_json(path: Path) -> Mapping[str, object]:
    try:
        value = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as error:
        raise RenderError(f"cannot read {path}: {error}") from error
    if not isinstance(value, Mapping) or any(name not in value for name in COLLECTIONS):
        raise RenderError(f"{path} holds no object with the collections {', '.join(COLLECTIONS)}")
    return value


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    commands = parser.add_subparsers(dest="command", required=True)
    page_command = commands.add_parser("page")
    page_command.add_argument("--out", type=Path, required=True)
    bundle_command = commands.add_parser("bundle")
    bundle_command.add_argument("--data", type=Path, required=True)
    bundle_command.add_argument("--out", type=Path, required=True)
    arguments = parser.parse_args(argv)
    try:
        template = TEMPLATE.read_text(encoding="utf-8")
        tokens = TOKENS.read_text(encoding="utf-8")
        if arguments.command == "page":
            arguments.out.write_text(page(template, tokens), encoding="utf-8")
            written = [str(arguments.out)]
        else:
            files = bundle(template, tokens, read_json(arguments.data))
            arguments.out.mkdir(parents=True, exist_ok=True)
            for name, text in files.items():
                (arguments.out / name).write_text(text, encoding="utf-8")
            written = [str(arguments.out / name) for name in files]
    except (OSError, RenderError) as error:
        print(json.dumps({"status": "failed", "detail": str(error)}))
        return 2
    print(json.dumps({"status": "succeeded", "written": written}))
    return 0


if __name__ == "__main__":
    sys.exit(main())
