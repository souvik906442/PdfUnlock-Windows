"""Reads the text of PDF pages for searching (PyMuPDF side of searchcore)."""
import os
import sys

import pymupdf as fitz

import searchcore
from bangla import glyph_letters, has_bengali

OCR_LANG = "ben+eng"
OCR_DPI = 250


def _font_key(name):
    """Font names from two places: without the subset prefix, and cut as MuPDF cuts long ones."""
    return name.split("+", 1)[-1][:24]


class PdfText:
    """Page text of one open document, read once and kept."""

    def __init__(self, doc):
        self.doc = doc
        self.pages = {}        # (page, ocr) -> (text, boxes)
        self.fonts = {}        # font xref -> glyph map or None

    def page(self, i, ocr=False):
        key = (i, ocr)
        if key not in self.pages:
            page = self.doc[i]
            if ocr:
                self.pages[key] = self._ocr(page)
            else:
                result = None
                try:
                    result = self._by_glyphs(page)
                except Exception:
                    pass
                self.pages[key] = result or self._plain(page)
        return self.pages[key]

    # MuPDF's own text (it already uses the "ActualText" that Chrome PDFs carry)
    @staticmethod
    def _from_dict(data):
        text, boxes = [], []
        for block in data.get("blocks", []):
            for line in block.get("lines", []):
                for span in line.get("spans", []):
                    for ch in span.get("chars", []):
                        text.append(ch["c"])
                        boxes.append(tuple(ch["bbox"]))
                text.append(" ")
                boxes.append(None)
        return "".join(text), boxes

    def _plain(self, page):
        return self._from_dict(page.get_text("rawdict"))

    def _ocr(self, page):
        base = getattr(sys, "_MEIPASS", os.path.dirname(os.path.abspath(__file__)))
        data = os.path.join(base, "tessdata")
        tp = page.get_textpage_ocr(language=OCR_LANG, dpi=OCR_DPI, full=True, tessdata=data)
        return self._from_dict(page.get_text("rawdict", textpage=tp))

    def _glyph_map(self, xref):
        if xref not in self.fonts:
            found = None
            try:
                _name, ext, _type, buf = self.doc.extract_font(xref)
                if buf and ext in ("ttf", "otf"):
                    m = glyph_letters(buf)
                    if any(has_bengali(s) for s in m.values()):
                        found = m
            except Exception:
                pass
            self.fonts[xref] = found
        return self.fonts[xref]

    def _by_glyphs(self, page):
        """For Word PDFs, whose Bengali character table is wrong: read the letters from the
        embedded font. None when the page has no such font."""
        maps = {}
        for f in page.get_fonts(full=True):
            xref, name = f[0], f[3]
            m = self._glyph_map(xref)
            if m:
                maps[name] = m
        if not maps:
            return None

        old = fitz.TOOLS.set_subset_fontnames()
        fitz.TOOLS.set_subset_fontnames(True)     # two subsets of one font have different glyphs
        try:
            spans = page.get_texttrace()
        finally:
            fitz.TOOLS.set_subset_fontnames(old)

        glyphs = []
        for span in spans:
            m = maps.get(span["font"])
            if m is None:      # the trace may name the font without its subset prefix
                same = [v for k, v in maps.items() if _font_key(k) == _font_key(span["font"])]
                m = same[0] if len(same) == 1 else None
            size = span["size"]
            group = None       # [glyph id, the PDF's own letters, box, baseline]
            chars = list(span["chars"]) + [(0, 0, (0, 0), (0, 0, 0, 0))]
            for n, (code, gid, origin, box) in enumerate(chars):
                last = n == len(chars) - 1
                if not last and gid < 0 and group:     # one glyph, several letters
                    group[1] += chr(code)
                    continue
                if group:
                    letters = m.get(group[0]) if m else None
                    if letters is None or not has_bengali(letters):
                        letters = group[1]             # spaces, digits, English
                    b = group[2]
                    glyphs.append((letters, b[0], b[1], b[2], b[3], group[3], size))
                group = [gid, chr(code) if code >= 0 else "", box, origin[1]]
        return searchcore.glyph_page(glyphs)

    def find(self, i, query, ocr=False):
        """Matches on page i as lists of boxes in the page's own (unrotated) coordinates."""
        text, boxes = self.page(i, ocr)
        return searchcore.find_in_page(text, boxes, query)
