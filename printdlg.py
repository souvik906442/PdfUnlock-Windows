"""Print dialog for PdfUnlock (Windows): printer, copies, pages, paper size, scale, several pages per sheet,
orientation, grayscale, preview."""
import tkinter as tk
from tkinter import ttk, messagebox

import pymupdf as fitz

A4_MM = (210.0, 297.0)
MM = 72.0 / 25.4  # points per millimetre

# name -> (width mm, height mm, DMPAPER code); None = printer default; "custom" = typed sizes
PAPERS = {
    "Printer default": None,
    "A4": (210.0, 297.0, 9),
    "A3": (297.0, 420.0, 8),
    "A5": (148.0, 210.0, 11),
    "Letter": (215.9, 279.4, 1),
    "Legal": (215.9, 355.6, 5),
    "Custom size…": "custom",
}
PER_SHEET = {"1": (1, 1), "2": (2, 1), "4": (2, 2), "6": (3, 2), "9": (3, 3), "16": (4, 4)}


# --------------------------------------------------------------------- helpers
def list_printers():
    """Returns (names, default_name). Empty list if no printer / not Windows."""
    try:
        import win32print
        flags = win32print.PRINTER_ENUM_LOCAL | win32print.PRINTER_ENUM_CONNECTIONS
        names = [p[2] for p in win32print.EnumPrinters(flags, None, 1)]
        try:
            default = win32print.GetDefaultPrinter()
        except Exception:
            default = names[0] if names else ""
        return names, default
    except Exception:
        return [], ""


def open_printer_properties(hwnd, printer):
    """The printer's own Properties window (win32print has no wrapper for it, so winspool is called directly)."""
    import ctypes
    from ctypes import wintypes
    sp = ctypes.WinDLL("winspool.drv", use_last_error=True)
    sp.OpenPrinterW.argtypes = [wintypes.LPWSTR, ctypes.POINTER(wintypes.HANDLE), ctypes.c_void_p]
    sp.OpenPrinterW.restype = wintypes.BOOL
    sp.PrinterProperties.argtypes = [wintypes.HWND, wintypes.HANDLE]
    sp.PrinterProperties.restype = wintypes.BOOL
    sp.ClosePrinter.argtypes = [wintypes.HANDLE]
    h = wintypes.HANDLE()
    if not sp.OpenPrinterW(printer, ctypes.byref(h), None):
        raise OSError(f"Can't open printer (error {ctypes.get_last_error()})")
    try:
        sp.PrinterProperties(hwnd, h)
    finally:
        sp.ClosePrinter(h)


def parse_pages(text, n):
    """'1-3, 5' -> [0, 1, 2, 4] (zero based). Raises ValueError on bad input."""
    out = []
    for part in text.replace(" ", "").split(","):
        if not part:
            continue
        if "-" in part:
            a, b = part.split("-", 1)
            a, b = int(a), int(b)
            if a > b:
                a, b = b, a
        else:
            a = b = int(part)
        if a < 1 or b > n:
            raise ValueError(f"Pages must be between 1 and {n}")
        for i in range(a, b + 1):
            if i - 1 not in out:
                out.append(i - 1)
    if not out:
        raise ValueError("Enter the pages to print")
    return out


def layout(pw, ph, aw, ah, mode, pct=100.0, multi=False):
    """A page (pw x ph pt) put into an area (aw x ah pt). Returns scale, w, h, x, y in points.
    mode: fit | shrink | actual | custom. With several pages per sheet a page never grows beyond its cell."""
    fit = min(aw / pw, ah / ph)
    if mode == "fit":
        f = fit
    elif mode == "shrink":
        f = min(1.0, fit)
    elif mode == "custom":
        f = max(0.05, pct / 100.0)
    else:
        f = 1.0
    if multi:
        f = min(f, fit)
    w, h = pw * f, ph * f
    if mode == "fit" or multi:
        return f, w, h, (aw - w) / 2, (ah - h) / 2
    return f, w, h, 0.0, 0.0


def cell_of(k, cols, rows, vertical):
    return (k // rows, k % rows) if vertical else (k % cols, k // cols)


def _create_dc(printer, landscape, paper):
    import win32print, win32gui, win32ui, win32con
    try:
        h = win32print.OpenPrinter(printer)
        try:
            dm = win32print.GetPrinter(h, 2)["pDevMode"]
        finally:
            win32print.ClosePrinter(h)
        dm.Orientation = win32con.DMORIENT_LANDSCAPE if landscape else win32con.DMORIENT_PORTRAIT
        dm.Fields |= win32con.DM_ORIENTATION
        if paper:
            w, h_, code = paper
            if code:
                dm.PaperSize = code
                dm.Fields |= win32con.DM_PAPERSIZE
            else:  # custom size, in tenths of a millimetre
                dm.PaperSize = 256  # DMPAPER_USER
                dm.PaperWidth = int(round(w * 10))
                dm.PaperLength = int(round(h_ * 10))
                dm.Fields |= win32con.DM_PAPERSIZE | win32con.DM_PAPERWIDTH | win32con.DM_PAPERLENGTH
        return win32ui.CreateDCFromHandle(win32gui.CreateDC("WINSPOOL", printer, dm))
    except Exception:
        dc = win32ui.CreateDC()
        dc.CreatePrinterDC(printer)
        return dc


def _pix_to_image(pix):
    from PIL import Image
    mode = "L" if pix.n == 1 else "RGB"
    img = Image.frombuffer(mode, (pix.width, pix.height), pix.samples, "raw", mode, pix.stride, 1)
    return img.convert("RGB") if mode == "L" else img


def _border(img):
    from PIL import ImageDraw
    ImageDraw.Draw(img).rectangle((0, 0, img.width - 1, img.height - 1), outline=(120, 120, 120))
    return img


# ---------------------------------------------------------------------- dialog
class PrintDialog(tk.Toplevel):
    def __init__(self, parent, data, name, current_page=0):
        super().__init__(parent)
        self.title("Print")
        self.transient(parent)
        self.resizable(False, False)
        self.doc = fitz.open("pdf", data)
        self.name = name
        self.n = self.doc.page_count
        self.cur = max(0, min(current_page, self.n - 1))
        self.sheet_i = 0
        self._photo = None

        names, default = list_printers()
        self.printers = names
        self.v_printer = tk.StringVar(value=default or (names[0] if names else ""))
        self.v_copies = tk.StringVar(value="1")
        self.v_gray = tk.BooleanVar(value=False)
        self.v_pages = tk.StringVar(value="all")
        self.v_range = tk.StringVar(value=f"1-{self.n}" if self.n > 1 else "1")
        self.v_size = tk.StringVar(value="shrink")
        self.v_pct = tk.StringVar(value="100")
        self.v_orient = tk.StringVar(value="auto")
        self.v_paper = tk.StringVar(value="Printer default")
        self.v_pw = tk.StringVar(value="210")
        self.v_ph = tk.StringVar(value="297")
        self.v_preset = tk.StringVar(value="1")
        self.v_cols = tk.StringVar(value="1")
        self.v_rows = tk.StringVar(value="1")
        self.v_vert = tk.BooleanVar(value=False)
        self.v_border = tk.BooleanVar(value=False)

        self._build()
        for v in (self.v_gray, self.v_size, self.v_pct, self.v_orient, self.v_paper, self.v_pw, self.v_ph,
                  self.v_cols, self.v_rows, self.v_vert, self.v_border, self.v_pages, self.v_range):
            v.trace_add("write", lambda *_: self._preview())
        self._preview()
        self.protocol("WM_DELETE_WINDOW", self._cancel)
        self.bind("<Escape>", lambda e: self._cancel())
        self.update_idletasks()
        x = parent.winfo_rootx() + max(0, (parent.winfo_width() - self.winfo_width()) // 2)
        y = parent.winfo_rooty() + max(0, (parent.winfo_height() - self.winfo_height()) // 4)
        self.geometry(f"+{max(0, x)}+{max(0, y)}")
        self.grab_set()
        self.wait_window()

    # ------------------------------------------------------------------ layout
    def _build(self):
        root = ttk.Frame(self, padding=12)
        root.pack(fill="both", expand=True)

        top = ttk.Frame(root)
        top.pack(fill="x")
        ttk.Label(top, text="Printer:").grid(row=0, column=0, sticky="w")
        self.cb = ttk.Combobox(top, textvariable=self.v_printer, values=self.printers, state="readonly", width=40)
        self.cb.grid(row=0, column=1, padx=6, sticky="we")
        ttk.Button(top, text="Properties…", command=self._props).grid(row=0, column=2)
        ttk.Label(top, text="Copies:").grid(row=1, column=0, sticky="w", pady=(8, 0))
        cf = ttk.Frame(top)
        cf.grid(row=1, column=1, sticky="w", padx=6, pady=(8, 0))
        ttk.Spinbox(cf, from_=1, to=99, width=5, textvariable=self.v_copies).pack(side="left")
        ttk.Checkbutton(cf, text="Print in grayscale (black and white)", variable=self.v_gray).pack(side="left", padx=14)

        body = ttk.Frame(root)
        body.pack(fill="both", expand=True, pady=(10, 0))
        left = ttk.Frame(body)
        left.pack(side="left", fill="y")

        g1 = ttk.LabelFrame(left, text="Pages to Print", padding=8)
        g1.pack(fill="x")
        ttk.Radiobutton(g1, text="All", variable=self.v_pages, value="all").grid(row=0, column=0, sticky="w")
        ttk.Radiobutton(g1, text="Current", variable=self.v_pages, value="cur").grid(row=0, column=1, sticky="w", padx=10)
        ttk.Radiobutton(g1, text="Pages", variable=self.v_pages, value="range").grid(row=1, column=0, sticky="w", pady=(6, 0))
        e = ttk.Entry(g1, textvariable=self.v_range, width=14)
        e.grid(row=1, column=1, sticky="w", padx=10, pady=(6, 0))
        e.bind("<FocusIn>", lambda _e: self.v_pages.set("range"))
        ttk.Label(g1, text=f"of {self.n}").grid(row=1, column=2, sticky="w")

        g2 = ttk.LabelFrame(left, text="Paper Size", padding=8)
        g2.pack(fill="x", pady=(8, 0))
        pc = ttk.Combobox(g2, textvariable=self.v_paper, values=list(PAPERS), state="readonly", width=18)
        pc.grid(row=0, column=0, columnspan=4, sticky="w")
        ttk.Label(g2, text="Width").grid(row=1, column=0, sticky="w", pady=(6, 0))
        ttk.Entry(g2, textvariable=self.v_pw, width=6).grid(row=1, column=1, padx=4, pady=(6, 0))
        ttk.Label(g2, text="Height").grid(row=1, column=2, sticky="w", pady=(6, 0))
        ttk.Entry(g2, textvariable=self.v_ph, width=6).grid(row=1, column=3, padx=4, pady=(6, 0))
        ttk.Label(g2, text="mm (used for “Custom size…”)").grid(row=2, column=0, columnspan=4, sticky="w")

        g3 = ttk.LabelFrame(left, text="Page Sizing & Handling", padding=8)
        g3.pack(fill="x", pady=8)
        ttk.Radiobutton(g3, text="Fit", variable=self.v_size, value="fit").grid(row=0, column=0, sticky="w")
        ttk.Radiobutton(g3, text="Actual size", variable=self.v_size, value="actual").grid(row=0, column=1, sticky="w", padx=10)
        ttk.Radiobutton(g3, text="Shrink oversized pages", variable=self.v_size, value="shrink").grid(
            row=1, column=0, columnspan=2, sticky="w")
        cs = ttk.Frame(g3)
        cs.grid(row=2, column=0, columnspan=2, sticky="w")
        ttk.Radiobutton(cs, text="Custom scale:", variable=self.v_size, value="custom").pack(side="left")
        ce = ttk.Entry(cs, textvariable=self.v_pct, width=5)
        ce.pack(side="left", padx=4)
        ce.bind("<FocusIn>", lambda _e: self.v_size.set("custom"))
        ttk.Label(cs, text="%").pack(side="left")

        g4 = ttk.LabelFrame(left, text="Multiple pages per sheet", padding=8)
        g4.pack(fill="x")
        pr = ttk.Combobox(g4, textvariable=self.v_preset, values=list(PER_SHEET) + ["Custom"], state="readonly", width=8)
        pr.grid(row=0, column=0, sticky="w")
        pr.bind("<<ComboboxSelected>>", self._preset)
        ttk.Label(g4, text="across").grid(row=0, column=1, padx=(10, 2))
        ttk.Spinbox(g4, from_=1, to=6, width=3, textvariable=self.v_cols, command=self._custom_grid).grid(row=0, column=2)
        ttk.Label(g4, text="down").grid(row=0, column=3, padx=(8, 2))
        ttk.Spinbox(g4, from_=1, to=6, width=3, textvariable=self.v_rows, command=self._custom_grid).grid(row=0, column=4)
        ttk.Checkbutton(g4, text="Fill down first (vertical order)", variable=self.v_vert).grid(
            row=1, column=0, columnspan=5, sticky="w", pady=(6, 0))
        ttk.Checkbutton(g4, text="Print page borders", variable=self.v_border).grid(
            row=2, column=0, columnspan=5, sticky="w")

        g5 = ttk.LabelFrame(left, text="Orientation", padding=8)
        g5.pack(fill="x", pady=(8, 0))
        for i, (t, v) in enumerate((("Auto", "auto"), ("Portrait", "portrait"), ("Landscape", "landscape"))):
            ttk.Radiobutton(g5, text=t, variable=self.v_orient, value=v).grid(row=0, column=i, padx=(0, 8))

        right = ttk.Frame(body)
        right.pack(side="left", padx=(16, 0), anchor="n")
        self.scale_lbl = ttk.Label(right, text="")
        self.scale_lbl.pack()
        self.cv = tk.Canvas(right, width=330, height=460, bg="#d0d0d6", highlightthickness=0)
        self.cv.pack(pady=4)
        nav = ttk.Frame(right)
        nav.pack()
        ttk.Button(nav, text="<", width=3, command=lambda: self._go(-1)).pack(side="left")
        self.pg_lbl = ttk.Label(nav, text="", width=26, anchor="center")
        self.pg_lbl.pack(side="left")
        ttk.Button(nav, text=">", width=3, command=lambda: self._go(1)).pack(side="left")

        self.msg = tk.StringVar(value="" if self.printers else "No printer found on this PC")
        ttk.Label(root, textvariable=self.msg, foreground="#b00020").pack(anchor="w", pady=(8, 0))
        btns = ttk.Frame(root)
        btns.pack(fill="x", pady=(4, 0))
        ttk.Button(btns, text="Cancel", command=self._cancel).pack(side="right")
        self.print_btn = ttk.Button(btns, text="Print", command=self._print,
                                    state="normal" if self.printers else "disabled")
        self.print_btn.pack(side="right", padx=8)

    # ---------------------------------------------------------------- settings
    def _preset(self, _e=None):
        c, r = PER_SHEET.get(self.v_preset.get(), (None, None))
        if c:
            self.v_cols.set(str(c))
            self.v_rows.set(str(r))

    def _custom_grid(self):
        self.v_preset.set("Custom")

    def _grid(self):
        try:
            c = max(1, min(6, int(self.v_cols.get())))
            r = max(1, min(6, int(self.v_rows.get())))
        except ValueError:
            c, r = 1, 1
        return c, r

    def _pct(self):
        try:
            return max(5.0, min(1000.0, float(self.v_pct.get())))
        except ValueError:
            return 100.0

    def _paper(self):
        """None (printer default) or (width mm, height mm, DMPAPER code or 0 for custom)."""
        p = PAPERS.get(self.v_paper.get())
        if p == "custom":
            try:
                w = max(50.0, min(2000.0, float(self.v_pw.get())))
                h = max(50.0, min(2000.0, float(self.v_ph.get())))
            except ValueError:
                return A4_MM + (9,)
            return (w, h, 0)
        return p

    def _sheet_pts(self):
        p = self._paper()
        w, h = (p[0], p[1]) if p else A4_MM
        return w * MM, h * MM  # portrait paper

    def _landscape(self, first_page):
        o = self.v_orient.get()
        if o == "landscape":
            return True
        if o == "portrait":
            return False
        sw, sh = self._sheet_pts()
        cols, rows = self._grid()
        pw, ph = first_page.rect.width, first_page.rect.height
        port = min(sw / cols / pw, sh / rows / ph)
        land = min(sh / cols / pw, sw / rows / ph)
        return land > port * 1.0001

    # ----------------------------------------------------------------- preview
    def _sheets(self, pages):
        per = self._grid()[0] * self._grid()[1]
        return [pages[i:i + per] for i in range(0, len(pages), per)] or [[]]

    def _go(self, d):
        total = len(self._sheets(list(range(self.n))))
        self.sheet_i = max(0, min(total - 1, self.sheet_i + d))
        self._preview()

    def _preview(self):
        try:
            from PIL import ImageTk
        except Exception:
            return
        cols, rows = self._grid()
        sheets = self._sheets(list(range(self.n)))
        self.sheet_i = max(0, min(len(sheets) - 1, self.sheet_i))
        pages = sheets[self.sheet_i]
        if not pages:
            return
        first = self.doc[pages[0]]
        land = self._landscape(first)
        sw, sh = self._sheet_pts()
        aw, ah = (sh, sw) if land else (sw, sh)
        multi = cols * rows > 1
        mode, pct = self.v_size.get(), self._pct()
        if multi:
            lab = f"Sheet {self.sheet_i + 1} of {len(sheets)}  (pages {pages[0] + 1}-{pages[-1] + 1})"
        else:
            lab = f"Page {self.sheet_i + 1} of {len(sheets)}"
        self.pg_lbl.config(text=lab)

        cw, ch = 330, 460
        s = min((cw - 16) / aw, (ch - 16) / ah)
        pxw, pxh = int(aw * s), int(ah * s)
        ox, oy = (cw - pxw) // 2, (ch - pxh) // 2
        self.cv.delete("all")
        self.cv.create_rectangle(ox, oy, ox + pxw, oy + pxh, fill="white", outline="#555")
        self._photos = []
        cell_w, cell_h = aw / cols, ah / rows
        first_f = None
        for k, idx in enumerate(pages):
            page = self.doc[idx]
            pw, ph = page.rect.width, page.rect.height
            rot = (not multi) and self.v_orient.get() == "auto" and ((pw > ph) != land)
            if rot:
                pw, ph = ph, pw
            pad = 3.0 if multi else 0.0
            f, w, h, x, y = layout(pw, ph, cell_w - 2 * pad, cell_h - 2 * pad, mode, pct, multi)
            if first_f is None:
                first_f = f
            c, r = cell_of(k, cols, rows, self.v_vert.get())
            px = (c * cell_w + pad + x) * s
            py = (r * cell_h + pad + y) * s
            sc = f * s
            pix = page.get_pixmap(matrix=fitz.Matrix(sc, sc),
                                  colorspace=fitz.csGRAY if self.v_gray.get() else fitz.csRGB, alpha=False)
            img = _pix_to_image(pix)
            if rot:
                img = img.rotate(90, expand=True)
            if multi and self.v_border.get():
                img = _border(img)
            ix, iy = int(px), int(py)
            img = img.crop((0, 0, max(1, min(img.width, pxw - ix)), max(1, min(img.height, pxh - iy))))
            ph_img = ImageTk.PhotoImage(img)
            self._photos.append(ph_img)
            self.cv.create_image(ox + ix, oy + iy, image=ph_img, anchor="nw")
        self.scale_lbl.config(text=f"Scale: {int(round((first_f or 1) * 100))}%")

    # ----------------------------------------------------------------- actions
    def _props(self):
        try:
            open_printer_properties(self.winfo_id(), self.v_printer.get())
        except Exception as e:
            messagebox.showerror("Print", f"Couldn't open printer properties:\n{e}", parent=self)

    def _cancel(self):
        try:
            self.doc.close()
        except Exception:
            pass
        self.grab_release()
        self.destroy()

    def _print(self):
        try:
            copies = int(self.v_copies.get())
            if not 1 <= copies <= 99:
                raise ValueError
        except ValueError:
            self.msg.set("Copies must be a number from 1 to 99")
            return
        try:
            which = self.v_pages.get()
            if which == "all":
                pages = list(range(self.n))
            elif which == "cur":
                pages = [self.cur]
            else:
                pages = parse_pages(self.v_range.get(), self.n)
        except ValueError as e:
            self.msg.set(str(e) or "Check the page numbers")
            return
        if self.v_size.get() == "custom":
            try:
                if not 5 <= float(self.v_pct.get()) <= 1000:
                    raise ValueError
            except ValueError:
                self.msg.set("Custom scale must be between 5 and 1000 %")
                return
        self.msg.set("Printing…")
        self.print_btn.config(state="disabled")
        self.update_idletasks()
        try:
            self._send(self.v_printer.get(), pages, copies)
        except Exception as e:  # noqa: BLE001
            self.print_btn.config(state="normal")
            self.msg.set("")
            messagebox.showerror("Print", f"Printing failed:\n{e}", parent=self)
            return
        self._cancel()

    def _send(self, printer, pages, copies):
        import win32con
        from PIL import ImageWin

        orient = self.v_orient.get()
        cols, rows = self._grid()
        multi = cols * rows > 1
        mode, pct = self.v_size.get(), self._pct()
        gray = self.v_gray.get()
        vertical, border = self.v_vert.get(), self.v_border.get()
        want_land = self._landscape(self.doc[pages[0]])
        dc = _create_dc(printer, want_land, self._paper())
        try:
            hres, vres = dc.GetDeviceCaps(win32con.HORZRES), dc.GetDeviceCaps(win32con.VERTRES)
            dpix, dpiy = dc.GetDeviceCaps(win32con.LOGPIXELSX), dc.GetDeviceCaps(win32con.LOGPIXELSY)
            paper_land = hres > vres
            aw, ah = hres / dpix * 72.0, vres / dpiy * 72.0   # printable area in points
            cell_w, cell_h = aw / cols, ah / rows
            pad = 3.0 if multi else 0.0
            per = cols * rows
            dc.StartDoc(self.name)
            try:
                for _ in range(copies):
                    for s0 in range(0, len(pages), per):
                        dc.StartPage()
                        for k, idx in enumerate(pages[s0:s0 + per]):
                            page = self.doc[idx]
                            pw, ph = page.rect.width, page.rect.height
                            rot = (not multi) and orient == "auto" and ((pw > ph) != paper_land)
                            if rot:
                                pw, ph = ph, pw
                            f, w, h, x, y = layout(pw, ph, cell_w - 2 * pad, cell_h - 2 * pad, mode, pct, multi)
                            c, r = cell_of(k, cols, rows, vertical)
                            sc = f * min(dpix, 300) / 72.0     # render at most 300 dpi, the printer scales it
                            pix = page.get_pixmap(matrix=fitz.Matrix(sc, sc),
                                                  colorspace=fitz.csGRAY if gray else fitz.csRGB, alpha=False)
                            img = _pix_to_image(pix)
                            if rot:
                                img = img.rotate(90, expand=True)
                            if multi and border:
                                img = _border(img)
                            dx = int((c * cell_w + pad + x) / 72.0 * dpix)
                            dy = int((r * cell_h + pad + y) / 72.0 * dpiy)
                            dw, dh = int(w / 72.0 * dpix), int(h / 72.0 * dpiy)
                            ImageWin.Dib(img).draw(dc.GetHandleOutput(), (dx, dy, dx + dw, dy + dh))
                        dc.EndPage()
                dc.EndDoc()
            except Exception:
                try:
                    dc.AbortDoc()
                except Exception:
                    pass
                raise
        finally:
            try:
                dc.DeleteDC()
            except Exception:
                pass
