"""Low-level OOXML helpers: namespace handling, body iteration, numbering resolution, textbox/WordArt scraping."""
from __future__ import annotations
import logging
from lxml import etree
from docx.document import Document as _Doc
from docx.oxml.text.paragraph import CT_P
from docx.oxml.table import CT_Tbl
from docx.table import Table as _Table
from docx.text.paragraph import Paragraph as _Para

from ..config import NSMAP

log = logging.getLogger(__name__)


def qn(prefix: str, local: str) -> str:
    return f"{{{NSMAP[prefix]}}}{local}"


# Commonly needed qualified names
W_P    = qn("w", "p")
W_TBL  = qn("w", "tbl")
W_R    = qn("w", "r")
W_T    = qn("w", "t")
W_BR   = qn("w", "br")
W_TAB  = qn("w", "tab")
W_B    = qn("w", "b")
W_I    = qn("w", "i")
W_U    = qn("w", "u")
W_STRIKE = qn("w", "strike")
W_RPR  = qn("w", "rPr")
W_PPR  = qn("w", "pPr")
W_NUMPR = qn("w", "numPr")
W_ILVL = qn("w", "ilvl")
W_NUMID = qn("w", "numId")
W_VAL  = qn("w", "val")
W_DRAWING = qn("w", "drawing")
W_PICT = qn("w", "pict")
W_TXBX_CONTENT = qn("w", "txbxContent")
MC_ALTERNATE = qn("mc", "AlternateContent")
MC_CHOICE    = qn("mc", "Choice")
MC_FALLBACK  = qn("mc", "Fallback")
WPS_WSP  = qn("wps", "wsp")
WPS_TXBX = qn("wps", "txbx")
V_SHAPE  = qn("v", "shape")
V_TEXTPATH = qn("v", "textpath")
V_TEXTBOX  = qn("v", "textbox")

# Footnote/endnote reference qualified names
W_FN_REF    = qn("w", "footnoteReference")
W_EN_REF    = qn("w", "endnoteReference")
W_INSTRTEXT  = qn("w", "instrText")
W_VERT_ALIGN = qn("w", "vertAlign")

# Image extraction qualified names
A_BLIP       = qn("a", "blip")
R_EMBED      = qn("r", "embed")
R_LINK       = qn("r", "link")
WP_DOC_PR    = qn("wp", "docPr")
V_IMAGEDATA  = qn("v", "imagedata")
R_ID_V       = qn("r", "id")
R_HREF       = qn("r", "href")


def iter_block_items(parent):
    """Yield Paragraph and Table objects in true document order."""
    parent_elm = parent.element.body if isinstance(parent, _Doc) else parent._tc
    for child in parent_elm.iterchildren():
        if isinstance(child, CT_P):
            yield _Para(child, parent)
        elif isinstance(child, CT_Tbl):
            yield _Table(child, parent)


# ---------------------------------------------------------------------------
# Numbering resolution
# ---------------------------------------------------------------------------

class NumberingMap:
    """Parses word/numbering.xml once per document and answers: (numId, ilvl) → (ordered, fmt)."""

    ORDERED_FMTS = {
        "decimal", "lowerLetter", "upperLetter", "lowerRoman", "upperRoman",
        "decimalZero", "ordinal", "cardinalText", "ordinalText",
        "hex", "chicago", "ideographDigital", "japaneseCounting",
        "aiueo", "iroha", "decimalFullWidth", "decimalHalfWidth",
        "japaneseLegal", "japaneseDigitalTenThousand", "decimalEnclosedCircle",
        "decimalFullWidth2", "aiueoFullWidth", "irohaFullWidth",
        "decimalEnclosedFullstop", "decimalEnclosedParen",
        "decimalEnclosedCircleChinese", "ideographEnclosedCircle",
        "ideographTraditional", "ideographZodiac", "ideographZodiacTraditional",
        "taiwaneseCounting", "ideographLegalTraditional", "taiwaneseCountingThousand",
        "taiwaneseDigital", "chineseCounting", "chineseLegalSimplified",
        "chineseCountingThousand", "koreanDigital", "koreanCounting",
        "koreanLegal", "koreanDigital2", "vietnameseCounting", "russianLower",
        "russianUpper", "none", "numberInDash", "hebrew1", "hebrew2",
        "arabicAlpha", "arabicAbjad", "hindiVowels", "hindiConsonants",
        "hindiNumbers", "hindiCounting", "thaiLetters", "thaiNumbers",
        "thaiCounting",
    }

    def __init__(self, numbering_part):
        self._map: dict[tuple[str, str], tuple[bool, str]] = {}
        if numbering_part is None:
            return
        try:
            self._parse(numbering_part._element)
        except Exception as exc:
            log.debug("Numbering parse error: %s", exc)

    def _parse(self, root: etree._Element) -> None:
        abstract: dict[str, dict[str, tuple[bool, str]]] = {}
        for aNum in root.iter(qn("w", "abstractNum")):
            aid = aNum.get(qn("w", "abstractNumId"))
            levels: dict[str, tuple[bool, str]] = {}
            for lvl in aNum.iter(qn("w", "lvl")):
                ilvl = lvl.get(qn("w", "ilvl"), "0")
                fmt_el = lvl.find(qn("w", "numFmt"))
                fmt = fmt_el.get(qn("w", "val"), "bullet") if fmt_el is not None else "bullet"
                ordered = fmt != "bullet" and fmt in self.ORDERED_FMTS
                levels[ilvl] = (ordered, fmt)
            abstract[aid] = levels

        for num in root.iter(qn("w", "num")):
            nid = num.get(qn("w", "numId"))
            ref = num.find(qn("w", "abstractNumId"))
            if ref is None:
                continue
            aid = ref.get(qn("w", "val"))
            lvls = abstract.get(aid, {})
            for ilvl, info in lvls.items():
                self._map[(nid, ilvl)] = info

    def lookup(self, num_id: str, ilvl: str) -> tuple[bool, str]:
        return self._map.get((num_id, ilvl), (False, "bullet"))


# ---------------------------------------------------------------------------
# Run / inline helpers
# ---------------------------------------------------------------------------

def get_run_text(r_el: etree._Element) -> str:
    parts = []
    for child in r_el:
        if child.tag == W_T:
            parts.append(child.text or "")
        elif child.tag == W_BR:
            parts.append("\n")
        elif child.tag == W_TAB:
            parts.append("\t")
        elif child.tag == W_INSTRTEXT:
            instr = (child.text or "").strip()
            if "NUMPAGES" in instr:
                parts.append("{NUMPAGES}")
            elif "PAGE" in instr:
                parts.append("{PAGE}")
    return "".join(parts)


def _bool_prop(rpr: etree._Element | None, tag: str) -> bool:
    if rpr is None:
        return False
    el = rpr.find(tag)
    if el is None:
        return False
    val = el.get(W_VAL)
    return val not in ("0", "false", "off")


def parse_rpr(rpr: etree._Element | None) -> dict:
    vert = rpr.find(W_VERT_ALIGN) if rpr is not None else None
    vert_val = vert.get(W_VAL, "") if vert is not None else ""
    return {
        "bold":        _bool_prop(rpr, W_B),
        "italic":      _bool_prop(rpr, W_I),
        "underline":   rpr is not None and rpr.find(W_U) is not None
                       and rpr.find(W_U).get(W_VAL, "single") not in ("none", "0"),
        "strike":      _bool_prop(rpr, W_STRIKE),
        "superscript": vert_val == "superscript",
        "subscript":   vert_val == "subscript",
    }


# ---------------------------------------------------------------------------
# TextBox / WordArt scraping
# ---------------------------------------------------------------------------

def scrape_textboxes(para_el: etree._Element) -> list[tuple[str, list[etree._Element]]]:
    """
    Return a list of (source_label, [CT_P elements]) found in drawing/pict children
    of this paragraph element.  Caller converts CT_P elements into IDM blocks.
    """
    results: list[tuple[str, list[etree._Element]]] = []

    for drawing in para_el.iter(W_DRAWING):
        # DrawingML text boxes (modern)
        for txbx in drawing.iter(WPS_TXBX):
            content = txbx.find(W_TXBX_CONTENT)
            if content is not None:
                paras = [c for c in content if c.tag == W_P]
                if paras:
                    results.append(("drawingml", paras))

    for pict in para_el.iter(W_PICT):
        for shape in pict.iter(V_SHAPE):
            # VML WordArt via <v:textpath>
            tp = shape.find(V_TEXTPATH)
            if tp is not None:
                text = tp.get("string", "").strip()
                if text:
                    results.append(("vml_wordart", [text]))
            # VML text box via <v:textbox>/<w:txbxContent>
            for tb in shape.iter(V_TEXTBOX):
                content = tb.find(W_TXBX_CONTENT)
                if content is not None:
                    paras = [c for c in content if c.tag == W_P]
                    if paras:
                        results.append(("textbox", paras))

    # AlternateContent: prefer Choice (DrawingML), skip Fallback
    for ac in para_el.iter(MC_ALTERNATE):
        choice = ac.find(MC_CHOICE)
        if choice is not None:
            for txbx in choice.iter(WPS_TXBX):
                content = txbx.find(W_TXBX_CONTENT)
                if content is not None:
                    paras = [c for c in content if c.tag == W_P]
                    if paras:
                        results.append(("drawingml", paras))

    return results


# ---------------------------------------------------------------------------
# Image reference extraction
# ---------------------------------------------------------------------------

def extract_image_refs_from_para(para_el: etree._Element) -> list:
    """
    Scrape all image references anchored in this paragraph element.
    Returns a list of ImageRef objects (imported lazily to avoid circular imports).
    Handles DrawingML (<a:blip>) and VML (<v:imagedata>) formats.
    Skips text boxes and WordArt — those are handled by scrape_textboxes.
    """
    from ..model.elements import ImageRef
    refs: list[ImageRef] = []
    seen_rids: set[str] = set()

    # DrawingML path — covers inline and anchored images
    for drawing in para_el.iter(W_DRAWING):
        # Skip drawings that are actually text boxes (handled separately)
        if drawing.find(".//" + WPS_TXBX) is not None:
            continue

        for blip in drawing.iter(A_BLIP):
            r_id = blip.get(R_EMBED) or blip.get(R_LINK)
            if not r_id or r_id in seen_rids:
                continue
            seen_rids.add(r_id)

            alt, title = "", ""
            doc_pr = drawing.find(".//" + WP_DOC_PR)
            if doc_pr is not None:
                alt   = doc_pr.get("descr", "") or ""
                title = doc_pr.get("title",  "") or ""

            refs.append(ImageRef(r_id=r_id, alt_text=alt, title=title, kind="drawing"))

    # VML path — legacy images
    for pict in para_el.iter(W_PICT):
        for shape in pict.iter(V_SHAPE):
            # Skip VML shapes that are text paths (WordArt) — handled by scrape_textboxes
            if shape.find(V_TEXTPATH) is not None:
                continue
            # Skip VML text boxes
            if shape.find(V_TEXTBOX) is not None:
                continue

            imgdata = shape.find(".//" + V_IMAGEDATA)
            if imgdata is None:
                continue
            r_id = imgdata.get(R_ID_V) or imgdata.get(R_HREF)
            if not r_id or r_id in seen_rids:
                continue
            seen_rids.add(r_id)
            refs.append(ImageRef(r_id=r_id, alt_text="", title="", kind="vml"))

    return refs
