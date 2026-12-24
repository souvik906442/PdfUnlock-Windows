"""Image viewer for PdfUnlock: zoom / pan, rotate and crop (same behaviour as the Android app)."""
import io
import os
import sys
import tkinter as tk
from tkinter import ttk

from PIL import Image, ImageOps, ImageTk

try:  # iPhone / phone photos
    import pillow_heif
    pillow_heif.register_heif_opener()
except ImportError:
    pass

IMAGE_EXTS = {".jpg", ".jpeg", ".jfif", ".png", ".webp", ".gif", ".bmp", ".tif", ".tiff", ".heic", ".heif"}
KEEP_PNG = {".png", ".webp", ".gif"}  # saved as PNG to keep transparency
MAX_ZOOM = 8.0  # times the fitted size (or 100%, whichever is larger)
LEFT, TOP, RIGHT, BOTTOM = 1, 2, 4, 8
FULL = (0.0, 0.0, 1.0, 1.0)


def is_image(path):
    if os.path.splitext(path)[1].lower() not in IMAGE_EXTS:
        return False
    try:
        with open(path, "rb") as f:
            return f.read(4) != b"%PDF"
    except OSError:
        return False


def load_image(path):
    """Opens a picture turned the right way up (EXIF orientation applied). First frame only."""
    with Image.open(path) as im:
        im.load()
        out = ImageOps.exif_transpose(im)
        icc = im.info.get("icc_profile")
    if out.mode not in ("RGB", "RGBA", "L"):
        alpha = out.mode in ("LA", "PA") or "transparency" in out.info
        out = out.convert("RGBA" if alpha else "RGB")
        icc = None  # the profile belonged to the old colour mode
    if icc:
        out.info["icc_profile"] = icc
    return out


def edited_name(name):
    stem, ext = os.path.splitext(name)
    return stem + "_edited" + (".png" if ext.lower() in KEEP_PNG else ".jpg")


def write_image(img, path):
    """Writes by the extension of `path`; goes through a temp file so a failure can't damage it."""
    ext = os.path.splitext(path)[1].lower()
    fmt = {".png": "PNG", ".webp": "WEBP", ".bmp": "BMP", ".tif": "TIFF", ".tiff": "TIFF",
           ".jpg": "JPEG", ".jpeg": "JPEG"}.get(ext)
    if not fmt:
        raise ValueError("Save as .jpg, .png, .webp, .bmp or .tif")
    icc = img.info.get("icc_profile")
    if fmt == "JPEG" and img.mode not in ("RGB", "L"):
        rgba = img.convert("RGBA")
        img = Image.new("RGB", rgba.size, "white")
        img.paste(rgba, mask=rgba.getchannel("A"))
    opts = {"quality": 95} if fmt in ("JPEG", "WEBP") else {}
    if icc:
        opts["icc_profile"] = icc
    tmp = path + ".~tmp"
    try:
        img.save(tmp, fmt, **opts)
        os.replace(tmp, path)
    finally:
        if os.path.exists(tmp):
            os.remove(tmp)


def drag_box(box, edges, dx, dy, min_w, min_h):
    """Crop box as fractions (l, t, r, b). Moves the sides in `edges`; with none, the whole box."""
    l, t, r, b = box
    if not edges:
        x = min(max(dx, -l), 1 - r)
        y = min(max(dy, -t), 1 - b)
        return (l + x, t + y, r + x, b + y)
    mw, mh = min(min_w, r - l), min(min_h, b - t)
    nl = min(max(l + dx, 0.0), r - mw) if edges & LEFT else l
    nt = min(max(t + dy, 0.0), b - mh) if edges & TOP else t
    nr = min(max(r + dx, l + mw), 1.0) if edges & RIGHT else r
    nb = min(max(b + dy, t + mh), 1.0) if edges & BOTTOM else b
    return (nl, nt, nr, nb)


def box_pixels(box, w, h):
    l, t, r, b = box
    x = min(max(round(l * w), 0), w - 1)
    y = min(max(round(t * h), 0), h - 1)
    return (x, y, x + min(max(round(r * w) - x, 1), w - x), y + min(max(round(b * h) - y, 1), h - y))


def set_wallpaper(img):
    """Makes `img` the Windows desktop wallpaper. The file is kept in AppData because Windows reads it from there."""
    if sys.platform != "win32":
        raise OSError("Setting the wallpaper only works on Windows")
    import ctypes
    import winreg
    folder = os.path.join(os.environ.get("APPDATA") or os.path.expanduser("~"), "PdfUnlock")
    os.makedirs(folder, exist_ok=True)
    path = os.path.join(folder, "wallpaper.bmp")
    write_image(img, path)
    with winreg.OpenKey(winreg.HKEY_CURRENT_USER, r"Control Panel\Desktop", 0, winreg.KEY_SET_VALUE) as k:
        winreg.SetValueEx(k, "WallpaperStyle", 0, winreg.REG_SZ, "10")  # Fill
        winreg.SetValueEx(k, "TileWallpaper", 0, winreg.REG_SZ, "0")
    # SPI_SETDESKWALLPAPER, saved to the user profile and announced to other windows
    if not ctypes.windll.user32.SystemParametersInfoW(20, 0, path, 3):
        raise OSError("Windows refused to change the wallpaper")


class ImageViewer(ttk.Frame):
    """on_change() is called after zoom, rotate, crop or entering/leaving crop mode."""

    def __init__(self, parent, on_change, on_wallpaper, bg="#e9e9ee"):
        super().__init__(parent)
        self.on_change = on_change
        self.img = None
        self.edited = False
        self.cropping = False
        self.zoom = None  # None = fit the window
        self.cx = self.cy = 0.0  # picture pixel shown in the middle
        self.box = FULL
        self._photo = None
        self._drag = None

        bar = ttk.Frame(self, padding=(8, 6))
        bar.pack(side="bottom", fill="x")
        row = ttk.Frame(bar)
        row.pack()
        self.view_bar = ttk.Frame(row)
        ttk.Button(self.view_bar, text="Rotate (R)", command=self.rotate).pack(side="left", padx=4)
        ttk.Button(self.view_bar, text="Crop (C)", command=self.start_crop).pack(side="left", padx=4)
        ttk.Button(self.view_bar, text="Set as wallpaper", command=on_wallpaper).pack(side="left", padx=4)
        self.crop_bar = ttk.Frame(row)
        ttk.Button(self.crop_bar, text="Cancel (Esc)", command=self.cancel_crop).pack(side="left", padx=4)
        ttk.Button(self.crop_bar, text="Done (Enter)", command=self.apply_crop).pack(side="left", padx=4)
        self.view_bar.pack()

        self.canvas = tk.Canvas(self, bg=bg, highlightthickness=0)
        self.canvas.pack(fill="both", expand=True)
        c = self.canvas
        c.bind("<Configure>", lambda e: self.redraw())
        c.bind("<ButtonPress-1>", self._press)
        c.bind("<B1-Motion>", self._move)
        c.bind("<ButtonRelease-1>", lambda e: setattr(self, "_drag", None))
        c.bind("<Double-Button-1>", self._double)
        c.bind("<Motion>", self._hover)
        c.bind("<MouseWheel>", lambda e: self.zoom_by(1.15 if e.delta > 0 else 1 / 1.15, e.x, e.y))
        c.bind("<Button-4>", lambda e: self.zoom_by(1.15, e.x, e.y))
        c.bind("<Button-5>", lambda e: self.zoom_by(1 / 1.15, e.x, e.y))

    # ------------------------------------------------------------- picture
    def show(self, img):
        self.img = img
        self.edited = False
        self._set_cropping(False)
        self.fit()

    def clear(self):
        self.img = None
        self.edited = False
        self._photo = None
        self._set_cropping(False)
        self.canvas.delete("all")

    def rotate(self):
        """90 degrees clockwise."""
        if self.img is None or self.cropping:
            return
        self._replace(self.img.transpose(Image.Transpose.ROTATE_270))

    def start_crop(self):
        if self.img is None or self.cropping:
            return
        self.box = FULL
        self._set_cropping(True)
        self.fit()

    def cancel_crop(self):
        if self.cropping:
            self._set_cropping(False)
            self.fit()

    def apply_crop(self):
        if not self.cropping:
            return
        self._set_cropping(False)
        if self.box == FULL:
            self.fit()
        else:
            self._replace(self.img.crop(box_pixels(self.box, *self.img.size)))

    def _replace(self, img):
        icc = self.img.info.get("icc_profile")
        if icc:
            img.info["icc_profile"] = icc
        self.img = img
        self.edited = True
        self.fit()

    def _set_cropping(self, on):
        self.cropping = on
        self._drag = None
        self.view_bar.pack_forget()
        self.crop_bar.pack_forget()
        (self.crop_bar if on else self.view_bar).pack()
        self.canvas.config(cursor="")

    # ---------------------------------------------------------------- view
    def _size(self):
        return max(self.canvas.winfo_width(), 50), max(self.canvas.winfo_height(), 50)

    def _fit_scale(self):
        vw, vh = self._size()
        pad = 40 if self.cropping else 16  # room for the crop handles
        s = min((vw - pad) / self.img.width, (vh - pad) / self.img.height)
        return s if self.cropping else min(s, 1.0)  # don't blow up small pictures

    def scale(self):
        if self.img is None:
            return 1.0
        return self._fit_scale() if self.zoom is None else self.zoom

    def fit(self):
        if self.img is None:
            return
        self.zoom = None
        self.cx, self.cy = self.img.width / 2, self.img.height / 2
        self.redraw()
        self.on_change()

    def zoom_by(self, f, x=None, y=None):
        """Zooms keeping the picture point under (x, y) where it is."""
        if self.img is None or self.cropping:
            return
        vw, vh = self._size()
        x = vw / 2 if x is None else x
        y = vh / 2 if y is None else y
        old = self.scale()
        low = self._fit_scale()
        new = min(max(old * f, low), max(low, 1.0) * MAX_ZOOM)
        px = self.cx + (x - vw / 2) / old
        py = self.cy + (y - vh / 2) / old
        self.cx, self.cy = px - (x - vw / 2) / new, py - (y - vh / 2) / new
        self.zoom = None if new <= low else new
        self.redraw()
        self.on_change()

    def _rect(self):
        """Canvas position of the whole picture: (left, top, width, height)."""
        vw, vh = self._size()
        s = self.scale()
        w, h = self.img.width, self.img.height
        half_w, half_h = vw / 2 / s, vh / 2 / s
        self.cx = w / 2 if w * s <= vw else min(max(self.cx, half_w), w - half_w)
        self.cy = h / 2 if h * s <= vh else min(max(self.cy, half_h), h - half_h)
        return vw / 2 - self.cx * s, vh / 2 - self.cy * s, w * s, h * s

    def redraw(self):
        c = self.canvas
        c.delete("all")
        if self.img is None:
            return
        vw, vh = self._size()
        s = self.scale()
        left, top, _, _ = self._rect()
        # only the visible part is scaled, so zooming into a big photo stays quick
        x0, y0 = max(0, int(-left / s)), max(0, int(-top / s))
        x1 = min(self.img.width, int((vw - left) / s) + 2)
        y1 = min(self.img.height, int((vh - top) / s) + 2)
        if x1 <= x0 or y1 <= y0:
            return
        size = (max(1, round((x1 - x0) * s)), max(1, round((y1 - y0) * s)))
        how = Image.Resampling.NEAREST if s >= 3 else Image.Resampling.BILINEAR
        part = self.img.resize(size, how, box=(x0, y0, x1, y1), reducing_gap=2.0)
        self._photo = ImageTk.PhotoImage(part)
        c.create_image(round(left + x0 * s), round(top + y0 * s), anchor="nw", image=self._photo)
        if self.cropping:
            self._draw_box()

    def _box_coords(self):
        left, top, w, h = self._rect()
        l, t, r, b = self.box
        return left + l * w, top + t * h, left + r * w, top + b * h

    def _draw_box(self):
        c = self.canvas
        left, top, w, h = self._rect()
        x0, y0, x1, y1 = self._box_coords()
        for a in ((left, top, left + w, y0), (left, y1, left + w, top + h),
                  (left, y0, x0, y1), (x1, y0, left + w, y1)):  # darken what will be cut away
            c.create_rectangle(*a, fill="black", stipple="gray50", outline="")
        for i in (1, 2):
            x, y = x0 + (x1 - x0) * i / 3, y0 + (y1 - y0) * i / 3
            c.create_line(x, y0, x, y1, fill="white", dash=(3, 3))
            c.create_line(x0, y, x1, y, fill="white", dash=(3, 3))
        c.create_rectangle(x0, y0, x1, y1, outline="white", width=2)
        for x, sx in ((x0, 1), (x1, -1)):
            for y, sy in ((y0, 1), (y1, -1)):
                c.create_line(x, y, x + sx * 22, y, fill="white", width=5)
                c.create_line(x, y, x, y + sy * 22, fill="white", width=5)

    # --------------------------------------------------------------- mouse
    def _grabbed(self, x, y, reach=16):
        """Which sides of the crop box are under the mouse; 0 = move; None = outside."""
        x0, y0, x1, y1 = self._box_coords()
        if not (x0 - reach <= x <= x1 + reach and y0 - reach <= y <= y1 + reach):
            return None
        edges = 0
        if min(abs(x - x0), abs(x - x1)) <= reach:
            edges |= LEFT if abs(x - x0) <= abs(x - x1) else RIGHT
        if min(abs(y - y0), abs(y - y1)) <= reach:
            edges |= TOP if abs(y - y0) <= abs(y - y1) else BOTTOM
        return edges

    def _hover(self, e):
        if not self.cropping or self._drag:
            return
        g = self._grabbed(e.x, e.y)
        cur = {None: "", 0: "fleur", LEFT: "sb_h_double_arrow", RIGHT: "sb_h_double_arrow",
               TOP: "sb_v_double_arrow", BOTTOM: "sb_v_double_arrow"}.get(g, "crosshair")
        self.canvas.config(cursor=cur)

    def _press(self, e):
        self.canvas.focus_set()
        self._drag = None
        if self.img is None:
            return
        if self.cropping:
            g = self._grabbed(e.x, e.y)
            if g is not None:
                self._drag = (e.x, e.y, g)
        else:
            self._drag = (e.x, e.y, None)

    def _move(self, e):
        if not self._drag:
            return
        x, y, edges = self._drag
        dx, dy = e.x - x, e.y - y
        self._drag = (e.x, e.y, edges)
        if self.cropping:
            _, _, w, h = self._rect()
            self.box = drag_box(self.box, edges, dx / w, dy / h, 48 / w, 48 / h)
        else:
            s = self.scale()
            self.cx -= dx / s
            self.cy -= dy / s
        self.redraw()

    def _double(self, e):
        if self.img is None or self.cropping:
            return
        if self.zoom is None:
            self.zoom_by(2.5, e.x, e.y)
        else:
            self.fit()

    def wallpaper_image(self, sw, sh):
        """The part seen on screen, trimmed to the screen shape and scaled to sw x sh."""
        vw, vh = self._size()
        s = self.scale()
        left, top, _, _ = self._rect()
        x, y = max(0.0, -left / s), max(0.0, -top / s)
        w = min(float(self.img.width), (vw - left) / s) - x
        h = min(float(self.img.height), (vh - top) / s) - y
        if w / h > sw / sh:
            nw = h * sw / sh
            x, w = x + (w - nw) / 2, nw
        else:
            nh = w * sh / sw
            y, h = y + (h - nh) / 2, nh
        box = (max(0.0, x), max(0.0, y), min(self.img.width, x + w), min(self.img.height, y + h))
        img = self.img if self.img.mode in ("RGB", "L", "RGBA") else self.img.convert("RGB")
        return img.resize((sw, sh), Image.Resampling.LANCZOS, box=box)

    def pdf_bytes(self):
        """The picture as a one-page PDF, for the print dialog."""
        img = self.img
        if img.mode not in ("RGB", "L"):
            rgba = img.convert("RGBA")
            img = Image.new("RGB", rgba.size, "white")
            img.paste(rgba, mask=rgba.getchannel("A"))
        buf = io.BytesIO()
        img.save(buf, "PDF", resolution=150.0, quality=95)
        return buf.getvalue()
