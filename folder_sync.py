"""Folder Sync — desktop folder comparison (tkinter).

Compare-only app: two panes (left/right), each with its own folder
selection. Rows are color-coded by comparison status. No sync yet —
`compare.py` holds the pure logic a future sync engine will reuse.
"""

from __future__ import annotations

import tkinter as tk
from tkinter import filedialog, ttk

from compare import HashCache, Status, compare, summarize, validate_folder
import settings
import single_instance

__version__ = "0.1.2.0"

FONT_SIZE = 11  # base UI font size (px); bump here to scale the whole app

# Tag name -> (background, foreground) for tree rows.
TAG_COLORS = {
    Status.SAME.value: ("#ffffff", "#333333"),
    Status.NEWER_LEFT.value: ("#d7f0d7", "#1b5e20"),   # green: left is newer
    Status.NEWER_RIGHT.value: ("#ffe3c2", "#8a4b00"),  # orange: right is newer
    Status.ONLY_LEFT.value: ("#fff3b0", "#6b5900"),    # yellow: missing right
    Status.ONLY_RIGHT.value: ("#ffd6d6", "#8a1a1a"),   # red: missing left
    Status.TYPE_MISMATCH.value: ("#e6d9f2", "#4a2a6b"),  # purple: file vs folder
    Status.DIFFERS.value: ("#e2e2e2", "#444444"),        # gray: subtree differs
}

LEGEND = [
    (Status.SAME.value, "identical"),
    (Status.NEWER_LEFT.value, "newer on left"),
    (Status.NEWER_RIGHT.value, "newer on right"),
    (Status.ONLY_LEFT.value, "only on left"),
    (Status.ONLY_RIGHT.value, "only on right"),
    (Status.TYPE_MISMATCH.value, "type mismatch"),
    (Status.DIFFERS.value, "subtree differs"),
]


class FolderPane:
    """One side of the app: folder selector + contents tree."""

    def __init__(self, parent: tk.Misc, side: str) -> None:
        self.side = side
        self._iids: dict[str, str] = {}  # rel_path -> tree item id
        self._dir_iids: set[str] = set()  # item ids that are folders
        self.frame = ttk.Frame(parent, padding=(4, 4))
        frame = self.frame

        bar = ttk.Frame(frame)
        bar.pack(fill=tk.X)
        ttk.Label(bar, text=f"{side} folder:").pack(side=tk.LEFT)
        self.path_var = tk.StringVar()
        entry = ttk.Entry(bar, textvariable=self.path_var)
        entry.pack(side=tk.LEFT, fill=tk.X, expand=True, padx=(6, 6))
        ttk.Button(bar, text="Browse…", command=self._browse).pack(side=tk.LEFT)

        columns = ("size", "modified", "status")
        self.tree = ttk.Treeview(
            frame, columns=columns, show="tree headings", selectmode="browse"
        )
        self.tree.heading("#0", text="Name")
        self.tree.heading("size", text="Size")
        self.tree.heading("modified", text="Modified")
        self.tree.heading("status", text="Comparison")
        self.tree.column("#0", width=280, minwidth=160)
        self.tree.column("size", width=90, anchor="e")
        self.tree.column("modified", width=150)
        self.tree.column("status", width=150)
        for tag, colors in TAG_COLORS.items():
            self.tree.tag_configure(tag, background=colors[0], foreground=colors[1])
        self.tree.bind("<Double-1>", self._toggle_expand)

        scroll = ttk.Scrollbar(frame, orient=tk.VERTICAL, command=self.tree.yview)
        self.tree.configure(yscrollcommand=scroll.set)
        self.tree.pack(side=tk.LEFT, fill=tk.BOTH, expand=True, pady=(6, 0))
        scroll.pack(side=tk.LEFT, fill=tk.Y, pady=(6, 0))

    def _browse(self) -> None:
        chosen = filedialog.askdirectory(
            title=f"Choose {self.side} folder",
            initialdir=self.path_var.get() or None,
        )
        if chosen:
            self.path_var.set(chosen)

    def _toggle_expand(self, event) -> None:
        """Double-click a folder row to expand/collapse it."""
        iid = self.tree.identify_row(event.y)
        if iid and iid in self._dir_iids:
            self.tree.item(iid, open=not self.tree.item(iid, "open"))

    def clear(self) -> None:
        for item in self.tree.get_children():
            self.tree.delete(item)
        self._iids.clear()
        self._dir_iids.clear()

    def add_row(self, row) -> None:
        if row.status is Status.ONLY_LEFT and self.side == "Right":
            return  # nothing to show on the side where it is missing
        if row.status is Status.ONLY_RIGHT and self.side == "Left":
            return
        tag = row.status.value
        display = f"📁 {row.name}" if row.is_dir else f"📄 {row.name}"
        parent = self._iids.get(row.parent_rel, "")
        iid = self.tree.insert(
            parent,
            tk.END,
            text=display,
            values=(row.size_left() if self.side == "Left" else row.size_right(),
                    row.mtime_left() if self.side == "Left" else row.mtime_right(),
                    row.status.value),
            tags=(tag,),
            open=not (row.is_dir and row.status is Status.SAME),
        )
        self._iids[row.rel_path] = iid
        if row.is_dir:
            self._dir_iids.add(iid)


class App(tk.Tk):
    def __init__(self) -> None:
        super().__init__()
        self.title(f"Folder Sync {__version__} — comparison only")
        self.geometry("1680x960")
        self.minsize(800, 450)
        self.protocol("WM_DELETE_WINDOW", self._on_close)
        self._hash_cache = HashCache()  # reused across comparisons

        # Larger, consistent fonts across all ttk widgets.
        style = ttk.Style(self)
        style.configure(".", font=("Segoe UI", FONT_SIZE))
        style.configure("Treeview", font=("Segoe UI", FONT_SIZE), rowheight=FONT_SIZE + 12)
        style.configure("Treeview.Heading", font=("Segoe UI", FONT_SIZE, "bold"))

        top = ttk.Frame(self, padding=(8, 8, 8, 0))
        top.pack(fill=tk.X)
        ttk.Button(top, text="Compare", command=self.run_comparison).pack(side=tk.LEFT)
        self.summary_var = tk.StringVar(value="Select a folder on each side, then Compare.")
        ttk.Label(top, textvariable=self.summary_var, padding=(12, 0)).pack(side=tk.LEFT)

        panes = ttk.Frame(self, padding=8)
        panes.pack(fill=tk.BOTH, expand=True)
        panes.columnconfigure(0, weight=1, uniform="pane")
        panes.columnconfigure(1, weight=1, uniform="pane")
        panes.rowconfigure(0, weight=1)
        self.left = FolderPane(panes, "Left")
        self.left.frame.grid(row=0, column=0, sticky="nsew")
        self.right = FolderPane(panes, "Right")
        self.right.frame.grid(row=0, column=1, sticky="nsew")

        # Restore previously used folders.
        saved = settings.load()
        self.left.path_var.set(saved["left_path"])
        self.right.path_var.set(saved["right_path"])

        legend = ttk.Frame(self, padding=(8, 0, 8, 8))
        legend.pack(fill=tk.X)
        for status, label in LEGEND:
            bg, fg = TAG_COLORS[status]
            chip = tk.Label(legend, text=f"  {label}  ", background=bg, foreground=fg,
                            relief=tk.GROOVE, bd=1, font=("Segoe UI", FONT_SIZE))
            chip.pack(side=tk.LEFT, padx=(0, 6))

    def focus_self(self) -> None:
        """Raise our window when another launch asks us to (thread-safe)."""
        self.after(0, lambda: (self.deiconify(), self.lift(), self.focus_force()))

    def _on_close(self) -> None:
        settings.save(self.left.path_var.get(), self.right.path_var.get())
        self.destroy()

    def run_comparison(self) -> None:
        self.left.clear()
        self.right.clear()
        try:
            left_dir = validate_folder(self.left.path_var.get())
            right_dir = validate_folder(self.right.path_var.get())
            rows = compare(left_dir, right_dir, hash_cache=self._hash_cache)
        except (ValueError, OSError) as exc:
            self.summary_var.set(f"Error: {exc}")
            return

        settings.save(self.left.path_var.get(), self.right.path_var.get())

        for row in rows:
            self.left.add_row(row)
            self.right.add_row(row)

        counts = summarize(rows)
        self.summary_var.set(
            f"{len(rows)} items — "
            f"{counts[Status.SAME]} identical, "
            f"{counts[Status.NEWER_LEFT]} newer left, "
            f"{counts[Status.NEWER_RIGHT]} newer right, "
            f"{counts[Status.ONLY_LEFT]} only left, "
            f"{counts[Status.ONLY_RIGHT]} only right, "
            f"{counts[Status.TYPE_MISMATCH]} type mismatch"
        )


def main() -> None:
    single_instance.assign_job()

    lock = single_instance.acquire_lock()
    if lock is None:
        # A live instance holds the lock: wait for its readiness signal.
        if single_instance.wait_ready():
            single_instance.send_focus()  # ask it to come to the front
            return
        # Holder never became ready: treat as broken, reap strays, take over.
        single_instance.sweep_strays()
        lock = single_instance.acquire_lock(retries=5)
        if lock is None:
            print("Another instance is running and could not be replaced.")
            return

    ready = single_instance.create_ready_event()  # takeover recreates it

    app = App()
    try:
        single_instance.tag_window(app.winfo_id())
    except Exception:
        pass  # tagging is hardening only
    single_instance.signal_ready(ready)
    single_instance.listen_for_focus(app.focus_self)
    app.mainloop()


if __name__ == "__main__":
    main()
