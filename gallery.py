"""Gallery window: folders with pictures ("albums") on the left, a grid of thumbnails on the right."""
import os
import tkinter as tk
from tkinter import filedialog, messagebox, ttk

from PIL import Image, ImageTk

import imageview
import recycle

CELL = 160
THUMB = 140
MAX_DEPTH = 4


def find_albums(root):
    """[(folder, [picture paths, newest first])] under root, newest album first."""
    albums = []
    base = os.path.abspath(root).rstrip(os.sep).count(os.sep)
    for folder, dirs, files in os.walk(root):
        dirs[:] = [d for d in dirs if not d.startswith((".", "$"))]
        if os.path.abspath(folder).count(os.sep) - base >= MAX_DEPTH:
            dirs[:] = []
        pictures = []
        for name in files:
            if os.path.splitext(name)[1].lower() in imageview.IMAGE_EXTS:
                path = os.path.join(folder, name)
                try:
                    pictures.append((os.path.getmtime(path), path))
                except OSError:
                    pass
        if pictures:
            pictures.sort(reverse=True)
            albums.append((pictures[0][0], folder, [p for _m, p in pictures]))
    albums.sort(reverse=True)
    return [(folder, pictures) for _m, folder, pictures in albums]


class Gallery(tk.Toplevel):
    def __init__(self, parent, on_open, on_deleted, start=None):
        super().__init__(parent)
        self.title("Gallery")
        self.geometry("960x680")
        self.minsize(620, 420)
        self.on_open = on_open          # on_open(path)
        self.on_deleted = on_deleted    # on_deleted([paths])
        self.root_dir = start or os.path.join(os.path.expanduser("~"), "Pictures")
        self.albums = []
        self.pictures = []
        self.picked = set()             # indexes into self.pictures
        self.anchor = 0
        self.cols = 1
        self.thumbs = {}                # path -> PhotoImage (None: unreadable)
        self._queue = []
        self._job = None
        self._build()
        self.protocol("WM_DELETE_WINDOW", self.destroy)
        self.after(50, self.reload)

    def _build(self):
        bar = ttk.Frame(self, padding=(8, 6))
        bar.pack(fill="x")
        ttk.Button(bar, text="Choose folder…", command=self.choose).pack(side="left")
        ttk.Button(bar, text="Refresh", command=self.reload).pack(side="left", padx=6)
        ttk.Button(bar, text="Select all", command=self.select_all).pack(side="left")
        self.del_btn = ttk.Button(bar, text="Delete", command=self.delete, state="disabled")
        self.del_btn.pack(side="left", padx=6)
        self.info = ttk.Label(bar, text="", foreground="#666")
        self.info.pack(side="right")

        body = ttk.Frame(self)
        body.pack(fill="both", expand=True)
        self.list = tk.Listbox(body, width=28, activestyle="none", exportselection=False,
                               borderwidth=0, highlightthickness=0)
        self.list.pack(side="left", fill="y", padx=(8, 4), pady=(0, 8))
        self.list.bind("<<ListboxSelect>>", lambda e: self._show_album())
        sb = ttk.Scrollbar(body, orient="vertical")
        sb.pack(side="right", fill="y")
        self.canvas = tk.Canvas(body, bg="#e9e9ee", highlightthickness=0)
        self.canvas.pack(side="left", fill="both", expand=True, pady=(0, 8))
        sb.config(command=self.canvas.yview)
        self.sb = sb
        self.canvas.config(yscrollcommand=self._scrolled)
        c = self.canvas
        c.bind("<Configure>", lambda e: self._layout())
        c.bind("<MouseWheel>", lambda e: c.yview_scroll(int(-e.delta / 120) * 3, "units"))
        c.bind("<Button-1>", self._click)
        c.bind("<Control-Button-1>", self._ctrl_click)
        c.bind("<Shift-Button-1>", self._shift_click)
        c.bind("<Double-Button-1>", self._double)
        self.bind("<Delete>", lambda e: self.delete())
        self.bind("<Control-a>", lambda e: self.select_all())
        self.bind("<Escape>", lambda e: self.destroy())

    def choose(self):
        d = filedialog.askdirectory(parent=self, initialdir=self.root_dir, title="Choose a folder of pictures")
        if d:
            self.root_dir = d
            self.reload()

    def reload(self):
        current = self.list.curselection()
        keep = self.albums[current[0]][0] if current and self.albums else None
        self.info.config(text="Looking for pictures…")
        self.config(cursor="watch")
        self.update_idletasks()
        self.albums = find_albums(self.root_dir)
        self.config(cursor="")
        self.thumbs.clear()             # a file may have been changed since it was read
        self.list.delete(0, "end")
        for folder, pictures in self.albums:
            self.list.insert("end", f"{os.path.basename(folder.rstrip(os.sep)) or folder}  ({len(pictures)})")
        if self.albums:
            folders = [f for f, _p in self.albums]
            i = folders.index(keep) if keep in folders else 0
            self.list.selection_set(i)
            self.list.see(i)
        self._show_album()

    def _show_album(self):
        sel = self.list.curselection()
        self.pictures = list(self.albums[sel[0]][1]) if sel and self.albums else []
        self.picked.clear()
        self.anchor = 0
        self.canvas.yview_moveto(0)
        self._layout()
        self._update_info()
        if not self.albums:
            self.info.config(text=f"No pictures in {self.root_dir}")

    def _update_info(self):
        n = len(self.picked)
        self.del_btn.config(state="normal" if n else "disabled", text=f"Delete ({n})" if n else "Delete")
        self.info.config(text=f"{len(self.pictures)} pictures - double-click to open, Ctrl+click to pick more")

    # ---------------------------------------------------------------- grid
    def _position(self, i):
        return (i % self.cols) * CELL + 4, (i // self.cols) * CELL + 4

    def _layout(self):
        self.canvas.delete("all")
        width = max(self.canvas.winfo_width(), CELL)
        self.cols = max(1, width // CELL)
        rows = (len(self.pictures) + self.cols - 1) // self.cols
        self.canvas.config(scrollregion=(0, 0, width, max(rows * CELL + 8, self.canvas.winfo_height())))
        self._visible()

    def _scrolled(self, a, b):
        self.sb.set(a, b)
        self._visible()

    def _visible(self):
        """Draws the cells on screen; their thumbnails are read one at a time."""
        top = self.canvas.canvasy(0)
        first = max(0, int(top // CELL)) * self.cols
        last = min(len(self.pictures), (int((top + self.canvas.winfo_height()) // CELL) + 2) * self.cols)
        self._queue = []
        for i in range(first, last):
            if not self.canvas.find_withtag(f"c{i}"):
                self._cell(i)
            if self.pictures[i] not in self.thumbs:
                self._queue.append(i)
        if self._queue and self._job is None:
            self._job = self.after(1, self._load_one)

    def _cell(self, i):
        self.canvas.delete(f"c{i}")
        x, y = self._position(i)
        path = self.pictures[i]
        on = i in self.picked
        self.canvas.create_rectangle(x + 2, y + 2, x + CELL - 6, y + CELL - 6, fill="white",
                                     outline="#2f7bff" if on else "#ccc", width=4 if on else 1, tags=f"c{i}")
        thumb = self.thumbs.get(path)
        mid = (x + (CELL - 4) // 2, y + (CELL - 4) // 2)
        if thumb:
            self.canvas.create_image(*mid, image=thumb, tags=f"c{i}")
        else:
            text = os.path.basename(path) if path in self.thumbs else "…"
            self.canvas.create_text(*mid, text=text, width=THUMB, fill="#666", tags=f"c{i}")

    def _load_one(self):
        self._job = None
        if not self._queue:
            return
        i = self._queue.pop(0)
        if i < len(self.pictures):
            path = self.pictures[i]
            try:
                img = imageview.load_image(path)
                img.thumbnail((THUMB - 6, THUMB - 6), Image.LANCZOS)
                self.thumbs[path] = ImageTk.PhotoImage(img)
            except Exception:
                self.thumbs[path] = None
            self._cell(i)
        if self._queue:
            self._job = self.after(1, self._load_one)

    # ------------------------------------------------------------ selecting
    def _index(self, e):
        col = int(self.canvas.canvasx(e.x) // CELL)
        i = int(self.canvas.canvasy(e.y) // CELL) * self.cols + col
        return i if 0 <= col < self.cols and 0 <= i < len(self.pictures) else None

    def _pick(self, picked):
        changed = self.picked ^ picked
        self.picked = picked
        for i in changed:
            if self.canvas.find_withtag(f"c{i}"):
                self._cell(i)
        self._update_info()

    def _click(self, e):
        self.canvas.focus_set()
        i = self._index(e)
        if i is not None:
            self.anchor = i
        self._pick(set() if i is None else {i})

    def _ctrl_click(self, e):
        i = self._index(e)
        if i is not None:
            self.anchor = i
            self._pick(self.picked ^ {i})

    def _shift_click(self, e):
        i = self._index(e)
        if i is not None:
            a, b = sorted((self.anchor, i))
            self._pick(set(range(a, b + 1)))

    def select_all(self):
        self._pick(set(range(len(self.pictures))))

    def _double(self, e):
        i = self._index(e)
        if i is not None:
            self.on_open(self.pictures[i])

    def delete(self):
        paths = [self.pictures[i] for i in sorted(self.picked)]
        if not paths:
            return
        what = os.path.basename(paths[0]) if len(paths) == 1 else f"{len(paths)} pictures"
        if not messagebox.askyesno("PDF Unlock", f"Move {what} to the Recycle Bin?", parent=self):
            return
        try:
            recycle.to_recycle_bin(paths)
        except Exception as e:
            messagebox.showerror("PDF Unlock", f"Delete failed:\n{e}", parent=self)
        gone = [p for p in paths if not os.path.exists(p)]
        if gone:
            self.on_deleted(gone)
        self.reload()
