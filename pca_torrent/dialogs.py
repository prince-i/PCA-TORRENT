from __future__ import annotations

import tkinter as tk
from pathlib import Path
from tkinter import filedialog, messagebox, simpledialog, ttk
from typing import TYPE_CHECKING

from pca_torrent import APP_NAME, APP_VERSION
from pca_torrent.security import format_safe_error

if TYPE_CHECKING:
    from pca_torrent.engine import TorrentEngine


def _hidden_root() -> tk.Tk:
    root = tk.Tk()
    root.withdraw()
    root.attributes("-topmost", True)
    return root


def pick_torrent_file(initial_dir: str | None = None) -> str | None:
    root = _hidden_root()
    try:
        selected = filedialog.askopenfilename(
            parent=root,
            title=f"{APP_NAME} - Select Torrent File",
            initialdir=initial_dir or str(Path.home()),
            filetypes=[("BitTorrent Files", "*.torrent"), ("All Files", "*.*")],
        )
        return selected or None
    finally:
        root.destroy()


def pick_directory(initial_dir: str | None = None, title: str = "Select Download Folder") -> str | None:
    root = _hidden_root()
    try:
        selected = filedialog.askdirectory(
            parent=root,
            title=f"{APP_NAME} - {title}",
            initialdir=initial_dir or str(Path.home()),
            mustexist=False,
        )
        return selected or None
    finally:
        root.destroy()


def pick_blocklist_file(initial_dir: str | None = None) -> str | None:
    root = _hidden_root()
    try:
        selected = filedialog.askopenfilename(
            parent=root,
            title=f"{APP_NAME} - Select IP Blocklist",
            initialdir=initial_dir or str(Path.home()),
            filetypes=[("Blocklist Files", "*.p2p *.txt *.dat"), ("All Files", "*.*")],
        )
        return selected or None
    finally:
        root.destroy()


def show_error_dialog(title: str, message: str) -> None:
    root = _hidden_root()
    try:
        messagebox.showerror(title, message, parent=root)
    finally:
        root.destroy()


def _format_bytes(num_bytes: int) -> str:
    value = float(max(0, num_bytes))
    for unit in ("B", "KB", "MB", "GB", "TB"):
        if value < 1024.0 or unit == "TB":
            return f"{value:.1f} {unit}" if unit != "B" else f"{int(value)} B"
        value /= 1024.0
    return "0 B"


def _format_speed(bps: int) -> str:
    return f"{_format_bytes(bps)}/s"


class TkinterFallbackApp:
    def __init__(self, engine: "TorrentEngine") -> None:
        self.engine = engine
        self.root = tk.Tk()
        self.root.title(f"{APP_NAME} {APP_VERSION} (Tkinter Fallback)")
        win_w, win_h = 1100, 680
        screen_w = self.root.winfo_screenwidth()
        screen_h = self.root.winfo_screenheight()
        pos_x = max(0, int((screen_w - win_w) / 2))
        pos_y = max(0, int((screen_h - win_h) / 2))
        self.root.geometry(f"{win_w}x{win_h}+{pos_x}+{pos_y}")
        self.root.minsize(780, 480)
        if self.engine.paths.icon_file.exists():
            try:
                self.root.iconbitmap(default=str(self.engine.paths.icon_file))
            except tk.TclError:
                pass
        try:
            self.root.state("zoomed")
        except tk.TclError:
            pass
        self.root.configure(bg="#12161c")
        self.root.protocol("WM_DELETE_WINDOW", self._on_close)

        self._configure_styles()
        self._build_layout()
        self._refresh_loop()

    def _configure_styles(self) -> None:
        style = ttk.Style(self.root)
        try:
            style.theme_use("clam")
        except tk.TclError:
            pass
        style.configure("TFrame", background="#12161c")
        style.configure("Toolbar.TFrame", background="#1a2028")
        style.configure(
            "TButton",
            background="#1976d2",
            foreground="#ffffff",
            borderwidth=0,
            padding=(12, 6),
            font=("Segoe UI", 9, "bold"),
        )
        style.map("TButton", background=[("active", "#1565c0")])
        style.configure(
            "Treeview",
            background="#181d24",
            foreground="#e2e8f0",
            fieldbackground="#181d24",
            rowheight=28,
            font=("Segoe UI", 9),
        )
        style.configure(
            "Treeview.Heading",
            background="#1e252e",
            foreground="#cbd5e1",
            font=("Segoe UI", 9, "bold"),
        )

    def _build_layout(self) -> None:
        toolbar = ttk.Frame(self.root, style="Toolbar.TFrame", padding=8)
        toolbar.pack(fill=tk.X)

        ttk.Button(toolbar, text="Add Torrent", command=self._add_torrent).pack(side=tk.LEFT, padx=(0, 6))
        ttk.Button(toolbar, text="Add Magnet", command=self._add_magnet).pack(side=tk.LEFT, padx=(0, 6))
        ttk.Button(toolbar, text="Resume", command=self._resume_selected).pack(side=tk.LEFT, padx=(0, 6))
        ttk.Button(toolbar, text="Pause", command=self._pause_selected).pack(side=tk.LEFT, padx=(0, 6))
        ttk.Button(toolbar, text="Remove", command=self._remove_selected).pack(side=tk.LEFT, padx=(0, 6))

        columns = ("name", "size", "progress", "status", "down", "up", "seeds")
        self.tree = ttk.Treeview(self.root, columns=columns, show="headings", selectmode="browse")
        headings = {
            "name": ("Name", 320),
            "size": ("Size", 90),
            "progress": ("Progress", 90),
            "status": ("Status", 110),
            "down": ("Down", 100),
            "up": ("Up", 100),
            "seeds": ("Seeds / Peers", 110),
        }
        for col, (label, width) in headings.items():
            self.tree.heading(col, text=label)
            self.tree.column(col, width=width, anchor=tk.W if col == "name" else tk.CENTER)
        self.tree.pack(fill=tk.BOTH, expand=True, padx=8, pady=8)

        self.status_var = tk.StringVar(value="Ready")
        status_bar = tk.Label(
            self.root,
            textvariable=self.status_var,
            bg="#1a2028",
            fg="#94a3b8",
            anchor=tk.W,
            padx=10,
            pady=6,
            font=("Segoe UI", 9),
        )
        status_bar.pack(fill=tk.X, side=tk.BOTTOM)

    def _selected_hash(self) -> str | None:
        selection = self.tree.selection()
        return selection[0] if selection else None

    def _add_torrent(self) -> None:
        path = pick_torrent_file()
        if not path:
            return
        try:
            self.engine.add_torrent_file(path)
        except Exception as exc:
            messagebox.showerror(APP_NAME, format_safe_error(exc), parent=self.root)

    def _add_magnet(self) -> None:
        uri = simpledialog.askstring(APP_NAME, "Paste Magnet URI:", parent=self.root)
        if not uri:
            return
        try:
            self.engine.add_magnet(uri)
        except Exception as exc:
            messagebox.showerror(APP_NAME, format_safe_error(exc), parent=self.root)

    def _resume_selected(self) -> None:
        ih = self._selected_hash()
        if ih:
            try:
                self.engine.resume(ih)
            except Exception as exc:
                messagebox.showerror(APP_NAME, format_safe_error(exc), parent=self.root)

    def _pause_selected(self) -> None:
        ih = self._selected_hash()
        if ih:
            try:
                self.engine.pause(ih)
            except Exception as exc:
                messagebox.showerror(APP_NAME, format_safe_error(exc), parent=self.root)

    def _remove_selected(self) -> None:
        ih = self._selected_hash()
        if not ih:
            return
        delete_files = messagebox.askyesnocancel(
            APP_NAME,
            "Delete downloaded files from disk as well? (No = remove from list only)",
            parent=self.root,
        )
        if delete_files is None:
            return
        try:
            self.engine.remove(ih, delete_files=delete_files)
        except Exception as exc:
            messagebox.showerror(APP_NAME, format_safe_error(exc), parent=self.root)

    def _refresh_loop(self) -> None:
        try:
            snap = self.engine.get_snapshot()
            selected = self._selected_hash()
            existing = set(self.tree.get_children())
            seen: set[str] = set()

            for item in snap["torrents"]:
                ih = item["info_hash"]
                seen.add(ih)
                values = (
                    item["name"],
                    _format_bytes(item["size"]),
                    f"{item['progress']:.1f}%",
                    item["state"],
                    _format_speed(item["down_rate"]),
                    _format_speed(item["up_rate"]),
                    f"{item['num_seeds']} / {item['num_peers']}",
                )
                if ih in existing:
                    self.tree.item(ih, values=values)
                else:
                    self.tree.insert("", tk.END, iid=ih, values=values)

            for stale in existing - seen:
                self.tree.delete(stale)

            if selected and selected in seen:
                self.tree.selection_set(selected)

            g = snap["global"]
            self.status_var.set(
                f"DHT: {g['dht_nodes']}  |  Down: {_format_speed(g['down_rate'])}  |  "
                f"Up: {_format_speed(g['up_rate'])}  |  Free: {_format_bytes(g['disk_free_bytes'])}"
            )
        except Exception:
            pass
        self.root.after(1000, self._refresh_loop)

    def _on_close(self) -> None:
        self.engine.shutdown()
        self.root.destroy()

    def run(self) -> None:
        self.root.mainloop()
