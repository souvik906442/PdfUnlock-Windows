"""Bengali text in PDFs (no GUI, no PyMuPDF here, so it can be tested alone).

Word often writes a wrong character table for Bengali fonts into a PDF. The embedded
font still knows which letter every glyph is, so the text is read from there."""
import struct

HASANT = "\u09cd"
RA = "\u09b0"
REPH = RA + HASANT


def glyph_letters(font: bytes) -> dict:
    """Glyph number -> the letters it stands for, from a TrueType font's cmap and GSUB tables."""
    def u16(at):
        return struct.unpack_from(">H", font, at)[0]

    def s16(at):
        return struct.unpack_from(">h", font, at)[0]

    def u32(at):
        return struct.unpack_from(">I", font, at)[0]

    tables = {}
    for i in range(u16(4)):
        e = 12 + 16 * i
        tables[font[e:e + 4].decode("latin-1")] = u32(e + 8)
    out = {}

    cmap = tables.get("cmap")
    if cmap is None:
        return out
    for i in range(u16(cmap + 2)):
        table = cmap + u32(cmap + 4 + 8 * i + 4)
        if u16(table) != 4:
            continue
        segments = u16(table + 6) // 2
        ends = table + 14
        starts = ends + 2 * segments + 2
        deltas = starts + 2 * segments
        offsets = deltas + 2 * segments
        for s in range(segments):
            first, last = u16(starts + 2 * s), u16(ends + 2 * s)
            offset = u16(offsets + 2 * s)
            for code in range(first, min(last, 0xFFFE) + 1):
                glyph = code if offset == 0 else u16(offsets + 2 * s + offset + 2 * (code - first))
                if glyph != 0 or offset == 0:
                    glyph = (glyph + u16(deltas + 2 * s)) & 0xFFFF
                if glyph:
                    out.setdefault(glyph, chr(code))
        break

    gsub = tables.get("GSUB")
    if gsub is None:
        return out
    lookups = gsub + u16(gsub + 8)

    def covered(table):
        if u16(table) == 1:
            return [u16(table + 4 + 2 * i) for i in range(u16(table + 2))]
        glyphs = []
        for i in range(u16(table + 2)):
            glyphs.extend(range(u16(table + 4 + 6 * i), u16(table + 6 + 6 * i) + 1))
        return glyphs

    # below-base and post-base shapes are typed hasant first, half letters hasant last
    features = gsub + u16(gsub + 6)
    after_base = set()
    for i in range(u16(features)):
        record = features + 2 + 6 * i
        if font[record:record + 4] not in (b"blwf", b"pstf"):
            continue
        feature = features + u16(record + 4)
        for k in range(u16(feature + 2)):
            after_base.add(u16(feature + 4 + 2 * k))

    def ligatures(at):
        for n, first in enumerate(covered(at + u16(at + 2))):
            group = at + u16(at + 6 + 2 * n)
            for k in range(u16(group)):
                lig = group + u16(group + 2 + 2 * k)
                rest = [u16(lig + 4 + 2 * i) for i in range(u16(lig + 2) - 1)]
                yield u16(lig), [first] + rest

    def apply(kind, at, hasant_first):
        if kind == 1:
            for n, glyph in enumerate(covered(at + u16(at + 2))):
                to = (glyph + s16(at + 4)) & 0xFFFF if u16(at) == 1 else u16(at + 6 + 2 * n)
                if glyph in out:
                    out.setdefault(to, out[glyph])
        elif kind == 4:
            for to, parts in ligatures(at):
                if to not in out and all(p in out for p in parts):
                    letters = "".join(out[p] for p in parts)
                    if hasant_first and len(parts) == 2 and letters.endswith(HASANT):
                        letters = HASANT + letters[:-1]
                    out[to] = letters
        elif kind == 7:
            apply(u16(at + 2), at + u32(at + 4), hasant_first)

    def subtables(i):
        lookup = lookups + u16(lookups + 2 + 2 * i)
        return u16(lookup), [lookup + u16(lookup + 6 + 2 * s) for s in range(u16(lookup + 4))]

    # the hasant has no cmap entry in a trimmed font: it is what joins with ra to make the reph
    ra = next((g for g, s in out.items() if s == RA), None)
    for i in range(u16(lookups)):
        kind, subs = subtables(i)
        if kind != 4:
            continue
        for at in subs:
            for _to, parts in ligatures(at):
                if parts[0] == ra and len(parts) == 2 and parts[1] not in out:
                    out[parts[1]] = HASANT

    # a ligature may be built from another ligature, so repeat until nothing new appears
    before = -1
    while len(out) != before:
        before = len(out)
        for i in range(u16(lookups)):
            kind, subs = subtables(i)
            for at in subs:
                apply(kind, at, i in after_base)
    return out


def _consonant(c):
    return "\u0995" <= c <= "\u09b9" or "\u09dc" <= c <= "\u09df" or c == "\u09ce"


def typing_order(drawn):
    """Drawn order to typed order for [(letters, box)]: the signs i, e, oi are drawn before
    their consonant cluster, and the reph (on top) after it."""
    out = []
    waiting = None
    i = 0
    while i < len(drawn):
        item = drawn[i]
        s = item[0]
        if s in ("\u09bf", "\u09c7", "\u09c8"):
            if waiting:
                out.append(waiting)
            waiting = item
        elif s == REPH:
            at = len(out)
            while (at > 0 and out[at - 1][0] and not _consonant(out[at - 1][0][0])
                   and "\u0981" <= out[at - 1][0][0] <= "\u09d7"):
                at -= 1
            if at > 0 and out[at - 1][0] and _consonant(out[at - 1][0][0]):
                at -= 1
            while at > 0 and out[at - 1][0].endswith(HASANT):
                at -= 1
            out.insert(at, item)
        else:
            out.append(item)
            if waiting and s and not s.endswith(HASANT):
                while i + 1 < len(drawn) and len(drawn[i + 1][0]) > 1 and drawn[i + 1][0].startswith(HASANT):
                    i += 1
                    out.append(drawn[i])
                out.append(waiting)
                waiting = None
        i += 1
    if waiting:
        out.append(waiting)
    return out


def has_bengali(s):
    return any("\u0980" <= c <= "\u09ff" for c in s)
