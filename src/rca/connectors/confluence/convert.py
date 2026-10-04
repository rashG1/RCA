"""Convert Confluence storage format (XHTML with ac:/ri: macros) to markdown.

Markdown keeps what chunking and search need (headings, lists, tables, code) and drops presentation.
Unknown macros keep their body text, so a new macro type degrades to plain text instead of disappearing.
"""

from __future__ import annotations

import html
import re
import xml.etree.ElementTree as ET
from html.entities import name2codepoint

AC = "{http://atlassian.com/content}"
RI = "{http://atlassian.com/resource/identifier}"

_WRAPPER = (
    '<root xmlns:ac="http://atlassian.com/content" xmlns:ri="http://atlassian.com/resource/identifier" '
    'xmlns:at="http://atlassian.com/template">{}</root>'
)
_NAMED_ENTITY = re.compile(r"&([A-Za-z][A-Za-z0-9]*);")
_XML_ENTITIES = {"amp", "lt", "gt", "quot", "apos"}

_HEADINGS = {f"h{level}": level for level in range(1, 7)}
_BLOCK_TAGS = {
    *_HEADINGS,
    *("p", "ul", "ol", "table", "pre", "blockquote", "hr", "div", "section"),
    *(AC + "task-list", AC + "layout", AC + "layout-section", AC + "layout-cell"),
}
_SKIPPED_MACROS = {"toc", "children", "pagetree", "recently-updated", "contentbylabel", "attachments", "anchor"}
_INLINE_MACROS = {"status", "jira", "anchor"}
_PANELS = {"info": "Info", "note": "Note", "warning": "Warning", "tip": "Tip", "panel": "Note"}


def storage_to_markdown(storage: str) -> str:
    try:
        root = ET.fromstring(_WRAPPER.format(_NAMED_ENTITY.sub(_numeric_entity, storage)))
    except ET.ParseError:
        # Not well-formed XML: keep the words rather than lose the page.
        return _squash(html.unescape(re.sub(r"<[^>]+>", " ", storage))) + "\n"
    return "\n\n".join(_blocks(root)) + "\n"


def _numeric_entity(match: re.Match[str]) -> str:
    """XML only knows five named entities; turn HTML ones like &nbsp; into numeric ones."""
    name = match.group(1)
    if name in _XML_ENTITIES or name not in name2codepoint:
        return match.group(0)
    return f"&#{name2codepoint[name]};"


def _blocks(element: ET.Element) -> list[str]:
    """Markdown blocks for an element's children; loose inline content becomes paragraphs."""
    blocks: list[str] = []
    inline = [element.text or ""]
    for child in element:
        if _is_block(child):
            _flush(inline, blocks)
            blocks.extend(block for block in _block(child) if block)
            inline = [child.tail or ""]
        else:
            inline.append(_inline(child) + (child.tail or ""))
    _flush(inline, blocks)
    return blocks


def _flush(parts: list[str], blocks: list[str]) -> None:
    text = _squash("".join(parts))
    if text:
        blocks.append(text)


def _is_block(element: ET.Element) -> bool:
    if element.tag == AC + "structured-macro":
        return _macro_name(element) not in _INLINE_MACROS
    return element.tag in _BLOCK_TAGS


def _block(element: ET.Element) -> list[str]:
    tag = element.tag
    if tag in _HEADINGS:
        text = _text(element)
        return [f"{'#' * _HEADINGS[tag]} {text}"] if text else []
    if tag in ("ul", "ol"):
        return [_list(element, depth=0)]
    if tag == "table":
        return [_table(element)]
    if tag == "pre":
        return [_fence("".join(element.itertext()))]
    if tag == "hr":
        return ["---"]
    if tag == "blockquote":
        return [_quote(_blocks(element))]
    if tag == AC + "structured-macro":
        return _macro(element)
    if tag == AC + "task-list":
        return [_tasks(element)]
    return _blocks(element)  # p, div, section and layouts: just their content


def _macro(element: ET.Element) -> list[str]:
    name = _macro_name(element)
    if name in _SKIPPED_MACROS:
        return []
    plain = element.find(AC + "plain-text-body")
    if name in ("code", "noformat"):
        return [_fence(plain.text or "" if plain is not None else "", _param(element, "language"))]
    rich = element.find(AC + "rich-text-body")
    inner = _blocks(rich) if rich is not None else []
    if name in _PANELS:
        title = _param(element, "title")
        label = f"**{_PANELS[name]}{': ' + title if title else ''}:**"
        return [_quote([label, *inner])] if inner else []
    if name == "expand":
        return [f"**{_param(element, 'title') or 'Details'}**", *inner]
    if rich is None and plain is not None:
        return [_squash(plain.text or "")]
    return inner


def _inline(element: ET.Element) -> str:
    tag = element.tag
    if tag == "br":
        return " "
    if tag in ("strong", "b"):
        return _wrap(_text(element), "**")
    if tag == "code":
        return _wrap(_text(element), "`")
    if tag == AC + "link":
        return _link(element)
    if tag == AC + "structured-macro":
        name = _macro_name(element)
        if name == "status":
            return f"[{_param(element, 'title')}]"
        if name == "jira":
            return f"[{_param(element, 'key')}]"
        return ""
    if tag == AC + "image":
        attachment = element.find(RI + "attachment")
        return f"[image: {attachment.get(RI + 'filename')}]" if attachment is not None else "[image]"
    if tag in (AC + "emoticon", AC + "placeholder"):
        return ""
    if tag == "time":
        return element.get("datetime", "")
    if tag == RI + "user":
        return "@user"
    return _text(element)


def _text(element: ET.Element) -> str:
    return _squash((element.text or "") + "".join(_inline(child) + (child.tail or "") for child in element))


def _link(element: ET.Element) -> str:
    plain = element.find(AC + "plain-text-link-body")
    if plain is not None and plain.text:
        return plain.text.strip()
    rich = element.find(AC + "link-body")
    if rich is not None:
        return _text(rich)
    page = element.find(RI + "page")
    if page is not None:
        return page.get(RI + "content-title", "")
    return "@user" if element.find(RI + "user") is not None else ""


def _list(element: ET.Element, depth: int) -> str:
    lines: list[str] = []
    items = [child for child in element if child.tag == "li"]
    for number, item in enumerate(items, start=1):
        marker = f"{number}." if element.tag == "ol" else "-"
        text, nested = [item.text or ""], []
        for child in item:
            if child.tag in ("ul", "ol"):
                nested.append(_list(child, depth + 1))
            elif _is_block(child):
                text.append(" " + " ".join(_block(child)) + " ")
            else:
                text.append(_inline(child))
            text.append(child.tail or "")
        lines.append(f"{'  ' * depth}{marker} {_squash(''.join(text))}")
        lines.extend(nested)
    return "\n".join(lines)


def _table(element: ET.Element) -> str:
    rows = [[_cell(cell) for cell in row if cell.tag in ("th", "td")] for row in element.iter("tr")]
    rows = [row for row in rows if row]
    if not rows:
        return ""
    width = max(len(row) for row in rows)
    rows = [row + [""] * (width - len(row)) for row in rows]
    lines = [_row(rows[0]), "|" + " --- |" * width, *(_row(row) for row in rows[1:])]
    return "\n".join(lines)


def _row(cells: list[str]) -> str:
    return "| " + " | ".join(cells) + " |"


def _cell(element: ET.Element) -> str:
    return _squash(" ".join(_blocks(element))).replace("|", "\\|")


def _tasks(element: ET.Element) -> str:
    lines: list[str] = []
    for task in element.iter(AC + "task"):
        done = (task.findtext(AC + "task-status") or "").strip() == "complete"
        body = task.find(AC + "task-body")
        lines.append(f"- [{'x' if done else ' '}] {_text(body) if body is not None else ''}")
    return "\n".join(lines)


def _quote(blocks: list[str]) -> str:
    return "\n>\n".join("\n".join(f"> {line}" for line in block.splitlines()) for block in blocks)


def _fence(code: str, language: str = "") -> str:
    return f"```{language}\n{code.strip(chr(10))}\n```"


def _param(element: ET.Element, name: str) -> str:
    for param in element.findall(AC + "parameter"):
        if param.get(AC + "name") == name:
            return "".join(param.itertext()).strip()
    return ""


def _macro_name(element: ET.Element) -> str:
    return element.get(AC + "name", "")


def _wrap(text: str, mark: str) -> str:
    return f"{mark}{text}{mark}" if text else ""


def _squash(text: str) -> str:
    return re.sub(r"\s+", " ", text).strip()
