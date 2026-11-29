"""Write a report as a Word document (.docx), with no third-party dependencies.

A .docx file is a zip of XML parts. We write the few that Word, LibreOffice, Google Docs
and Pages need: the document, its styles, list numbering, hyperlink relationships and
basic properties (title, author). Styles use Word's built-in names (Title, Heading 1,
List Bullet, ...) so the document picks up the reader's own theme when restyled.
"""

import io
import re
import zipfile
from datetime import UTC, datetime
from xml.sax.saxutils import escape, quoteattr

from anvesha.exports.markdown import (
    Block,
    Code,
    Heading,
    Inline,
    ListBlock,
    Paragraph,
    Quote,
    Rule,
    Span,
    Table,
    parse,
)

MEDIA_TYPE = "application/vnd.openxmlformats-officedocument.wordprocessingml.document"

_W = "http://schemas.openxmlformats.org/wordprocessingml/2006/main"
_R = "http://schemas.openxmlformats.org/officeDocument/2006/relationships"
_REL_HYPERLINK = f"{_R}/hyperlink"
# Characters XML 1.0 can't contain, even escaped.
_INVALID_XML = re.compile("[\x00-\x08\x0b\x0c\x0e-\x1f￾￿]")
_SAFE_LINK = re.compile(r"^(https?://|mailto:)", re.I)
BULLET_NUM_ID = 1
# Numbered lists each get their own numbering instance (so each starts at 1), from here.
FIRST_ORDERED_NUM_ID = 2


def _text(value: str) -> str:
    return escape(_INVALID_XML.sub("", value))


class _Writer:
    def __init__(self) -> None:
        self.body: list[str] = []
        self.links: dict[str, str] = {}  # url -> relationship id
        self.ordered_lists = 0

    # Inline -----------------------------------------------------------------------------

    def _run(self, span: Span, *, force_bold: bool = False) -> str:
        props: list[str] = []
        if span.link and _SAFE_LINK.match(span.link):
            props.append('<w:rStyle w:val="Hyperlink"/>')
        if span.bold or force_bold:
            props.append("<w:b/>")
        if span.italic:
            props.append("<w:i/>")
        if span.code:
            props.append('<w:rFonts w:ascii="Consolas" w:hAnsi="Consolas" w:cs="Consolas"/>')
        rpr = f"<w:rPr>{''.join(props)}</w:rPr>" if props else ""
        return f'<w:r>{rpr}<w:t xml:space="preserve">{_text(span.text)}</w:t></w:r>'

    def _inline(self, content: Inline, *, force_bold: bool = False) -> str:
        out: list[str] = []
        for span in content:
            run = self._run(span, force_bold=force_bold)
            if span.link and _SAFE_LINK.match(span.link):
                rel = self.links.setdefault(span.link, f"rIdLink{len(self.links) + 1}")
                out.append(f'<w:hyperlink r:id="{rel}" w:history="1">{run}</w:hyperlink>')
            else:
                out.append(run)
        return "".join(out)

    def _paragraph(self, content: str, style: str | None = None, extra: str = "") -> None:
        ppr = f'<w:pStyle w:val="{style}"/>' if style else ""
        props = f"<w:pPr>{ppr}{extra}</w:pPr>" if ppr or extra else ""
        self.body.append(f"<w:p>{props}{content}</w:p>")

    # Blocks -----------------------------------------------------------------------------

    def block(self, block: Block, *, first_heading: bool) -> None:
        if isinstance(block, Heading):
            style = "Title" if block.level == 1 and first_heading else f"Heading{block.level}"
            self._paragraph(self._inline(block.content), style)
        elif isinstance(block, Paragraph):
            self._paragraph(self._inline(block.content))
        elif isinstance(block, Quote):
            self._paragraph(self._inline(block.content), "Quote")
        elif isinstance(block, Code):
            for line in block.text.split("\n") or [""]:
                self._paragraph(self._run(Span(line, code=True)), "CodeBlock")
        elif isinstance(block, Rule):
            self._paragraph(
                "",
                extra='<w:pBdr><w:bottom w:val="single" w:sz="6" w:space="1" w:color="999999"/>'
                "</w:pBdr>",
            )
        elif isinstance(block, ListBlock):
            self._list(block)
        elif isinstance(block, Table):
            self._table(block)

    def _list(self, block: ListBlock) -> None:
        ordered_num: int | None = None
        for item in block.items:
            if item.ordered:
                if ordered_num is None:
                    ordered_num = FIRST_ORDERED_NUM_ID + self.ordered_lists
                    self.ordered_lists += 1
                num_id, style = ordered_num, "ListNumber"
            else:
                num_id, style = BULLET_NUM_ID, "ListBullet"
            numbering = (
                f'<w:numPr><w:ilvl w:val="{item.level}"/><w:numId w:val="{num_id}"/></w:numPr>'
            )
            self._paragraph(self._inline(item.content), style, numbering)

    def _table(self, table: Table) -> None:
        border = '<w:{side} w:val="single" w:sz="4" w:space="0" w:color="A0A0A0"/>'
        borders = "".join(
            border.format(side=side)
            for side in ("top", "left", "bottom", "right", "insideH", "insideV")
        )
        rows = [table.header, *table.rows]
        out = [
            "<w:tbl><w:tblPr>"
            '<w:tblW w:w="5000" w:type="pct"/>'
            f"<w:tblBorders>{borders}</w:tblBorders>"
            '<w:tblCellMar><w:left w:w="80" w:type="dxa"/><w:right w:w="80" w:type="dxa"/>'
            "</w:tblCellMar>"
            "</w:tblPr><w:tblGrid>" + "".join("<w:gridCol/>" for _ in table.header) + "</w:tblGrid>"
        ]
        for row_index, row in enumerate(rows):
            header = row_index == 0
            row_props = "<w:trPr><w:tblHeader/></w:trPr>" if header else ""
            cells = "".join(
                "<w:tc><w:tcPr>"
                + ('<w:shd w:val="clear" w:color="auto" w:fill="EDEDED"/>' if header else "")
                + '</w:tcPr><w:p><w:pPr><w:spacing w:before="40" w:after="40"/></w:pPr>'
                + self._inline(cell, force_bold=header)
                + "</w:p></w:tc>"
                for cell in row
            )
            out.append(f"<w:tr>{row_props}{cells}</w:tr>")
        out.append("</w:tbl>")
        self.body.append("".join(out))
        self._paragraph("")  # Word needs a paragraph between a table and what follows

    # Parts ------------------------------------------------------------------------------

    def document_xml(self) -> str:
        return (
            '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
            f'<w:document xmlns:w="{_W}" xmlns:r="{_R}"><w:body>'
            + "".join(self.body)
            + '<w:sectPr><w:pgSz w:w="11906" w:h="16838"/>'
            '<w:pgMar w:top="1440" w:right="1440" w:bottom="1440" w:left="1440" '
            'w:header="708" w:footer="708" w:gutter="0"/></w:sectPr>'
            "</w:body></w:document>"
        )

    def relationships_xml(self) -> str:
        rels = [
            f'<Relationship Id="rIdStyles" Type="{_R}/styles" Target="styles.xml"/>',
            f'<Relationship Id="rIdNumbering" Type="{_R}/numbering" Target="numbering.xml"/>',
        ]
        rels += [
            f'<Relationship Id="{rel}" Type="{_REL_HYPERLINK}" '
            f'Target={quoteattr(_INVALID_XML.sub("", url))} TargetMode="External"/>'
            for url, rel in self.links.items()
        ]
        return (
            '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
            '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
            + "".join(rels)
            + "</Relationships>"
        )

    def numbering_xml(self) -> str:
        def levels(ordered: bool) -> str:
            out = []
            for level in range(9):
                indent = 720 * (level + 1)
                if ordered:
                    fmt, text = (
                        ("decimal", "lowerLetter", "lowerRoman")[level % 3],
                        f"%{level + 1}.",
                    )
                else:
                    fmt, text = "bullet", ("•", "◦", "▪")[level % 3]
                out.append(
                    f'<w:lvl w:ilvl="{level}"><w:start w:val="1"/><w:numFmt w:val="{fmt}"/>'
                    f'<w:lvlText w:val="{text}"/><w:lvlJc w:val="left"/>'
                    f'<w:pPr><w:ind w:left="{indent}" w:hanging="360"/></w:pPr></w:lvl>'
                )
            return "".join(out)

        nums = [f'<w:num w:numId="{BULLET_NUM_ID}"><w:abstractNumId w:val="0"/></w:num>']
        for offset in range(self.ordered_lists):
            nums.append(
                f'<w:num w:numId="{FIRST_ORDERED_NUM_ID + offset}"><w:abstractNumId w:val="1"/>'
                '<w:lvlOverride w:ilvl="0"><w:startOverride w:val="1"/></w:lvlOverride></w:num>'
            )
        return (
            '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
            f'<w:numbering xmlns:w="{_W}">'
            f'<w:abstractNum w:abstractNumId="0"><w:multiLevelType w:val="hybridMultilevel"/>'
            f"{levels(False)}</w:abstractNum>"
            f'<w:abstractNum w:abstractNumId="1"><w:multiLevelType w:val="hybridMultilevel"/>'
            f"{levels(True)}</w:abstractNum>" + "".join(nums) + "</w:numbering>"
        )


def _style(style_id: str, name: str, ppr: str = "", rpr: str = "", based_on: str = "Normal") -> str:
    return (
        f'<w:style w:type="paragraph" w:styleId="{style_id}"><w:name w:val="{name}"/>'
        f'<w:basedOn w:val="{based_on}"/><w:next w:val="Normal"/><w:qFormat/>'
        f"<w:pPr>{ppr}</w:pPr><w:rPr>{rpr}</w:rPr></w:style>"
    )


STYLES_XML = (
    '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
    f'<w:styles xmlns:w="{_W}">'
    "<w:docDefaults><w:rPrDefault><w:rPr>"
    '<w:rFonts w:ascii="Calibri" w:hAnsi="Calibri" w:eastAsia="Calibri" w:cs="Calibri"/>'
    '<w:sz w:val="22"/><w:szCs w:val="22"/><w:lang w:val="en-US"/>'
    "</w:rPr></w:rPrDefault><w:pPrDefault><w:pPr>"
    '<w:spacing w:after="120" w:line="276" w:lineRule="auto"/>'
    "</w:pPr></w:pPrDefault></w:docDefaults>"
    '<w:style w:type="paragraph" w:default="1" w:styleId="Normal"><w:name w:val="Normal"/>'
    "<w:qFormat/></w:style>"
    + _style("Title", "Title", '<w:spacing w:after="240"/>', '<w:b/><w:sz w:val="40"/>')
    + _style(
        "Heading1",
        "heading 1",
        '<w:keepNext/><w:spacing w:before="360" w:after="120"/><w:outlineLvl w:val="0"/>',
        '<w:b/><w:sz w:val="32"/>',
    )
    + _style(
        "Heading2",
        "heading 2",
        '<w:keepNext/><w:spacing w:before="300" w:after="100"/><w:outlineLvl w:val="1"/>',
        '<w:b/><w:sz w:val="28"/>',
    )
    + _style(
        "Heading3",
        "heading 3",
        '<w:keepNext/><w:spacing w:before="240" w:after="80"/><w:outlineLvl w:val="2"/>',
        '<w:b/><w:sz w:val="24"/>',
    )
    + "".join(
        _style(
            f"Heading{level}",
            f"heading {level}",
            f'<w:keepNext/><w:spacing w:before="200" w:after="60"/>'
            f'<w:outlineLvl w:val="{level - 1}"/>',
            "<w:b/><w:i/>",
        )
        for level in (4, 5, 6)
    )
    + _style("ListBullet", "List Bullet", '<w:spacing w:after="60"/>')
    + _style("ListNumber", "List Number", '<w:spacing w:after="60"/>')
    + _style(
        "Quote",
        "Quote",
        '<w:ind w:left="567" w:right="567"/>'
        '<w:pBdr><w:left w:val="single" w:sz="12" w:space="8" w:color="BBBBBB"/></w:pBdr>',
        '<w:i/><w:color w:val="444444"/>',
    )
    + _style(
        "CodeBlock",
        "Code Block",
        '<w:spacing w:after="0" w:line="240" w:lineRule="auto"/>'
        '<w:shd w:val="clear" w:color="auto" w:fill="F4F4F4"/>',
        '<w:rFonts w:ascii="Consolas" w:hAnsi="Consolas" w:cs="Consolas"/><w:sz w:val="19"/>',
    )
    + '<w:style w:type="character" w:styleId="Hyperlink"><w:name w:val="Hyperlink"/>'
    '<w:rPr><w:color w:val="0563C1"/><w:u w:val="single"/></w:rPr></w:style>'
    "</w:styles>"
)

_OOXML = "application/vnd.openxmlformats-officedocument.wordprocessingml"
_PACKAGE = "application/vnd.openxmlformats-package"
CONTENT_TYPES_XML = (
    '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
    '<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">'
    f'<Default Extension="rels" ContentType="{_PACKAGE}.relationships+xml"/>'
    '<Default Extension="xml" ContentType="application/xml"/>'
    f'<Override PartName="/word/document.xml" ContentType="{_OOXML}.document.main+xml"/>'
    f'<Override PartName="/word/styles.xml" ContentType="{_OOXML}.styles+xml"/>'
    f'<Override PartName="/word/numbering.xml" ContentType="{_OOXML}.numbering+xml"/>'
    f'<Override PartName="/docProps/core.xml" ContentType="{_PACKAGE}.core-properties+xml"/>'
    "</Types>"
)

ROOT_RELS_XML = (
    '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
    '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
    f'<Relationship Id="rId1" Type="{_R}/officeDocument" Target="word/document.xml"/>'
    '<Relationship Id="rId2" Type="http://schemas.openxmlformats.org/package/2006/relationships/'
    'metadata/core-properties" Target="docProps/core.xml"/>'
    "</Relationships>"
)


def _core_xml(title: str, created: datetime) -> str:
    stamp = created.astimezone(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")
    return (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<cp:coreProperties xmlns:cp="http://schemas.openxmlformats.org/package/2006/'
        'metadata/core-properties" xmlns:dc="http://purl.org/dc/elements/1.1/" '
        'xmlns:dcterms="http://purl.org/dc/terms/" '
        'xmlns:xsi="http://www.w3.org/2001/XMLSchema-instance">'
        f"<dc:title>{_text(title)}</dc:title><dc:creator>Anvesha</dc:creator>"
        f'<dcterms:created xsi:type="dcterms:W3CDTF">{stamp}</dcterms:created>'
        f'<dcterms:modified xsi:type="dcterms:W3CDTF">{stamp}</dcterms:modified>'
        "</cp:coreProperties>"
    )


def markdown_to_docx(markdown: str, *, title: str, created: datetime | None = None) -> bytes:
    writer = _Writer()
    first_heading = True
    for block in parse(markdown):
        writer.block(block, first_heading=first_heading)
        if isinstance(block, Heading):
            first_heading = False
    if not writer.body:
        writer._paragraph("")

    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w", zipfile.ZIP_DEFLATED) as archive:
        archive.writestr("[Content_Types].xml", CONTENT_TYPES_XML)
        archive.writestr("_rels/.rels", ROOT_RELS_XML)
        archive.writestr("docProps/core.xml", _core_xml(title, created or datetime.now(UTC)))
        archive.writestr("word/document.xml", writer.document_xml())
        archive.writestr("word/styles.xml", STYLES_XML)
        archive.writestr("word/numbering.xml", writer.numbering_xml())
        archive.writestr("word/_rels/document.xml.rels", writer.relationships_xml())
    return buffer.getvalue()
