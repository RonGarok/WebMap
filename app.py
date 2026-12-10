from __future__ import annotations

import json
import queue
import sqlite3
import threading
import tkinter as tk
from pathlib import Path
from tkinter import filedialog, messagebox, ttk

APP_NAME = "WEBMAP / DATABASE CONSOLE"
DB_FILE = Path.home() / ".webmap_console" / "cache.sqlite3"
DATABASES = {
    "WEBMAP": ("webmap.json", "nodes", "Websites index"),
    "WEBMACHINE": ("webmachine.json", "machines", "Infrastructure records"),
    "WEBGAME": ("webgame.json", "servers", "Game servers"),
}
PAGE_SIZE = 150


def connect_db():
    DB_FILE.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(DB_FILE, timeout=30)
    conn.execute("PRAGMA journal_mode=WAL")
    conn.execute("PRAGMA synchronous=NORMAL")
    conn.execute("PRAGMA temp_store=MEMORY")
    conn.execute("""CREATE TABLE IF NOT EXISTS records (
        database_name TEXT NOT NULL,
        record_id TEXT NOT NULL,
        search_text TEXT NOT NULL,
        payload TEXT NOT NULL,
        PRIMARY KEY(database_name, record_id)
    )""")
    conn.execute("CREATE INDEX IF NOT EXISTS idx_records_search ON records(database_name, search_text)")
    conn.execute("""CREATE TABLE IF NOT EXISTS imports (
        database_name TEXT PRIMARY KEY, source_path TEXT NOT NULL,
        source_size INTEGER NOT NULL, source_mtime REAL NOT NULL,
        record_count INTEGER NOT NULL, imported_at TEXT DEFAULT CURRENT_TIMESTAMP
    )""")
    return conn


def record_id(item, index):
    for key in ("url", "id", "ip", "hostname", "name"):
        value = item.get(key)
        if value not in (None, ""):
            return str(value)
    return str(index)


def iter_json_records(path: Path, array_key: str):
    """Stream large arrays with ijson; use stdlib JSON as a portable fallback."""
    try:
        import ijson
        with path.open("rb") as stream:
            yield from ijson.items(stream, f"{array_key}.item")
        return
    except ImportError:
        pass
    with path.open("r", encoding="utf-8") as stream:
        data = json.load(stream)
    records = data.get(array_key, []) if isinstance(data, dict) else []
    yield from records


def import_database(name: str, path: Path, array_key: str, progress, force=False):
    stat = path.stat()
    conn = connect_db()
    try:
        cached = conn.execute(
            "SELECT source_path, source_size, source_mtime, record_count FROM imports WHERE database_name=?",
            (name,),
        ).fetchone()
        if not force and cached and cached[:3] == (str(path.resolve()), stat.st_size, stat.st_mtime):
            return cached[3], True

        conn.execute("DELETE FROM records WHERE database_name=?", (name,))
        batch = []
        count = 0
        for item in iter_json_records(path, array_key):
            if not isinstance(item, dict):
                continue
            rid = record_id(item, count)
            payload = json.dumps(item, ensure_ascii=False, separators=(",", ":"))
            search = " ".join(str(v) for v in item.values() if isinstance(v, (str, int, float))).lower()
            batch.append((name, rid, search, payload))
            count += 1
            if len(batch) >= 1000:
                conn.executemany("INSERT OR REPLACE INTO records VALUES (?,?,?,?)", batch)
                conn.commit()
                batch.clear()
                progress(count)
        if batch:
            conn.executemany("INSERT OR REPLACE INTO records VALUES (?,?,?,?)", batch)
        conn.execute(
            "INSERT OR REPLACE INTO imports(database_name,source_path,source_size,source_mtime,record_count) VALUES (?,?,?,?,?)",
            (name, str(path.resolve()), stat.st_size, stat.st_mtime, count),
        )
        conn.commit()
        return count, False
    finally:
        conn.close()


class WebMapConsole(tk.Tk):
    def __init__(self):
        super().__init__()
        self.title(APP_NAME)
        self.geometry("1420x880")
        self.minsize(1080, 680)
        self.configure(bg="#f3f5f7")
        self.data_dir = Path.cwd()
        self.data_files = {name: self.data_dir / config[0] for name, config in DATABASES.items()}
        self.mode = "WEBMAP"
        self.page = 0
        self.total = 0
        self.events = queue.Queue()
        self.loading = False
        self._style()
        self._build()
        self.after(100, self._poll_events)
        self._refresh()

    def _style(self):
        style = ttk.Style(self)
        style.theme_use("clam")
        style.configure(".", font=("Segoe UI", 10), background="#ffffff", foreground="#202832")
        style.configure("TFrame", background="#f3f5f7")
        style.configure("Panel.TFrame", background="#ffffff")
        style.configure("TLabel", background="#f3f5f7", foreground="#202832")
        style.configure("Muted.TLabel", foreground="#65717d")
        style.configure("Title.TLabel", font=("Segoe UI Semibold", 18), foreground="#f3f7fc")
        style.configure("Metric.TLabel", font=("Segoe UI Semibold", 20), foreground="#356b8c")
        style.configure("TButton", padding=(12, 8), background="#e3e8ed", foreground="#202832", borderwidth=0)
        style.map("TButton", background=[("active", "#d2dce5")])
        style.configure("Treeview", background="#ffffff", fieldbackground="#ffffff", foreground="#202832", rowheight=29, borderwidth=0)
        style.configure("Treeview.Heading", background="#e3e8ed", foreground="#9fb4ca", font=("Segoe UI Semibold", 9), padding=8)
        style.map("Treeview", background=[("selected", "#d5e4ee")], foreground=[("selected", "#ffffff")])
        style.configure("TEntry", fieldbackground="#101a27", foreground="#ffffff", insertcolor="#ffffff", padding=8)
        style.configure("TNotebook", background="#f3f5f7", borderwidth=0)
        style.configure("TNotebook.Tab", background="#142131", foreground="#9eb0c4", padding=(18, 11))
        style.map("TNotebook.Tab", background=[("selected", "#1a3545")], foreground=[("selected", "#356b8c")])

    def _build(self):
        top = tk.Frame(self, bg="#f3f5f7")
        top.pack(fill="x", padx=24, pady=(20, 12))
        tk.Label(top, text="WEBMAP", bg="#f3f5f7", fg="#356b8c", font=("Segoe UI Semibold", 11)).pack(anchor="w")
        ttk.Label(top, text="Database Console", style="Title.TLabel").pack(anchor="w", pady=(3, 0))
        ttk.Label(top, text="Three fichiers JSON · recherche · inspection des données", style="Muted.TLabel").pack(anchor="w", pady=(3, 0))

        self.mode_bar = tk.Frame(self, bg="#f3f5f7")
        self.mode_bar.pack(fill="x", padx=24, pady=8)
        self.mode_buttons = {}
        for name, (_, _, subtitle) in DATABASES.items():
            btn = tk.Button(self.mode_bar, text=f"{name}   /   {subtitle}", command=lambda n=name: self._select_mode(n),
                            bg="#e3e8ed", fg="#cbd8e6", activebackground="#1a4655", activeforeground="white",
                            relief="flat", padx=18, pady=12, font=("Segoe UI Semibold", 9), cursor="hand2")
            btn.pack(side="left", padx=(0, 8))
            self.mode_buttons[name] = btn

        metrics = ttk.Frame(self, style="Panel.TFrame")
        metrics.pack(fill="x", padx=24, pady=(8, 14))
        self.metric_mode = self._metric(metrics, "ACTIVE DATASET", "WEBMAP")
        self.metric_count = self._metric(metrics, "RECORDS", "—")
        self.metric_file = self._metric(metrics, "SOURCE FILE", "Not selected")
        self.metric_cache = self._metric(metrics, "CACHE", "SQLite / WAL")

        toolbar = ttk.Frame(self)
        toolbar.pack(fill="x", padx=24, pady=(0, 10))
        self.search_var = tk.StringVar()
        search = ttk.Entry(toolbar, textvariable=self.search_var)
        search.pack(side="left", fill="x", expand=True)
        search.insert(0, "Search URL, host, IP, game, service…")
        search.bind("<Return>", lambda _e: self._search())
        ttk.Button(toolbar, text="Search", command=self._search).pack(side="left", padx=8)
        ttk.Button(toolbar, text="Choose JSON file", command=self._choose_json).pack(side="left")
        ttk.Button(toolbar, text="Rebuild cache", command=lambda: self._refresh(force=True)).pack(side="left", padx=(8, 0))
        ttk.Button(toolbar, text="Open graph explorer", command=self._open_graph).pack(side="left", padx=(8, 0))

        body = ttk.Frame(self)
        body.pack(fill="both", expand=True, padx=24, pady=(0, 12))
        left = ttk.Frame(body, style="Panel.TFrame")
        left.pack(side="left", fill="both", expand=True)
        right = ttk.Frame(body, style="Panel.TFrame", width=340)
        right.pack(side="right", fill="y", padx=(12, 0))
        right.pack_propagate(False)

        columns = ("id", "type", "status", "meta")
        self.table = ttk.Treeview(left, columns=columns, show="headings", selectmode="browse")
        for col, title, width in [
            ("id", "IDENTIFIER", 440), ("type", "TYPE / GAME", 150),
            ("status", "STATUS", 100), ("meta", "DETAIL", 300)
        ]:
            self.table.heading(col, text=title)
            self.table.column(col, width=width, anchor="w")
        yscroll = ttk.Scrollbar(left, orient="vertical", command=self.table.yview)
        xscroll = ttk.Scrollbar(left, orient="horizontal", command=self.table.xview)
        self.table.configure(yscrollcommand=yscroll.set, xscrollcommand=xscroll.set)
        self.table.pack(side="top", fill="both", expand=True, padx=10, pady=(10, 0))
        xscroll.pack(side="bottom", fill="x", padx=10, pady=(0, 10))
        yscroll.place(relx=1.0, rely=0.01, relheight=0.94, anchor="ne")
        self.table.bind("<<TreeviewSelect>>", self._show_details)

        ttk.Label(right, text="RECORD INSPECTOR", style="Muted.TLabel").pack(anchor="w", padx=16, pady=(18, 8))
        self.details = tk.Text(right, bg="#f7f9fa", fg="#202832", insertbackground="white", relief="flat",
                               wrap="word", padx=14, pady=14, font=("Cascadia Code", 9))
        self.details.pack(fill="both", expand=True, padx=12, pady=(0, 12))
        self.details.insert("1.0", "Select a record to inspect its complete JSON payload.")
        self.details.configure(state="disabled")

        bottom = ttk.Frame(self)
        bottom.pack(fill="x", padx=24, pady=(0, 18))
        self.status_var = tk.StringVar(value="Ready")
        ttk.Label(bottom, textvariable=self.status_var, style="Muted.TLabel").pack(side="left")
        self.page_var = tk.StringVar(value="Page 1")
        ttk.Label(bottom, textvariable=self.page_var, style="Muted.TLabel").pack(side="right")
        ttk.Button(bottom, text="Next →", command=self._next_page).pack(side="right", padx=(8, 0))
        ttk.Button(bottom, text="← Previous", command=self._prev_page).pack(side="right")

    def _metric(self, parent, label, value):
        box = tk.Frame(parent, bg="#ffffff")
        box.pack(side="left", fill="x", expand=True, padx=18, pady=15)
        tk.Label(box, text=label, bg="#ffffff", fg="#65717d", font=("Segoe UI Semibold", 8)).pack(anchor="w")
        value_label = tk.Label(box, text=value, bg="#ffffff", fg="#356b8c", font=("Segoe UI Semibold", 17))
        value_label.pack(anchor="w", pady=(4, 0))
        return value_label

    def _open_graph(self):
        try:
            from graph_view import GraphWindow
            GraphWindow(self, self.data_files)
        except Exception as exc:
            messagebox.showerror("Graph explorer", str(exc))

    def _select_mode(self, name):
        self.mode = name
        self.page = 0
        self.search_var.set("")
        self._refresh()

    def _choose_json(self):
        filename = DATABASES[self.mode][0]
        chosen = filedialog.askopenfilename(
            initialdir=self.data_files[self.mode].parent,
            title=f"Select {self.mode} JSON file",
            filetypes=[("JSON files", "*.json"), ("All files", "*.*")]
        )
        if chosen:
            self.data_files[self.mode] = Path(chosen)
            self.data_dir = Path(chosen).parent
            self.page = 0
            self._refresh(force=True)

    def _refresh(self, force=False):
        if self.loading:
            return
        self.loading = True
        self.status_var.set("Indexing dataset in background…")
        for name, btn in self.mode_buttons.items():
            btn.configure(bg="#174354" if name == self.mode else "#e3e8ed",
                          fg="#356b8c" if name == self.mode else "#cbd8e6")
        selected_mode = self.mode
        filename, array_key, _ = DATABASES[selected_mode]
        path = self.data_files[selected_mode]
        if not path.exists():
            self.loading = False
            self.metric_mode.configure(text=self.mode)
            self.metric_count.configure(text="Missing")
            self.metric_file.configure(text=filename)
            self.status_var.set(f"{filename} not found in {self.data_dir}")
            self._clear_table()
            return

        def worker():
            try:
                count, cached = import_database(selected_mode, path, array_key, lambda n: self.events.put(("progress", n)), force=force)
                self.events.put(("loaded", selected_mode, count, cached, str(path)))
            except Exception as exc:
                self.events.put(("error", str(exc)))
        threading.Thread(target=worker, daemon=True).start()

    def _poll_events(self):
        try:
            while True:
                event = self.events.get_nowait()
                if event[0] == "progress":
                    self.status_var.set(f"Importing records… {event[1]:,}")
                elif event[0] == "loaded":
                    _, loaded_mode, count, cached, path = event
                    self.loading = False
                    if loaded_mode != self.mode:
                        self._refresh()
                        continue
                    self.total = count
                    self.metric_mode.configure(text=self.mode)
                    self.metric_count.configure(text=f"{count:,}")
                    self.metric_file.configure(text=Path(path).name)
                    self.status_var.set("Cache already current" if cached else "Dataset indexed successfully")
                    self._load_page()
                elif event[0] == "error":
                    self.loading = False
                    self.status_var.set("Import failed")
                    messagebox.showerror("Database import", event[1])
        except queue.Empty:
            pass
        self.after(100, self._poll_events)

    def _query(self):
        term = self.search_var.get().strip().lower()
        if term.startswith("Search URL"):
            term = ""
        return term

    def _search(self):
        self.page = 0
        self._load_page()

    def _load_page(self):
        self._clear_table()
        term = self._query()
        offset = self.page * PAGE_SIZE
        conn = connect_db()
        try:
            if term:
                pattern = f"%{term}%"
                rows = conn.execute(
                    "SELECT record_id,payload FROM records WHERE database_name=? AND search_text LIKE ? ORDER BY record_id LIMIT ? OFFSET ?",
                    (self.mode, pattern, PAGE_SIZE, offset),
                ).fetchall()
                total = conn.execute(
                    "SELECT COUNT(*) FROM records WHERE database_name=? AND search_text LIKE ?",
                    (self.mode, pattern),
                ).fetchone()[0]
            else:
                rows = conn.execute(
                    "SELECT record_id,payload FROM records WHERE database_name=? ORDER BY record_id LIMIT ? OFFSET ?",
                    (self.mode, PAGE_SIZE, offset),
                ).fetchall()
                total = conn.execute("SELECT COUNT(*) FROM records WHERE database_name=?", (self.mode,)).fetchone()[0]
        finally:
            conn.close()
        self.total = total
        for rid, payload in rows:
            item = json.loads(payload)
            kind = item.get("type_machine") or item.get("game") or item.get("type") or item.get("os") or "—"
            status = item.get("status", item.get("state", "—"))
            meta = item.get("hostname") or item.get("name") or item.get("country") or item.get("asn") or ""
            self.table.insert("", "end", values=(rid, kind, status, meta), tags=(payload,))
        pages = max(1, (total + PAGE_SIZE - 1) // PAGE_SIZE)
        self.page_var.set(f"Page {self.page + 1} / {pages}  ·  {total:,} results")

    def _clear_table(self):
        for row in self.table.get_children():
            self.table.delete(row)

    def _show_details(self, _event=None):
        selected = self.table.selection()
        if not selected:
            return
        payload = self.table.item(selected[0], "tags")[0]
        pretty = json.dumps(json.loads(payload), ensure_ascii=False, indent=2)
        self.details.configure(state="normal")
        self.details.delete("1.0", "end")
        self.details.insert("1.0", pretty)
        self.details.configure(state="disabled")

    def _next_page(self):
        if (self.page + 1) * PAGE_SIZE < self.total:
            self.page += 1
            self._load_page()

    def _prev_page(self):
        if self.page > 0:
            self.page -= 1
            self._load_page()


if __name__ == "__main__":
    WebMapConsole().mainloop()
