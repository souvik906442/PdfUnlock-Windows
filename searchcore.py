"""Finding words in page text (no GUI).

A page is (text, boxes): one box (x0, y0, x1, y1) per character, None for added spaces."""
import re

from bangla import has_bengali, typing_order

_PARTS = {"\u09dc": "\u09a1\u09bc", "\u09dd": "\u09a2\u09bc", "\u09df": "\u09af\u09bc",
          "\u09cb": "\u09c7\u09be", "\u09cc": "\u09c7\u09d7", "\u200c": "", "\u200d": "", "\u00a0": " "}
# i, e, oi are drawn to the left of the whole consonant cluster they follow in typed text
_LEFT_VOWEL = re.compile("((?:[\u0995-\u09b9]\u09bc?\u09cd)*[\u0995-\u09b9]\u09bc?)([\u09bf\u09c7\u09c8])")


def _plain(s):
    """Writes each letter one way only. Also returns where every new character came from."""
    out, source = [], []
    for i, c in enumerate(s):
        for part in _PARTS.get(c, c):
            low = part.lower()
            out.append(low if len(low) == 1 else part)
            source.append(i)
    return "".join(out), source


def join_boxes(letters):
    """Joins the boxes of neighbouring letters into one box per line."""
    out = []
    for b in letters:
        if out:
            a = out[-1]
            middle = (b[1] + b[3]) / 2
            if a[1] < middle < a[3] and b[0] >= a[0]:
                out[-1] = (a[0], min(a[1], b[1]), max(a[2], b[2]), max(a[3], b[3]))
                continue
        out.append(tuple(b))
    return out


def find_in_page(text, boxes, query):
    """Every place `query` appears, ignoring case and extra spaces: a list of box lists."""
    wanted = _plain(" ".join(query.split()))[0]
    if not wanted:
        return []
    text, source = _plain(text)
    if has_bengali(wanted):
        # Bengali words often come out of a PDF broken apart, so spaces are ignored
        wanted = wanted.replace(" ", "")
        kept = [i for i, c in enumerate(text) if not c.isspace()]
        text = "".join(text[i] for i in kept)
        source = [source[i] for i in kept]
    else:
        text = "".join(" " if c.isspace() else c for c in text)

    starts = {}
    drawn = _LEFT_VOWEL.sub(lambda m: m.group(2) + m.group(1), wanted)
    for form in {wanted, drawn}:
        at = text.find(form)
        while at >= 0:
            starts[at] = len(form)
            at = text.find(form, at + len(form))

    found = []
    for start in sorted(starts):
        hit = [boxes[source[k]] for k in range(start, start + starts[start])]
        hit = join_boxes([b for b in hit if b is not None])
        if hit:
            found.append(hit)
    return found


def glyph_page(glyphs):
    """(text, boxes) from drawn glyphs [(letters, x0, y0, x1, y1, baseline, size)], in typing order."""
    line = []
    last = None
    for letters, x0, y0, x1, y1, base, size in glyphs:
        if last and (abs(base - last[1]) > size * 0.6 or x0 - last[2] > size * 0.25 or last[0] - x0 > size * 2):
            line.append((" ", None))
        line.append((letters, (x0, y0, x1, y1)))
        last = (x0, base, x1)
    text, boxes = [], []
    for letters, box in typing_order(line):
        for c in letters:
            text.append(c)
            boxes.append(None if c == " " else box)
    return "".join(text), boxes
