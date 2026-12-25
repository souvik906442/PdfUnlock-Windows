"""Photo editor window: adjust, filter, frame, draw, text, undo / redo."""
import tkinter as tk
from tkinter import colorchooser, messagebox, ttk

from PIL import Image, ImageTk

import editmath
from textrender import text_mask

COLORS = ["#ffffff", "#000000", "#ff3b30", "#ff9500", "#ffcc00", "#34c759", "#007aff", "#af52de"]
PREVIEW_MAX = 1400


class PhotoEditor(tk.Toplevel):
    """Modal. `result` is the edited full-size picture, or None if cancelled."""

    def __init__(self, parent, img):
        super().__init__(parent)
        self.title("Edit picture")
        self.geometry("1000x720")
        self.minsize(760, 520)
        self.transient(parent)
        self.full = img
        self.small = img.copy()
        self.small.thumbnail((PREVIEW_MAX, PREVIEW_MAX), Image.LANCZOS)
        self.result = None
        self.history = editmath.History(editmath.EditState())
        self.state_now = self.history.present
        self.zoom = 1.0                 # 1 = fits the window
        self.pan = [0.0, 0.0]
        self.tab = "Adjust"
        self.selected = None            # index of the selected text
        self._colored = None            # (colour settings, recoloured preview)
        self._shown = None              # preview with everything drawn
        self._job = None
        self._line = []                 # stroke being drawn, picture fractions
        self._drag = None
        self._pan_from = None
        self.color = tk.StringVar(value="#ff3b30")
        self.brush = tk.DoubleVar(value=0.012)
        self.tsize = tk.DoubleVar(value=0.08)
        self.words = tk.StringVar()
        self._build()
        self.protocol("WM_DELETE_WINDOW", self._cancel)
        self.bind("<Control-z>", lambda e: self._step(self.history.undo))
        self.bind("<Control-y>", lambda e: self._step(self.history.redo))
        self.bind("<Escape>", lambda e: self._cancel())
        self.update_idletasks()
        self.grab_set()
        self.focus_set()
        self.wait_window()

    # ------------------------------------------------------------------ UI
    def _build(self):
        top = ttk.Frame(self, padding=(8, 6))
        top.pack(fill="x")
        ttk.Button(top, text="Cancel", command=self._cancel).pack(side="left")
        ttk.Button(top, text="Undo", command=lambda: self._step(self.history.undo)).pack(side="left", padx=(12, 0))
        ttk.Button(top, text="Redo", command=lambda: self._step(self.history.redo)).pack(side="left", padx=6)
        ttk.Button(top, text="Fit", command=self._fit).pack(side="left")
        ttk.Button(top, text="Done", command=self._done).pack(side="right")
        ttk.Label(top, text="Wheel: zoom · right-drag: move", foreground="#666").pack(side="right", padx=12)

        side = ttk.Notebook(self, width=260)
        side.pack(side="right", fill="y", padx=(0, 6), pady=(0, 6))
        self.notebook = side
        pages = {}
        for name in ("Adjust", "Filter", "Frame", "Draw", "Text"):
            pages[name] = ttk.Frame(side, padding=12)
            side.add(pages[name], text=name)
        side.bind("<<NotebookTabChanged>>", self._tab_changed)

        self.scales = {}
        for name in editmath.SLIDERS:
            ttk.Label(pages["Adjust"], text=name.title()).pack(anchor="w")
            s = ttk.Scale(pages["Adjust"], from_=-1, to=1, command=lambda v, n=name: self._slide(n, v))
            s.pack(fill="x", pady=(0, 10))
            s.bind("<ButtonRelease-1>", lambda e: self._commit())
            s.bind("<KeyRelease>", lambda e: self._commit())
            self.scales[name] = s

        self.filter_var = tk.StringVar(value="Original")
        for name in editmath.FILTERS:
            ttk.Radiobutton(pages["Filter"], text=name, value=name, variable=self.filter_var,
                            command=lambda: self._apply(filter=self.filter_var.get())).pack(anchor="w", pady=4)
        self.frame_var = tk.StringVar(value="None")
        for name in editmath.FRAMES:
            ttk.Radiobutton(pages["Frame"], text=name, value=name, variable=self.frame_var,
                            command=lambda: self._apply(frame=self.frame_var.get())).pack(anchor="w", pady=4)

        d = pages["Draw"]
        ttk.Label(d, text="Colour").pack(anchor="w")
        self._palette(d)
        ttk.Label(d, text="Brush size").pack(anchor="w", pady=(12, 0))
        ttk.Scale(d, from_=0.003, to=0.06, variable=self.brush).pack(fill="x")

        t = pages["Text"]
        entry = ttk.Entry(t, textvariable=self.words)
        entry.pack(fill="x")
        entry.bind("<Return>", lambda e: self._add_text())
        ttk.Button(t, text="Add text", command=self._add_text).pack(fill="x", pady=6)
        ttk.Label(t, text="Size").pack(anchor="w")
        size = ttk.Scale(t, from_=0.03, to=0.3, variable=self.tsize, command=lambda v: self._resize_text())
        size.pack(fill="x")
        size.bind("<ButtonRelease-1>", lambda e: self._commit())
        ttk.Label(t, text="Colour").pack(anchor="w", pady=(10, 0))
        self._palette(t)
        ttk.Button(t, text="Delete selected text", command=self._delete_text).pack(fill="x", pady=(12, 0))
        ttk.Label(t, text="Click a text to select it, drag to move.", foreground="#666",
                  wraplength=230).pack(anchor="w", pady=(8, 0))

        self.canvas = tk.Canvas(self, bg="#202024", highlightthickness=0)
        self.canvas.pack(side="left", fill="both", expand=True, padx=6, pady=(0, 6))
        c = self.canvas
        c.bind("<Configure>", lambda e: self._draw())
        c.bind("<MouseWheel>", self._wheel)
        c.bind("<ButtonPress-1>", self._press)
        c.bind("<B1-Motion>", self._move)
        c.bind("<ButtonRelease-1>", self._release)
        for n in (2, 3):
            c.bind(f"<ButtonPress-{n}>", lambda e: setattr(self, "_pan_from", (e.x, e.y)))
            c.bind(f"<B{n}-Motion>", self._pan_move)

    def _palette(self, parent):
        row = ttk.Frame(parent)
        row.pack(anchor="w", pady=4)
        for i, col in enumerate(COLORS):
            tk.Button(row, bg=col, activebackground=col, width=2, relief="raised",
                      command=lambda c=col: self._pick(c)).grid(row=i // 4, column=i % 4, padx=2, pady=2)
        ttk.Button(parent, text="More colours…", command=self._custom).pack(anchor="w")

    def _custom(self):
        col = colorchooser.askcolor(self.color.get(), parent=self)[1]
        if col:
            self._pick(col)

    def _pick(self, col):
        self.color.set(col)
        if self.tab == "Text" and self.selected is not None:
            self._change_text(color=col)
            self._commit()

    def _tab_changed(self, _e):
        self.tab = self.notebook.tab(self.notebook.select(), "text")
        self.canvas.config(cursor={"Draw": "pencil", "Text": "fleur"}.get(self.tab, ""))
        self._draw()

    # -------------------------------------------------------------- changes
    def _slide(self, name, value):
        v = round(float(value), 2)
        if v != getattr(self.state_now, name):
            self.state_now = self.state_now.with_(**{name: v})
            self._later()

    def _apply(self, **kw):
        self.state_now = self.state_now.with_(**kw)
        self._commit()

    def _commit(self):
        self.history.push(self.state_now)
        self._later()

    def _step(self, move):
        move()
        self.state_now = self.history.present
        if self.selected is not None and self.selected >= len(self.state_now.texts):
            self.selected = None
        for n, s in self.scales.items():
            s.set(getattr(self.state_now, n))
        self.filter_var.set(self.state_now.filter)
        self.frame_var.set(self.state_now.frame)
        self._later()

    def _add_text(self):
        words = self.words.get().strip()
        if not words:
            return
        t = editmath.Text(words, 0.5, 0.5, round(self.tsize.get(), 3), self.color.get())
        self.selected = len(self.state_now.texts)
        self._apply(texts=self.state_now.texts + (t,))
        self.words.set("")

    def _change_text(self, **kw):
        texts = list(self.state_now.texts)
        texts[self.selected] = editmath.replace(texts[self.selected], **kw)
        self.state_now = self.state_now.with_(texts=tuple(texts))
        self._later()

    def _resize_text(self):
        if self.selected is not None:
            self._change_text(size=round(self.tsize.get(), 3))

    def _delete_text(self):
        if self.selected is None:
            return
        texts = list(self.state_now.texts)
        del texts[self.selected]
        self.selected = None
        self._apply(texts=tuple(texts))

    # -------------------------------------------------------------- display
    def _later(self):
        self._shown = None
        if self._job is None:
            self._job = self.after(30, self._draw)

    def _preview(self):
        s = self.state_now
        key = (tuple(getattr(s, n) for n in editmath.SLIDERS), s.filter)
        if self._colored is None or self._colored[0] != key:
            self._colored = (key, editmath.recolor(self.small, s))
            self._shown = None
        if self._shown is None:
            self._shown = editmath.render(self._colored[1], s, text_mask)
        return self._shown

    def _geometry(self):
        """Scale and top-left corner of the framed preview on the canvas."""
        img = self._preview()
        cw, ch = max(self.canvas.winfo_width(), 2), max(self.canvas.winfo_height(), 2)
        scale = min((cw - 20) / img.width, (ch - 20) / img.height) * self.zoom
        x = (cw - img.width * scale) / 2 + self.pan[0]
        y = (ch - img.height * scale) / 2 + self.pan[1]
        return scale, x, y

    def _draw(self):
        if self._job is not None:
            self.after_cancel(self._job)
            self._job = None
        img = self._preview()
        scale, x, y = self._geometry()
        cw, ch = max(self.canvas.winfo_width(), 2), max(self.canvas.winfo_height(), 2)
        # only the visible part is scaled, so deep zoom stays quick
        box = (max(0, int(-x / scale)), max(0, int(-y / scale)),
               min(img.width, int((cw - x) / scale) + 2), min(img.height, int((ch - y) / scale) + 2))
        self.canvas.delete("all")
        if box[2] <= box[0] or box[3] <= box[1]:
            return
        size = (max(1, round((box[2] - box[0]) * scale)), max(1, round((box[3] - box[1]) * scale)))
        self._photo = ImageTk.PhotoImage(img.crop(box).resize(size, Image.BILINEAR))
        self.canvas.create_image(x + box[0] * scale, y + box[1] * scale, anchor="nw", image=self._photo)
        if self.tab == "Text" and self.selected is not None:
            t = self.state_now.texts[self.selected]
            left, top, w, h = self._picture_rect()
            mw, mh = self._text_size(t)
            cx, cy = left + t.x * w, top + t.y * h
            self.canvas.create_rectangle(cx - mw / 2, cy - mh / 2, cx + mw / 2, cy + mh / 2,
                                         outline="#2f7bff", width=2, dash=(4, 2))

    def _picture_rect(self):
        """Where the picture itself (inside any frame) is on the canvas."""
        scale, x, y = self._geometry()
        w, h = self.small.size
        left, top = editmath.frame_insets(self.state_now.frame, w, h)[:2]
        return x + left * scale, y + top * scale, w * scale, h * scale

    def _text_size(self, t):
        w, h = self.small.size
        mask = text_mask(t.text, max(4, round(t.size * min(w, h))))
        scale = self._geometry()[0]
        return mask.width * scale, mask.height * scale

    def _fraction(self, e):
        left, top, w, h = self._picture_rect()
        return (e.x - left) / w, (e.y - top) / h

    # ---------------------------------------------------------------- mouse
    def _fit(self):
        self.zoom, self.pan = 1.0, [0.0, 0.0]
        self._draw()

    def _wheel(self, e):
        old = self.zoom
        self.zoom = min(max(old * (1.2 if e.delta > 0 else 1 / 1.2), 1.0), 10.0)
        k = self.zoom / old
        cx, cy = self.canvas.winfo_width() / 2, self.canvas.winfo_height() / 2
        self.pan[0] = (e.x - cx) * (1 - k) + self.pan[0] * k
        self.pan[1] = (e.y - cy) * (1 - k) + self.pan[1] * k
        if self.zoom == 1.0:
            self.pan = [0.0, 0.0]
        self._draw()

    def _pan_move(self, e):
        if self._pan_from:
            self.pan[0] += e.x - self._pan_from[0]
            self.pan[1] += e.y - self._pan_from[1]
            self._pan_from = (e.x, e.y)
            self._draw()

    def _press(self, e):
        fx, fy = self._fraction(e)
        if self.tab == "Draw":
            if 0 <= fx <= 1 and 0 <= fy <= 1:
                self._line = [(fx, fy)]
                self._last = (e.x, e.y)
        elif self.tab == "Text":
            self.selected = None
            _l, _t, w, h = self._picture_rect()
            for i in reversed(range(len(self.state_now.texts))):
                t = self.state_now.texts[i]
                mw, mh = self._text_size(t)
                if abs(fx - t.x) * w <= mw / 2 and abs(fy - t.y) * h <= mh / 2:
                    self.selected = i
                    self._drag = (t.x - fx, t.y - fy)
                    self.tsize.set(t.size)
                    break
            self._draw()
        else:
            self._pan_from = (e.x, e.y)

    def _move(self, e):
        if self.tab == "Draw" and self._line:
            fx, fy = self._fraction(e)
            self._line.append((min(max(fx, 0), 1), min(max(fy, 0), 1)))
            _l, _t, w, h = self._picture_rect()
            self.canvas.create_line(*self._last, e.x, e.y, fill=self.color.get(), capstyle="round",
                                    width=max(1, self.brush.get() / self.zoom * min(w, h)))
            self._last = (e.x, e.y)
        elif self.tab == "Text" and self.selected is not None and self._drag:
            fx, fy = self._fraction(e)
            self._change_text(x=min(max(fx + self._drag[0], 0), 1), y=min(max(fy + self._drag[1], 0), 1))
        elif self.tab not in ("Draw", "Text"):
            self._pan_move(e)

    def _release(self, _e):
        if self.tab == "Draw" and self._line:
            # zoomed in, the brush gets finer on the picture, so details can be drawn
            stroke = editmath.Stroke(tuple(self._line), self.color.get(), self.brush.get() / self.zoom)
            self._line = []
            self._apply(strokes=self.state_now.strokes + (stroke,))
        elif self.tab == "Text" and self._drag:
            self._drag = None
            self._commit()

    # ----------------------------------------------------------------- end
    def _done(self):
        s = self.state_now
        if s != editmath.EditState():
            self.config(cursor="watch")
            self.update_idletasks()
            try:
                self.result = editmath.render(editmath.recolor(self.full, s), s, text_mask)
            except Exception as e:  # e.g. not enough memory
                self.config(cursor="")
                messagebox.showerror("PDF Unlock", f"Couldn't save the edit:\n{e}", parent=self)
                return
        self.destroy()

    def _cancel(self):
        if self.state_now != editmath.EditState() and not messagebox.askyesno(
                "PDF Unlock", "Discard your changes?", parent=self):
            return
        self.destroy()
