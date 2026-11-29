"""A small Markdown reader for exporting reports to other formats.

It covers what reports contain: headings, paragraphs, bullet and numbered lists (nested
by indentation), GitHub-style tables, block quotes, code blocks, horizontal rules, and
inline bold, italics, code and links. Anything else is kept as plain text, so nothing
in a report is ever lost on export, only unstyled.
"""

import re
from dataclasses import dataclass, field


@dataclass(frozen=True)
class Span:
    """A run of text with one set of styles."""

    text: str
    bold: bool = False
    italic: bool = False
    code: bool = False
    link: str | None = None


Inline = list[Span]


@dataclass
class Heading:
    level: int  # 1 to 6
    content: Inline


@dataclass
class Paragraph:
    content: Inline


@dataclass
class ListItem:
    content: Inline
    level: int  # 0 for top-level items, 1 for items nested under them, ...
    ordered: bool


@dataclass
class ListBlock:
    items: list[ListItem] = field(default_factory=list)


@dataclass
class Table:
    header: list[Inline]
    rows: list[list[Inline]]


@dataclass
class Quote:
    content: Inline


@dataclass
class Code:
    text: str


@dataclass
class Rule:
    pass


Block = Heading | Paragraph | ListBlock | Table | Quote | Code | Rule

_HEADING = re.compile(r"^(#{1,6})\s+(.*?)\s*#*\s*$")
_LIST_ITEM = re.compile(r"^(\s*)([-*+]|\d{1,9}[.)])\s+(.*)$")
_RULE = re.compile(r"^\s{0,3}([-*_])(\s*\1){2,}\s*$")
_FENCE = re.compile(r"^\s{0,3}(```|~~~)")
_TABLE_DIVIDER = re.compile(r"^\s*\|?\s*:?-{2,}:?\s*(\|\s*:?-{2,}:?\s*)*\|?\s*$")


def _split_row(line: str) -> list[str]:
    line = line.strip()
    if line.startswith("|"):
        line = line[1:]
    if line.endswith("|") and not line.endswith("\\|"):
        line = line[:-1]
    cells = re.split(r"(?<!\\)\|", line)
    return [cell.strip().replace("\\|", "|") for cell in cells]


def parse(markdown: str) -> list[Block]:
    lines = markdown.replace("\r\n", "\n").replace("\r", "\n").split("\n")
    blocks: list[Block] = []
    paragraph: list[str] = []
    index = 0

    def flush_paragraph() -> None:
        if paragraph:
            blocks.append(Paragraph(parse_inline(" ".join(p.strip() for p in paragraph))))
            paragraph.clear()

    while index < len(lines):
        line = lines[index]
        stripped = line.strip()

        if not stripped:
            flush_paragraph()
            index += 1
            continue

        fence = _FENCE.match(line)
        if fence:
            flush_paragraph()
            marker = fence.group(1)
            code: list[str] = []
            index += 1
            while index < len(lines) and not lines[index].strip().startswith(marker):
                code.append(lines[index])
                index += 1
            blocks.append(Code("\n".join(code)))
            index += 1  # the closing fence
            continue

        heading = _HEADING.match(line)
        if heading and not line.startswith((" " * 4, "\t")):
            flush_paragraph()
            blocks.append(Heading(len(heading.group(1)), parse_inline(heading.group(2))))
            index += 1
            continue

        if _RULE.match(line):
            flush_paragraph()
            blocks.append(Rule())
            index += 1
            continue

        if (
            "|" in line
            and index + 1 < len(lines)
            and _TABLE_DIVIDER.match(lines[index + 1])
            and "|" in lines[index + 1]
        ):
            flush_paragraph()
            header = [parse_inline(cell) for cell in _split_row(line)]
            rows: list[list[Inline]] = []
            index += 2
            while index < len(lines) and "|" in lines[index] and lines[index].strip():
                cells = [parse_inline(cell) for cell in _split_row(lines[index])]
                # Pad or trim to the header's width, as GitHub does.
                cells = (cells + [[] for _ in header])[: len(header)]
                rows.append(cells)
                index += 1
            blocks.append(Table(header, rows))
            continue

        if stripped.startswith(">"):
            flush_paragraph()
            quoted: list[str] = []
            while index < len(lines) and lines[index].strip().startswith(">"):
                quoted.append(lines[index].strip()[1:].strip())
                index += 1
            blocks.append(Quote(parse_inline(" ".join(q for q in quoted if q))))
            continue

        item = _LIST_ITEM.match(line)
        if item and not paragraph:
            block = ListBlock()
            indents: list[int] = []  # indentation of each open nesting level
            while index < len(lines):
                current = lines[index]
                match = _LIST_ITEM.match(current)
                if match:
                    indent = len(match.group(1).expandtabs(4))
                    while indents and indent < indents[-1]:
                        indents.pop()
                    if not indents or indent > indents[-1]:
                        indents.append(indent)
                    block.items.append(
                        ListItem(
                            parse_inline(match.group(3)),
                            level=min(len(indents) - 1, 8),
                            ordered=match.group(2)[0].isdigit(),
                        )
                    )
                    index += 1
                elif current.strip() and current.startswith((" ", "\t")) and block.items:
                    # A continuation line of the previous item.
                    last = block.items[-1]
                    last.content = [*last.content, Span(" "), *parse_inline(current.strip())]
                    index += 1
                else:
                    break
            blocks.append(block)
            continue

        paragraph.append(line)
        index += 1

    flush_paragraph()
    return blocks


# --- Inline ----------------------------------------------------------------------------

_INLINE = re.compile(
    r"\\(?P<escaped>[\\`*_{}\[\]()#+\-.!|<>~])"
    r"|(?P<code>`+)(?P<code_text>.+?)(?P=code)"
    r"|\[(?P<link_text>[^\]]+)\]\((?P<link_url>[^)\s]+)(?:\s+\"[^\"]*\")?\)"
    r"|<(?P<auto>(?:https?://|mailto:)[^>\s]+)>"
    r"|(?P<strong>\*\*|__)(?P<strong_text>.+?)(?P=strong)"
    r"|(?<![\w*])\*(?P<em_star>[^*\s](?:[^*]*[^*\s])?)\*(?![\w*])"
    r"|(?<![\w_])_(?P<em_under>[^_\s](?:[^_]*[^_\s])?)_(?![\w_])"
)
_ESCAPE = re.compile(r"\\([\\`*_{}\[\]()#+\-.!|<>~])")


def _unescape(text: str) -> str:
    return _ESCAPE.sub(r"\1", text)


def parse_inline(
    text: str, *, bold: bool = False, italic: bool = False, link: str | None = None
) -> Inline:
    spans: Inline = []
    position = 0
    for match in _INLINE.finditer(text):
        if match.start() > position:
            spans.append(Span(_unescape(text[position : match.start()]), bold, italic, link=link))
        if match.group("escaped"):
            spans.append(Span(match.group("escaped"), bold, italic, link=link))
        elif match.group("code"):
            spans.append(Span(match.group("code_text").strip(), bold, italic, True, link))
        elif match.group("link_text"):
            spans += parse_inline(
                match.group("link_text"), bold=bold, italic=italic, link=match.group("link_url")
            )
        elif match.group("auto"):
            url = match.group("auto")
            spans.append(Span(url, bold, italic, link=url))
        elif match.group("strong"):
            spans += parse_inline(match.group("strong_text"), bold=True, italic=italic, link=link)
        else:
            inner = match.group("em_star") or match.group("em_under")
            spans += parse_inline(inner, bold=bold, italic=True, link=link)
        position = match.end()
    if position < len(text):
        spans.append(Span(_unescape(text[position:]), bold, italic, link=link))
    return [span for span in spans if span.text]


def plain_text(content: Inline) -> str:
    return "".join(span.text for span in content)
