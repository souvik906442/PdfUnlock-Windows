"""Photo editor maths and drawing (no GUI). Same formulas as the Android app."""
from dataclasses import dataclass, replace  # noqa: F401 (replace is used by the editor)

import numpy as np
from PIL import Image, ImageDraw

FILTERS = ["Original", "B&W", "Sepia", "Warm", "Cool", "Fade"]
FRAMES = ["None", "White", "Black", "Polaroid"]
SLIDERS = ["exposure", "contrast", "vibrance", "saturation", "highlights"]


@dataclass(frozen=True)
class Stroke:
    points: tuple          # ((x, y), ...) as fractions of the picture
    color: str
    width: float           # fraction of the shorter side


@dataclass(frozen=True)
class Text:
    text: str
    x: float               # centre, fraction of the picture
    y: float
    size: float            # fraction of the shorter side
    color: str


@dataclass(frozen=True)
class EditState:
    exposure: float = 0.0  # sliders run from -1 to 1
    contrast: float = 0.0
    vibrance: float = 0.0
    saturation: float = 0.0
    highlights: float = 0.0
    filter: str = "Original"
    frame: str = "None"
    strokes: tuple = ()
    texts: tuple = ()

    @property
    def changes_color(self):
        return any(getattr(self, s) for s in SLIDERS) or self.filter != "Original"

    def with_(self, **kw):
        return replace(self, **kw)


class History:
    """Undo / redo."""

    def __init__(self, first):
        self.present, self.past, self.future = first, [], []

    def push(self, state):
        if state != self.present:
            self.past = (self.past + [self.present])[-50:]
            self.present, self.future = state, []

    def undo(self):
        if self.past:
            self.future.insert(0, self.present)
            self.present = self.past.pop()

    def redo(self):
        if self.future:
            self.past.append(self.present)
            self.present = self.future.pop(0)


def frame_insets(frame, w, h):
    """Border added around a w x h picture: left, top, right, bottom."""
    m = min(w, h)
    if frame in ("White", "Black"):
        e = round(m * 0.04)
        return e, e, e, e
    if frame == "Polaroid":
        e = round(m * 0.05)
        return e, e, e, round(m * 0.2)
    return 0, 0, 0, 0


def _luma(r, g, b):
    return 0.299 * r + 0.587 * g + 0.114 * b


def adjust_pixels(rgb, s):
    """rgb: uint8 array (..., 3). Returns a new array."""
    px = rgb.astype(np.float32)
    px *= 2.0 ** s.exposure
    r, g, b = px[..., 0], px[..., 1], px[..., 2]
    if s.highlights:     # only the bright half is affected
        add = s.highlights * np.clip(_luma(r, g, b) / 127.5 - 1, 0, 1) * 64
        r, g, b = r + add, g + add, b + add
    c = 1 + s.contrast * 0.8
    r, g, b = (np.clip((v - 128) * c + 128, 0, 255) for v in (r, g, b))
    if s.saturation or s.vibrance:     # vibrance acts more on dull colours
        dull = 1 - (np.maximum(np.maximum(r, g), b) - np.minimum(np.minimum(r, g), b)) / 255
        k = (1 + s.saturation) * (1 + s.vibrance * dull)
        lum = _luma(r, g, b)
        r, g, b = (lum + (v - lum) * k for v in (r, g, b))
    f = s.filter
    if f == "B&W":
        r = g = b = _luma(r, g, b)
    elif f == "Sepia":
        lum = _luma(r, g, b)
        r, g, b = lum * 1.07 + 16, lum * 0.95 + 8, lum * 0.76
    elif f == "Warm":
        r, g, b = r * 1.10, g * 1.02, b * 0.86
    elif f == "Cool":
        r, g, b = r * 0.88, g * 1.01, b * 1.12
    elif f == "Fade":
        r, g, b = (v * 0.78 + 40 for v in (r, g, b))
    return np.clip(np.stack([r, g, b], axis=-1) + 0.5, 0, 255).astype(np.uint8)


def recolor(img, s):
    """The picture with sliders and filter applied, keeping transparency."""
    out = img.convert("RGBA" if img.mode == "RGBA" else "RGB")
    if out is img:
        out = img.copy()
    if not s.changes_color:
        return out
    w, h = out.size
    for y in range(0, h, 256):     # in strips, so a large photo needs little extra memory
        box = (0, y, w, min(y + 256, h))
        part = np.asarray(out.crop(box))
        new = part.copy()
        new[..., :3] = adjust_pixels(part[..., :3], s)
        out.paste(Image.fromarray(new, out.mode), box)
    return out


def _stroke_mask(points, width):
    """Smooth mask of a round-ended line, and where its top-left corner goes."""
    pad = width / 2 + 2
    x0 = int(min(p[0] for p in points) - pad)
    y0 = int(min(p[1] for p in points) - pad)
    w = int(max(p[0] for p in points) + pad) - x0 + 1
    h = int(max(p[1] for p in points) + pad) - y0 + 1
    k = 3 if w * h < 2_000_000 else 2
    mask = Image.new("L", (w * k, h * k), 0)
    d = ImageDraw.Draw(mask)
    pts = [((x - x0) * k, (y - y0) * k) for x, y in points]
    r = max(width * k / 2, 0.5)
    if len(pts) > 1:
        d.line(pts, fill=255, width=max(1, round(width * k)), joint="curve")
    for x, y in (pts[0], pts[-1]):
        d.ellipse((x - r, y - r, x + r, y + r), fill=255)
    return mask.resize((w, h), Image.LANCZOS), (x0, y0)


def render(base, s, text_mask):
    """Strokes, texts and frame on top of an already recoloured picture.

    text_mask(text, pixel_size) -> "L" image of the lettering."""
    out = base.copy()
    w, h = out.size
    side = min(w, h)
    for st in s.strokes:
        mask, at = _stroke_mask([(x * w, y * h) for x, y in st.points], st.width * side)
        out.paste(Image.new(out.mode, mask.size, st.color), at, mask)
    for t in s.texts:
        px = max(4, round(t.size * side))
        mask = text_mask(t.text, px)
        at = (round(t.x * w - mask.width / 2), round(t.y * h - mask.height / 2))
        out.paste(Image.new(out.mode, mask.size, "#000000"), (at[0] + max(1, px // 24), at[1] + max(1, px // 24)),
                  mask.point(lambda v: v // 2))
        out.paste(Image.new(out.mode, mask.size, t.color), at, mask)
    if s.frame == "None":
        return out
    left, top, right, bottom = frame_insets(s.frame, w, h)
    framed = Image.new(out.mode, (w + left + right, h + top + bottom),
                       "#000000" if s.frame == "Black" else "#ffffff")
    framed.paste(out, (left, top))
    return framed
