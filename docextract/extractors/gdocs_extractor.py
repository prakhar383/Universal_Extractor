"""Extract Google Docs via the Docs API into the IDM."""
from __future__ import annotations
import logging
from ..model.elements import (
    Run, InlineText, Heading, Paragraph, ListItem,
    Cell, Table, Document, Block,
)
from .base import Extractor

log = logging.getLogger(__name__)

HEADING_MAP = {
    "HEADING_1": 1, "HEADING_2": 2, "HEADING_3": 3,
    "HEADING_4": 4, "HEADING_5": 5, "HEADING_6": 6,
    "TITLE": 1, "SUBTITLE": 2,
}


class GDocsExtractor(Extractor):
    def __init__(self, credentials_path: str):
        self._creds_path = credentials_path
        self._service = None

    def _get_service(self):
        if self._service is not None:
            return self._service
        try:
            from google.oauth2 import service_account
            from googleapiclient.discovery import build
            import json, os

            with open(self._creds_path) as f:
                info = json.load(f)

            if info.get("type") == "service_account":
                creds = service_account.Credentials.from_service_account_info(
                    info, scopes=["https://www.googleapis.com/auth/documents.readonly"]
                )
            else:
                from google_auth_oauthlib.flow import InstalledAppFlow
                from google.auth.transport.requests import Request
                import pickle
                token_path = self._creds_path + ".token.pkl"
                creds = None
                if os.path.exists(token_path):
                    with open(token_path, "rb") as f:
                        creds = pickle.load(f)
                if not creds or not creds.valid:
                    if creds and creds.expired and creds.refresh_token:
                        creds.refresh(Request())
                    else:
                        flow = InstalledAppFlow.from_client_secrets_file(
                            self._creds_path,
                            scopes=["https://www.googleapis.com/auth/documents.readonly"],
                        )
                        creds = flow.run_local_server(port=0)
                    with open(token_path, "wb") as f:
                        pickle.dump(creds, f)

            self._service = build("docs", "v1", credentials=creds)
        except ImportError:
            raise RuntimeError(
                "Google API libraries not installed. Run: "
                "pip install google-api-python-client google-auth-oauthlib"
            )
        return self._service

    def extract(self, source: str) -> Document:
        doc_id = self._parse_id(source)
        svc = self._get_service()
        raw = svc.documents().get(documentId=doc_id).execute()

        blocks: list[Block] = []
        content = raw.get("body", {}).get("content", [])
        lists_info = raw.get("lists", {})
        blocks = self._parse_content(content, lists_info)

        meta = {"title": raw.get("title", "")}
        return Document(blocks=blocks, source_path=source, metadata=meta)

    @staticmethod
    def _parse_id(source: str) -> str:
        if "docs.google.com" in source:
            import re
            m = re.search(r"/d/([a-zA-Z0-9_-]+)", source)
            if m:
                return m.group(1)
        return source

    def _parse_content(self, content: list, lists_info: dict) -> list[Block]:
        blocks: list[Block] = []
        for elem in content:
            if "paragraph" in elem:
                b = self._parse_paragraph(elem["paragraph"], lists_info)
                if b is not None:
                    blocks.append(b)
            elif "table" in elem:
                blocks.append(self._parse_table(elem["table"], lists_info))
        return blocks

    def _parse_paragraph(self, para: dict, lists_info: dict) -> Block | None:
        style = para.get("paragraphStyle", {}).get("namedStyleType", "NORMAL_TEXT")
        inline = self._parse_elements(para.get("elements", []))
        if not any(r.text.strip() for r in inline):
            return None

        if style in HEADING_MAP:
            return Heading(level=HEADING_MAP[style], content=inline)

        bullet = para.get("bullet")
        if bullet:
            list_id = bullet.get("listId", "")
            nesting = bullet.get("nestingLevel", 0)
            ordered = False
            if list_id in lists_info:
                lvl_info = lists_info[list_id].get("listProperties", {}) \
                    .get("nestingLevels", [{}])
                if nesting < len(lvl_info):
                    glyph = lvl_info[nesting].get("glyphType", "BULLET")
                    ordered = glyph not in ("BULLET", "")
            return ListItem(content=inline, ordered=ordered, level=nesting)

        return Paragraph(content=inline)

    def _parse_elements(self, elements: list) -> InlineText:
        runs: InlineText = []
        for el in elements:
            tr = el.get("textRun")
            if not tr:
                continue
            text = tr.get("content", "")
            if not text:
                continue
            ts = tr.get("textStyle", {})
            url = ts.get("link", {}).get("url")
            runs.append(Run(
                text=text,
                bold=ts.get("bold", False),
                italic=ts.get("italic", False),
                underline=ts.get("underline", False),
                strike=ts.get("strikethrough", False),
                hyperlink=url,
            ))
        return runs

    def _parse_table(self, table: dict, lists_info: dict) -> Table:
        from ..model.elements import Table as TblModel
        rows = []
        for row in table.get("tableRows", []):
            cells = []
            for tc in row.get("tableCells", []):
                sub = self._parse_content(tc.get("content", []), lists_info)
                cells.append(Cell(blocks=sub))
            rows.append(cells)
        return TblModel(rows=rows)
