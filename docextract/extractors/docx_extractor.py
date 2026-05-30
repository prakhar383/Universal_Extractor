"""Extract .docx files into the IDM."""
from __future__ import annotations
import logging
from lxml import etree
import docx
from docx.table import Table as _Table, _Cell as _DocxCell
from docx.text.paragraph import Paragraph as _Para

from ..model.elements import (
    Run, InlineText, Heading, Paragraph, ListItem,
    Cell, Table, WordArt, ImageBlock, PageBreak, Document, Block,
)
from ..extractors.base import Extractor
from ..extractors.docx_xml import (
    NumberingMap, iter_block_items,
    get_run_text, parse_rpr,
    W_R, W_RPR, W_PPR, W_NUMPR, W_ILVL, W_NUMID, W_VAL,
    W_BR, W_FN_REF, W_EN_REF, qn, scrape_textboxes, extract_image_refs_from_para,
)

log = logging.getLogger(__name__)

HEADING_STYLE_PREFIXES = ("Heading ", "heading ")
TITLE_STYLES  = {"Title", "title"}
SUBTITLE_STYLES = {"Subtitle", "subtitle"}
LIST_BULLET_LEVEL = {
    "List Bullet": 0, "List Bullet 2": 1, "List Bullet 3": 2, "List Paragraph": 0,
}
LIST_NUMBER_LEVEL = {
    "List Number": 0, "List Number 2": 1, "List Number 3": 2,
}

W_HYPERLINK = qn("w", "hyperlink")
R_ID        = qn("r", "id")
W_BRKTYPE   = qn("w", "type")


class DocxExtractor(Extractor):
    def __init__(self, opts=None):
        self._opts = opts          # RunOptions or None
        self._doc_part = None      # set per-document
        self._seen_hashes: set[str] = {}   # image blob dedup per extract() call

    def extract(self, source: str) -> Document:
        from ..utils.ocr import ocr_available, ocr_image_bytes, image_hash

        doc = docx.Document(source)
        try:
            num_part = doc.part.numbering_part
        except Exception:
            num_part = None
        numbering = NumberingMap(num_part)
        rels = doc.part.rels
        self._doc_part = doc.part
        self._seen_hashes = set()

        ocr_on = (
            self._opts is not None
            and getattr(self._opts, "ocr_enabled", True)
            and ocr_available()
        )

        blocks: list[Block] = []
        for item in iter_block_items(doc):
            if isinstance(item, _Para):
                blocks.extend(self._process_para(item, numbering, rels, ocr_on))
            elif isinstance(item, _Table):
                blocks.append(self._process_table(item, numbering, rels, ocr_on))

        meta = {}
        try:
            cp = doc.core_properties
            if cp.title:
                meta["title"] = cp.title
            if cp.author:
                meta["author"] = cp.author
        except Exception:
            pass

        header_blocks: list[Block] = []
        footer_blocks: list[Block] = []
        if self._opts and getattr(self._opts, "include_headers_footers", False):
            header_blocks, footer_blocks = self._extract_headers_footers(doc, numbering)

        footnotes: dict = {}
        if self._opts and getattr(self._opts, "include_footnotes", False):
            footnotes = self._load_footnotes(doc)

        return Document(blocks=blocks, source_path=source, metadata=meta,
                        header_blocks=header_blocks, footer_blocks=footer_blocks,
                        footnotes=footnotes)

    # ------------------------------------------------------------------
    def _process_para(self, para: _Para, numbering: NumberingMap, rels: dict, ocr_on: bool = False) -> list[Block]:
        results: list[Block] = []

        # Images anchored to this paragraph
        if ocr_on or (self._opts is not None and getattr(self._opts, "ocr_enabled", True)):
            for img_block in self._extract_images_from_para(para._element, ocr_on):
                results.append(img_block)

        # Check for textboxes/WordArt anchored to this paragraph first
        for source_label, items in scrape_textboxes(para._element):
            if source_label == "vml_wordart":
                for raw_text in items:
                    if isinstance(raw_text, str):
                        results.append(WordArt(content=[Run(text=raw_text)], source="vml"))
            else:
                for p_el in items:
                    fake_para = _Para(p_el, para._parent)
                    results.extend(self._process_para(fake_para, numbering, rels, ocr_on))

        inline = self._parse_inline(para._element, rels)
        plain_text = "".join(r.text for r in inline).strip()

        # Page break detection
        for br in para._element.iter(W_BR):
            if br.get(W_BRKTYPE) == "page":
                results.append(PageBreak())
                if not plain_text:
                    return results

        if not plain_text and not inline:
            return results

        style_name = para.style.name if para.style else ""
        block = self._classify_para(style_name, para._element, inline, numbering)
        results.append(block)
        return results

    # ------------------------------------------------------------------
    def _extract_images_from_para(self, para_el, ocr_on: bool) -> list[ImageBlock]:
        from ..utils.ocr import ocr_image_bytes, image_hash

        refs = extract_image_refs_from_para(para_el)
        blocks: list[ImageBlock] = []

        for ref in refs:
            blob = self._get_image_blob(ref.r_id)

            # Build descriptive label from whatever metadata is available
            label_parts = [p for p in (ref.title, ref.alt_text) if p and p != ref.title or (p == ref.title)]
            # Deduplicate label parts
            seen = set()
            label_parts = []
            for part in (ref.title, ref.alt_text):
                if part and part not in seen:
                    seen.add(part)
                    label_parts.append(part)
            desc = " — ".join(label_parts) if label_parts else ""

            # Skip purely decorative images (no blob, no alt text, OCR skip flag)
            skip_decorative = self._opts is not None and getattr(self._opts, "ocr_skip_decorative", True)
            if blob is None and not desc and skip_decorative:
                continue

            ocr_text = ""
            if blob is not None:
                h = image_hash(blob)
                if h in self._seen_hashes:
                    # Already OCR'd this exact image — emit a back-reference stub
                    blocks.append(ImageBlock(
                        ocr_text="",
                        alt_text=desc or "repeated image",
                        title=ref.title,
                        source=ref.kind,
                    ))
                    continue
                self._seen_hashes.add(h)

                if ocr_on:
                    lang = getattr(self._opts, "ocr_lang", "eng") if self._opts else "eng"
                    conf = getattr(self._opts, "ocr_min_confidence", 30) if self._opts else 30
                    ocr_text = ocr_image_bytes(blob, lang=lang, min_confidence=conf)

            if not ocr_text and not desc and skip_decorative:
                continue

            blocks.append(ImageBlock(
                ocr_text=ocr_text,
                alt_text=desc,
                title=ref.title,
                source=ref.kind,
            ))

        return blocks

    def _get_image_blob(self, r_id: str) -> bytes | None:
        if self._doc_part is None:
            return None
        try:
            rel = self._doc_part.rels.get(r_id)
            if rel is None:
                log.debug("Image relationship %s not found", r_id)
                return None
            if rel.is_external:
                log.debug("Image %s is an external link — skipping", r_id)
                return None
            blob = rel.target_part.blob
            return blob if blob else None
        except Exception as exc:
            log.debug("Cannot fetch blob for %s: %s", r_id, exc)
            return None

    def _classify_para(
        self,
        style_name: str,
        p_el: etree._Element,
        inline: InlineText,
        numbering: NumberingMap,
    ) -> Block:
        # Heading via style
        for prefix in HEADING_STYLE_PREFIXES:
            if style_name.startswith(prefix):
                try:
                    level = int(style_name[len(prefix):].split()[0])
                except (ValueError, IndexError):
                    level = 1
                return Heading(level=min(max(level, 1), 9), content=inline)

        if style_name in TITLE_STYLES:
            return Heading(level=1, content=inline)
        if style_name in SUBTITLE_STYLES:
            return Heading(level=2, content=inline)

        # List via numPr
        ppr = p_el.find(W_PPR)
        numpr = ppr.find(W_NUMPR) if ppr is not None else None
        if numpr is not None:
            ilvl_el = numpr.find(W_ILVL)
            numid_el = numpr.find(W_NUMID)
            ilvl = ilvl_el.get(W_VAL, "0") if ilvl_el is not None else "0"
            numid = numid_el.get(W_VAL, "0") if numid_el is not None else "0"
            if numid != "0":
                ordered, _ = numbering.lookup(numid, ilvl)
                return ListItem(content=inline, ordered=ordered, level=int(ilvl))

        # List via style name fallback
        if style_name in LIST_BULLET_LEVEL:
            return ListItem(content=inline, ordered=False, level=LIST_BULLET_LEVEL[style_name])
        if style_name in LIST_NUMBER_LEVEL:
            return ListItem(content=inline, ordered=True, level=LIST_NUMBER_LEVEL[style_name])

        return Paragraph(content=inline)

    def _parse_inline(self, p_el: etree._Element, rels: dict) -> InlineText:
        runs: InlineText = []
        for child in p_el:
            if child.tag == W_R:
                runs.extend(self._parse_run(child))
            elif child.tag == W_HYPERLINK:
                url = None
                rid = child.get(R_ID)
                if rid and rid in rels:
                    url = rels[rid].target_ref
                for r_el in child.iter(W_R):
                    for run in self._parse_run(r_el):
                        run.hyperlink = url
                        runs.append(run)
        return runs

    def _parse_run(self, r_el: etree._Element) -> list[Run]:
        runs: list[Run] = []

        # Inline footnote/endnote reference markers
        for ref_tag, prefix in ((W_FN_REF, "^"), (W_EN_REF, "^")):
            ref = r_el.find(ref_tag)
            if ref is not None:
                fn_id = ref.get(qn("w", "id"), "")
                if fn_id not in ("0", "-1"):
                    runs.append(Run(text=f"[{prefix}{fn_id}]"))

        rpr = r_el.find(W_RPR)
        props = parse_rpr(rpr)
        text = get_run_text(r_el)
        if text:
            runs.append(Run(
                text=text,
                bold=props["bold"],
                italic=props["italic"],
                underline=props["underline"],
                strike=props["strike"],
                superscript=props["superscript"],
                subscript=props["subscript"],
            ))
        return runs

    # ------------------------------------------------------------------
    def _load_footnotes(self, doc) -> dict:
        """Parse word/footnotes.xml and word/endnotes.xml into {id: InlineText}."""
        result: dict = {}
        for part_attr in ("footnotes_part", "endnotes_part"):
            try:
                part = getattr(doc.part, part_attr, None)
                if part is None:
                    continue
                root = part._element
                tag_local = "footnote" if "footnote" in part_attr else "endnote"
                for fn in root.iter(qn("w", tag_local)):
                    fn_id = fn.get(qn("w", "id"), "")
                    if fn_id in ("0", "-1"):  # separator footnotes
                        continue
                    inline: list[Run] = []
                    for r_el in fn.iter(W_R):
                        inline.extend(self._parse_run(r_el))
                    if inline:
                        result[fn_id] = inline
            except Exception as exc:
                log.debug("Footnote/endnote load error (%s): %s", part_attr, exc)
        return result

    # ------------------------------------------------------------------
    def _extract_hf_blocks(self, hf_obj, numbering: NumberingMap) -> list[Block]:
        """Extract IDM blocks from a header or footer object."""
        blocks: list[Block] = []
        try:
            rels = hf_obj.part.rels
        except Exception:
            rels = {}
        for para in hf_obj.paragraphs:
            blocks.extend(self._process_para(para, numbering, rels, ocr_on=False))
        return blocks

    def _extract_headers_footers(self, doc, numbering: NumberingMap) -> tuple[list[Block], list[Block]]:
        """Collect unique header and footer blocks across all sections."""
        header_blocks: list[Block] = []
        footer_blocks: list[Block] = []
        seen_headers: set[str] = set()
        seen_footers: set[str] = set()

        for section in doc.sections:
            try:
                if not section.header.is_linked_to_previous:
                    hblocks = self._extract_hf_blocks(section.header, numbering)
                    key = "".join(
                        r.text for b in hblocks
                        if hasattr(b, "content")
                        for r in b.content
                    ).strip()
                    if key and key not in seen_headers:
                        seen_headers.add(key)
                        header_blocks.extend(hblocks)
            except Exception as exc:
                log.debug("Header extraction error: %s", exc)

            try:
                if not section.footer.is_linked_to_previous:
                    fblocks = self._extract_hf_blocks(section.footer, numbering)
                    key = "".join(
                        r.text for b in fblocks
                        if hasattr(b, "content")
                        for r in b.content
                    ).strip()
                    if key and key not in seen_footers:
                        seen_footers.add(key)
                        footer_blocks.extend(fblocks)
            except Exception as exc:
                log.debug("Footer extraction error: %s", exc)

        return header_blocks, footer_blocks

    # ------------------------------------------------------------------
    def _process_table(self, table: _Table, numbering: NumberingMap, rels: dict, ocr_on: bool = False) -> Table:
        rows: list[list[Cell]] = []
        vmerge_tracker: dict[int, tuple[int, int]] = {}  # col → (orig_row, orig_col)

        for ri, row in enumerate(table.rows):
            cells: list[Cell] = []
            ci_logical = 0
            for tc_el in row._tr.findall(qn("w", "tc")):
                tc = _DocxCell(tc_el, row)
                tcpr = tc_el.find(qn("w", "tcPr"))
                col_span = 1
                row_span = 1
                is_continuation = False

                if tcpr is not None:
                    gs_el = tcpr.find(qn("w", "gridSpan"))
                    if gs_el is not None:
                        col_span = int(gs_el.get(qn("w", "val"), "1"))

                    vm_el = tcpr.find(qn("w", "vMerge"))
                    if vm_el is not None:
                        vm_val = vm_el.get(qn("w", "val"), "")
                        if vm_val == "restart":
                            vmerge_tracker[ci_logical] = (ri, len(cells))
                        else:
                            is_continuation = True
                            orig = vmerge_tracker.get(ci_logical)
                            if orig is not None:
                                orig_r, orig_c = orig
                                rows[orig_r][orig_c].row_span += 1

                sub_blocks: list[Block] = []
                if not is_continuation:
                    for item in iter_block_items(tc):
                        if isinstance(item, _Para):
                            sub_blocks.extend(self._process_para(item, numbering, rels, ocr_on))
                        elif isinstance(item, _Table):
                            sub_blocks.append(self._process_table(item, numbering, rels, ocr_on))

                cells.append(Cell(
                    blocks=sub_blocks,
                    col_span=col_span,
                    row_span=row_span,
                    is_merged_continuation=is_continuation,
                ))
                ci_logical += col_span
            rows.append(cells)

        return Table(rows=rows)
