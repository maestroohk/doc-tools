"""A small hand-written WordprocessingML (.docx) writer shared by ocr-export and to-word.

No python-docx: the package is a zip of a few XML parts. `Package` collects the body XML, pictures,
hyperlinks and list numbering, then `Package.save` writes every part with matching content types and
relationships.
"""

import io
import re
import zipfile
from datetime import datetime, timezone
from xml.sax.saxutils import escape as _xml_escape

_INVALID_XML = re.compile("[^\x09\x0a\x0d\x20-퟿-�\U00010000-\U0010ffff]")


def xml_text(text: str) -> str:
    return _xml_escape(_INVALID_XML.sub("", text), {'"': "&quot;"})


NS = {
    "w": "http://schemas.openxmlformats.org/wordprocessingml/2006/main",
    "r": "http://schemas.openxmlformats.org/officeDocument/2006/relationships",
    "wp": "http://schemas.openxmlformats.org/drawingml/2006/wordprocessingDrawing",
    "a": "http://schemas.openxmlformats.org/drawingml/2006/main",
    "pic": "http://schemas.openxmlformats.org/drawingml/2006/picture",
}
REL = "http://schemas.openxmlformats.org/officeDocument/2006/relationships"
XML_HEAD = '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>\n'
EMU_PER_INCH = 914400
EMU_PER_POINT = 12700

CONTENT_TYPES = XML_HEAD + (
    '<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">'
    '<Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>'
    '<Default Extension="xml" ContentType="application/xml"/>'
    '<Default Extension="png" ContentType="image/png"/>'
    '<Default Extension="jpeg" ContentType="image/jpeg"/>'
    '<Override PartName="/word/document.xml" '
    'ContentType="application/vnd.openxmlformats-officedocument.wordprocessingml.document.main+xml"/>'
    '<Override PartName="/word/styles.xml" '
    'ContentType="application/vnd.openxmlformats-officedocument.wordprocessingml.styles+xml"/>'
    '<Override PartName="/word/numbering.xml" '
    'ContentType="application/vnd.openxmlformats-officedocument.wordprocessingml.numbering+xml"/>'
    '<Override PartName="/docProps/core.xml" ContentType="application/vnd.openxmlformats-package.core-properties+xml"/>'
    '<Override PartName="/docProps/app.xml" '
    'ContentType="application/vnd.openxmlformats-officedocument.extended-properties+xml"/>'
    "</Types>"
)

ROOT_RELS = XML_HEAD + (
    '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
    f'<Relationship Id="rId1" Type="{REL}/officeDocument" Target="word/document.xml"/>'
    '<Relationship Id="rId2" Type="http://schemas.openxmlformats.org/package/2006/relationships/metadata/core-properties" '
    'Target="docProps/core.xml"/>'
    f'<Relationship Id="rId3" Type="{REL}/extended-properties" Target="docProps/app.xml"/>'
    "</Relationships>"
)


def _style(style_id: str, name: str, ppr: str = "", rpr: str = "", based: str | None = "Normal",
           next_style: str | None = None, extra: str = "") -> str:
    parts = [f'<w:style w:type="paragraph" w:styleId="{style_id}"><w:name w:val="{name}"/>']
    if based:
        parts.append(f'<w:basedOn w:val="{based}"/>')
    if next_style:
        parts.append(f'<w:next w:val="{next_style}"/>')
    parts.append(extra)
    if ppr:
        parts.append(f"<w:pPr>{ppr}</w:pPr>")
    if rpr:
        parts.append(f"<w:rPr>{rpr}</w:rPr>")
    parts.append("</w:style>")
    return "".join(parts)


def styles(font: str = "Calibri", size_half_points: int = 22, heading_font: str = "Calibri Light") -> str:
    """styles.xml: Normal, Title, Heading 1-3, list, caption and table-cell paragraphs, Hyperlink."""
    font = xml_text(font)
    heading_font = xml_text(heading_font)
    return XML_HEAD + (
        f'<w:styles xmlns:w="{NS["w"]}">'
        "<w:docDefaults><w:rPrDefault><w:rPr>"
        f'<w:rFonts w:ascii="{font}" w:hAnsi="{font}" w:eastAsia="{font}" w:cs="{font}"/>'
        f'<w:sz w:val="{size_half_points}"/><w:szCs w:val="{size_half_points}"/><w:lang w:val="en-GB"/>'
        "</w:rPr></w:rPrDefault>"
        '<w:pPrDefault><w:pPr><w:spacing w:after="160" w:line="264" w:lineRule="auto"/></w:pPr></w:pPrDefault>'
        "</w:docDefaults>"
        + _style("Normal", "Normal", based=None, extra="<w:qFormat/>").replace(
            'w:styleId="Normal"', 'w:default="1" w:styleId="Normal"')
        + _style("Title", "Title", '<w:spacing w:after="240"/><w:contextualSpacing/>',
                 f'<w:rFonts w:ascii="{heading_font}" w:hAnsi="{heading_font}"/><w:kern w:val="28"/>'
                 '<w:sz w:val="52"/><w:szCs w:val="52"/>', next_style="Normal", extra="<w:qFormat/>")
        + _style("Heading1", "heading 1",
                 '<w:keepNext/><w:keepLines/><w:spacing w:before="360" w:after="120"/><w:outlineLvl w:val="0"/>',
                 '<w:b/><w:bCs/><w:sz w:val="32"/><w:szCs w:val="32"/>', next_style="Normal", extra="<w:qFormat/>")
        + _style("Heading2", "heading 2",
                 '<w:keepNext/><w:keepLines/><w:spacing w:before="240" w:after="80"/><w:outlineLvl w:val="1"/>',
                 '<w:b/><w:bCs/><w:sz w:val="26"/><w:szCs w:val="26"/>', next_style="Normal", extra="<w:qFormat/>")
        + _style("Heading3", "heading 3",
                 '<w:keepNext/><w:keepLines/><w:spacing w:before="200" w:after="60"/><w:outlineLvl w:val="2"/>',
                 '<w:b/><w:bCs/><w:sz w:val="24"/><w:szCs w:val="24"/>', next_style="Normal", extra="<w:qFormat/>")
        + _style("ListBullet", "List Bullet",
                 '<w:numPr><w:numId w:val="1"/></w:numPr><w:spacing w:after="60"/><w:ind w:left="720" w:hanging="360"/>')
        + _style("ListNumber", "List Number",
                 '<w:numPr><w:numId w:val="2"/></w:numPr><w:spacing w:after="60"/><w:ind w:left="720" w:hanging="360"/>')
        + _style("Caption", "caption", "", '<w:i/><w:iCs/><w:color w:val="595959"/><w:sz w:val="18"/><w:szCs w:val="18"/>')
        + _style("TableText", "Table Text", '<w:spacing w:before="20" w:after="20" w:line="240" w:lineRule="auto"/>')
        + '<w:style w:type="character" w:styleId="Hyperlink"><w:name w:val="Hyperlink"/><w:uiPriority w:val="99"/>'
        '<w:unhideWhenUsed/><w:rPr><w:color w:val="0563C1"/><w:u w:val="single"/></w:rPr></w:style>'
        "</w:styles>"
    )


_BULLETS = ["•", "◦", "▪"]


def numbering(starts: list) -> str:
    """numbering.xml: numId 1 = bullets, 2 = numbers (nine levels each); numId 3+ restart numbering.

    Each entry of `starts` is a start number (level 0) or an (ilvl, start) pair, and becomes numId 3, 4, ...
    """
    def abstract(abstract_id: int, bullet: bool) -> str:
        levels = []
        for level in range(9):
            fmt, text = ("bullet", _BULLETS[level % 3]) if bullet else ("decimal", f"%{level + 1}.")
            left = 720 * (level + 1)
            levels.append(
                f'<w:lvl w:ilvl="{level}"><w:start w:val="1"/><w:numFmt w:val="{fmt}"/><w:lvlText w:val="{text}"/>'
                f'<w:lvlJc w:val="left"/><w:pPr><w:ind w:left="{left}" w:hanging="360"/></w:pPr></w:lvl>'
            )
        return (f'<w:abstractNum w:abstractNumId="{abstract_id}"><w:multiLevelType w:val="hybridMultilevel"/>'
                + "".join(levels) + "</w:abstractNum>")

    nums = ['<w:num w:numId="1"><w:abstractNumId w:val="0"/></w:num>',
            '<w:num w:numId="2"><w:abstractNumId w:val="1"/></w:num>']
    for index, start in enumerate(starts):
        level, value = start if isinstance(start, tuple) else (0, start)
        nums.append(
            f'<w:num w:numId="{index + 3}"><w:abstractNumId w:val="1"/>'
            f'<w:lvlOverride w:ilvl="{level}"><w:startOverride w:val="{value}"/></w:lvlOverride></w:num>'
        )
    return XML_HEAD + (
        f'<w:numbering xmlns:w="{NS["w"]}">' + abstract(0, True) + abstract(1, False) + "".join(nums) + "</w:numbering>"
    )


def drawing(rel_id: str, number: int, name: str, cx: int, cy: int) -> str:
    """An inline picture run (`<w:r>`), `cx` x `cy` EMU."""
    return (
        '<w:r><w:drawing>'
        f'<wp:inline distT="0" distB="0" distL="0" distR="0"><wp:extent cx="{cx}" cy="{cy}"/>'
        '<wp:effectExtent l="0" t="0" r="0" b="0"/>'
        f'<wp:docPr id="{number}" name="{xml_text(name)}"/>'
        '<wp:cNvGraphicFramePr><a:graphicFrameLocks noChangeAspect="1"/></wp:cNvGraphicFramePr>'
        '<a:graphic><a:graphicData uri="http://schemas.openxmlformats.org/drawingml/2006/picture">'
        f'<pic:pic><pic:nvPicPr><pic:cNvPr id="{number}" name="{xml_text(name)}"/><pic:cNvPicPr/></pic:nvPicPr>'
        f'<pic:blipFill><a:blip r:embed="{rel_id}"/><a:stretch><a:fillRect/></a:stretch></pic:blipFill>'
        f'<pic:spPr><a:xfrm><a:off x="0" y="0"/><a:ext cx="{cx}" cy="{cy}"/></a:xfrm>'
        '<a:prstGeom prst="rect"><a:avLst/></a:prstGeom></pic:spPr></pic:pic>'
        "</a:graphicData></a:graphic></wp:inline></w:drawing></w:r>"
    )


def section(width_twips: int = 12240, height_twips: int = 15840, margins: tuple[int, int, int, int] | None = None) -> str:
    """sectPr: page size and margins (top, right, bottom, left) in twips."""
    top, right, bottom, left = margins or (1440, 1440, 1440, 1440)
    orient = ' w:orient="landscape"' if width_twips > height_twips else ""
    return (
        f'<w:sectPr><w:pgSz w:w="{width_twips}" w:h="{height_twips}"{orient}/>'
        f'<w:pgMar w:top="{top}" w:right="{right}" w:bottom="{bottom}" w:left="{left}" '
        'w:header="720" w:footer="720" w:gutter="0"/></w:sectPr>'
    )


PAGE_BREAK = '<w:p><w:r><w:br w:type="page"/></w:r></w:p>'


class Package:
    """Collects the body, pictures, hyperlinks and list restarts of one .docx."""

    def __init__(self):
        self.body: list[str] = []
        self.media: list[tuple[str, bytes]] = []  # (file name in word/media, bytes)
        self.rels: list[str] = [
            f'<Relationship Id="rId1" Type="{REL}/styles" Target="styles.xml"/>',
            f'<Relationship Id="rId2" Type="{REL}/numbering" Target="numbering.xml"/>',
        ]
        self.starts: list = []
        self._links: dict[str, str] = {}
        self.drawings = 0

    def _rel(self, kind: str, target: str, external: bool = False) -> str:
        rel_id = f"rId{len(self.rels) + 1}"
        mode = ' TargetMode="External"' if external else ""
        self.rels.append(f'<Relationship Id="{rel_id}" Type="{REL}/{kind}" Target="{xml_text(target)}"{mode}/>')
        return rel_id

    def add_image(self, data: bytes, extension: str) -> str:
        """Store a picture in word/media; returns its relationship id."""
        name = f"image{len(self.media) + 1}.{extension}"
        self.media.append((name, data))
        return self._rel("image", f"media/{name}")

    def picture(self, data: bytes, extension: str, label: str, cx: int, cy: int) -> str:
        """A picture run for `data` drawn at cx x cy EMU."""
        rel_id = self.add_image(data, extension)
        self.drawings += 1
        return drawing(rel_id, self.drawings, label, cx, cy)

    def hyperlink(self, url: str) -> str:
        if url not in self._links:
            self._links[url] = self._rel("hyperlink", url, external=True)
        return self._links[url]

    def restart_numbering(self, start: int = 1, level: int = 0) -> int:
        """A new numbered list (numId) that starts at `start` on `level`."""
        self.starts.append((level, start))
        return len(self.starts) + 2

    def save(self, output, title: str, styles_xml: str | None = None, section_xml: str | None = None) -> None:
        """Write the package; `output` is a path or a binary file."""
        body = "".join(self.body) or "<w:p/>"
        namespaces = " ".join(f'xmlns:{prefix}="{uri}"' for prefix, uri in NS.items())
        document_xml = XML_HEAD + (
            f"<w:document {namespaces}><w:body>{body}{section_xml or section()}</w:body></w:document>"
        )
        document_rels = XML_HEAD + (
            '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
            + "".join(self.rels) + "</Relationships>"
        )
        now = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
        core = XML_HEAD + (
            '<cp:coreProperties xmlns:cp="http://schemas.openxmlformats.org/package/2006/metadata/core-properties" '
            'xmlns:dc="http://purl.org/dc/elements/1.1/" xmlns:dcterms="http://purl.org/dc/terms/" '
            'xmlns:xsi="http://www.w3.org/2001/XMLSchema-instance">'
            f"<dc:title>{xml_text(title[:255])}</dc:title><dc:creator>doctools</dc:creator>"
            f'<dcterms:created xsi:type="dcterms:W3CDTF">{now}</dcterms:created>'
            f'<dcterms:modified xsi:type="dcterms:W3CDTF">{now}</dcterms:modified>'
            "</cp:coreProperties>"
        )
        app = XML_HEAD + (
            '<Properties xmlns="http://schemas.openxmlformats.org/officeDocument/2006/extended-properties">'
            "<Application>doctools</Application></Properties>"
        )
        with zipfile.ZipFile(output, "w", zipfile.ZIP_DEFLATED) as package:
            package.writestr("[Content_Types].xml", CONTENT_TYPES)
            package.writestr("_rels/.rels", ROOT_RELS)
            package.writestr("word/document.xml", document_xml)
            package.writestr("word/styles.xml", styles_xml or styles())
            package.writestr("word/numbering.xml", numbering(self.starts))
            package.writestr("word/_rels/document.xml.rels", document_rels)
            package.writestr("docProps/core.xml", core)
            package.writestr("docProps/app.xml", app)
            for name, data in self.media:
                package.writestr(f"word/media/{name}", data, compress_type=zipfile.ZIP_STORED)


def image_size(data: bytes) -> tuple[int, int]:
    from PIL import Image

    with Image.open(io.BytesIO(data)) as picture:
        return picture.size
