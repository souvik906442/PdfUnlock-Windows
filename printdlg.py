"""Print dialog for PdfUnlock (Windows): printer, copies, pages, sizing, orientation, grayscale, preview."""
import tkinter as tk
from tkinter import ttk, messagebox

import pymupdf as fitz

A4 = (595.0, 842.0)  # points; only used for the preview paper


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


def layout(pw, ph, aw, ah, mode):
    """Page (pw x ph pt) placed on a printable area (aw x ah pt). Returns scale, w, h, x, y in points."""
    if mode == "fit":
        f = min(aw / pw, ah / ph)
    elif mode == "shrink":
        f = min(1.0, aw / pw, ah / ph)
    else:  # actual size
        f = 1.0
    w, h = pw * f, ph * f
    if mode == "fit":
        return f, w, h, (aw - w) / 2, (ah - h) / 2
    return f, w, h, 0.0, 0.0


def _create_dc(printer, landscape):
    import win32print, win32gui, win32ui, win32con
    try:
        h = win32print.OpenPrinter(printer)
        try:
            dm = win32print.GetPrinter(h, 2)["pDevMode"]
        finally:
            win32print.ClosePrinter(h)
        dm.Orientation = win32con.DMORIENT_LANDSCAPE if landscape else win32con.DMORIENT_PORTRAIT
        dm.Fields |= win32con.DM_ORIENTATION
        return win32ui.CreateDCFromHandle(win32gui.CreateDC("WINSPOOL", printer, dm))
    except Exception:
        dc = win32ui.CreateDC()
        dc.CreatePrinterDC(printer)
        return dc


def _pix_to_image(pix, gray):
    from PIL import Image
    mode = "L" if pix.n == 1 else "RGB"
    img = Image.frombuffer(mode, (pix.width, pix.height), pix.samples, "raw", mode, pix.stride, 1)
    return img.convert("RGB") if mode == "L" else img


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
        self.prev_i = self.cur
        self._photo = None

        names, default = list_printers()
        self.printers = names
        self.v_printer = tk.StringVar(value=default or (names[0] if names else ""))
        self.v_copies = tk.StringVar(value="1")
        self.v_gray = tk.BooleanVar(value=False)
        self.v_pages = tk.StringVar(value="all")
        self.v_range = tk.StringVar(value=f"1-{self.n}" if self.n > 1 else "1")
        self.v_size = tk.StringVar(value="shrink")
        self.v_orient = tk.StringVar(value="auto")

        self._build()
        for v in (self.v_gray, self.v_size, self.v_orient):
            v.trace_add("write", lambda *_: self._preview())
        self._preview()
        self.protocol("WM_DELETE_WINDOW", self._cancel)
        self.bind("<Escape>", lambda e: self._cancel())
        self.update_idletasks()
        x = parent.winfo_rootx() + max(0, (parent.winfo_width() - self.winfo_width()) // 2)
        y = parent.winfo_rooty() + max(0, (parent.winfo_height() - self.winfo_height()) // 3)
        self.geometry(f"+{x}+{y}")
        self.grab_set()
        self.wait_window()

    # ------------------------------------------------------------------ layout
    def _build(self):
        root = ttk.Frame(self, padding=12)
        root.pack(fill="both", expand=True)

        top = ttk.Frame(root)
        top.pack(fill="x")
        ttk.Label(top, text="Printer:").grid(row=0, column=0, sticky="w")
        self.cb = ttk.Combobox(top, textvariable=self.v_printer, values=self.printers, state="readonly", width=38)
        self.cb.grid(row=0, column=1, padx=6, sticky="we")
        ttk.Button(top, text="Properties…", command=self._props).grid(row=0, column=2)
        ttk.Label(top, text="Copies:").grid(row=1, column=0, sticky="w", pady=(8, 0))
        ttk.Spinbox(top, from_=1, to=99, width=5, textvariable=self.v_copies).grid(row=1, column=1, sticky="w", padx=6, pady=(8, 0))
        ttk.Checkbutton(top, text="Print in grayscale (black and white)", variable=self.v_gray).grid(
            row=1, column=1, sticky="e", pady=(8, 0))

        body = ttk.Frame(root)
        body.pack(fill="both", expand=True, pady=(10, 0))
        left = ttk.Frame(body)
        left.pack(side="left", fill="y")

        g1 = ttk.LabelFrame(left, text="Pages to Print", padding=8)
        g1.pack(fill="x")
        ttk.Radiobutton(g1, text="All", variable=self.v_pages, value="all").grid(row=0, column=0, sticky="w")
        ttk.Radiobutton(g1, text="Current", variable=self.v_pages, value="cur").grid(row=0, column=1, sticky="w", padx=10)
        ttk.Radiobutton(g1, text="Pages", variable=self.v_pages, value="range").grid(row=1, column=0, sticky="w", pady=(6, 0))
        e = ttk.Entry(g1, textvariable=self.v_range, width=16)
        e.grid(row=1, column=1, columnspan=2, sticky="w", padx=10, pady=(6, 0))
        e.bind("<FocusIn>", lambda _e: self.v_pages.set("range"))
        ttk.Label(g1, text=f"of {self.n}").grid(row=1, column=3, sticky="w")

        g2 = ttk.LabelFrame(left, text="Page Sizing & Handling", padding=8)
        g2.pack(fill="x", pady=8)
        ttk.Radiobutton(g2, text="Fit", variable=self.v_size, value="fit").pack(anchor="w")
        ttk.Radiobutton(g2, text="Actual size", variable=self.v_size, value="actual").pack(anchor="w")
        ttk.Radiobutton(g2, text="Shrink oversized pages", variable=self.v_size, value="shrink").pack(anchor="w")

        g3 = ttk.LabelFrame(left, text="Orientation", padding=8)
        g3.pack(fill="x")
        for t, v in (("Auto", "auto"), ("Portrait", "portrait"), ("Landscape", "landscape")):
            ttk.Radiobutton(g3, text=t, variable=self.v_orient, value=v).pack(anchor="w")

        right = ttk.Frame(body)
        right.pack(side="left", padx=(16, 0))
        self.scale_lbl = ttk.Label(right, text="")
        self.scale_lbl.pack()
        self.cv = tk.Canvas(right, width=300, height=410, bg="#d0d0d6", highlightthickness=0)
        self.cv.pack(pady=4)
        nav = ttk.Frame(right)
        nav.pack()
        ttk.Button(nav, text="<", width=3, command=lambda: self._go(-1)).pack(side="left")
        self.pg_lbl = ttk.Label(nav, text="", width=14, anchor="center")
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

    # ----------------------------------------------------------------- preview
    def _go(self, d):
        self.prev_i = max(0, min(self.n - 1, self.prev_i + d))
        self._preview()

    def _landscape_for(self, page):
        o = self.v_orient.get()
        if o == "landscape":
            return True
        if o == "portrait":
            return False
        return page.rect.width > page.rect.height

    def _preview(self):
        try:
            from PIL import ImageTk
        except Exception:
            return
        page = self.doc[self.prev_i]
        self.pg_lbl.config(text=f"Page {self.prev_i + 1} of {self.n}")
        land = self._landscape_for(page)
        aw, ah = (A4[1], A4[0]) if land else A4
        pw, ph = page.rect.width, page.rect.height
        auto_rot = self.v_orient.get() == "auto" and ((pw > ph) != land)
        if auto_rot:
            pw, ph = ph, pw
        mode = self.v_size.get()
        f, w, h, x, y = layout(pw, ph, aw, ah, mode)
        self.scale_lbl.config(text=f"Scale: {int(round(f * 100))}%")
        cw, ch = 300, 410
        s = min((cw - 16) / aw, (ch - 16) / ah)
        px, py = int(aw * s), int(ah * s)
        ox, oy = (cw - px) // 2, (ch - py) // 2
        self.cv.delete("all")
        self.cv.create_rectangle(ox, oy, ox + px, oy + py, fill="white", outline="#555")
        sc = f * s
        pix = page.get_pixmap(matrix=fitz.Matrix(sc, sc),
                              colorspace=fitz.csGRAY if self.v_gray.get() else fitz.csRGB, alpha=False)
        img = _pix_to_image(pix, self.v_gray.get())
        if auto_rot:
            img = img.rotate(90, expand=True)
        ix, iy = int(x * s), int(y * s)
        img = img.crop((0, 0, max(1, min(img.width, px - ix)), max(1, min(img.height, py - iy))))
        self._photo = ImageTk.PhotoImage(img)
        self.cv.create_image(ox + ix, oy + iy, image=self._photo, anchor="nw")

    # ----------------------------------------------------------------- actions
    def _props(self):
        try:
            import win32print
            h = win32print.OpenPrinter(self.v_printer.get())
            try:
                win32print.PrinterProperties(self.winfo_id(), h)
            finally:
                win32print.ClosePrinter(h)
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
        first = self.doc[pages[0]]
        want_land = (orient == "landscape") or (orient == "auto" and first.rect.width > first.rect.height)
        dc = _create_dc(printer, want_land)
        gray = self.v_gray.get()
        mode = self.v_size.get()
        try:
            hres, vres = dc.GetDeviceCaps(win32con.HORZRES), dc.GetDeviceCaps(win32con.VERTRES)
            dpix, dpiy = dc.GetDeviceCaps(win32con.LOGPIXELSX), dc.GetDeviceCaps(win32con.LOGPIXELSY)
            paper_land = hres > vres
            aw, ah = hres / dpix * 72.0, vres / dpiy * 72.0
            dc.StartDoc(self.name)
            try:
                for _ in range(copies):
                    for idx in pages:
                        page = self.doc[idx]
                        pw, ph = page.rect.width, page.rect.height
                        rot = orient == "auto" and ((pw > ph) != paper_land)
                        if rot:
                            pw, ph = ph, pw
                        f, w, h, x, y = layout(pw, ph, aw, ah, mode)
                        sc = f * min(dpix, 300) / 72.0     # render at most 300 dpi, the printer scales it
                        pix = page.get_pixmap(matrix=fitz.Matrix(sc, sc),
                                              colorspace=fitz.csGRAY if gray else fitz.csRGB, alpha=False)
                        img = _pix_to_image(pix, gray)
                        if rot:
                            img = img.rotate(90, expand=True)
                        dx, dy = int(x / 72.0 * dpix), int(y / 72.0 * dpiy)
                        dw, dh = int(w / 72.0 * dpix), int(h / 72.0 * dpiy)
                        dc.StartPage()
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
