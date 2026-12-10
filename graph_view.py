from __future__ import annotations

import json
import math
import queue
import threading
import tkinter as tk
from pathlib import Path
from tkinter import filedialog, messagebox

# Deliberate display limits keep Canvas responsive on large datasets.
MAX_NODES = 300
MAX_EDGES = 5000
BG = "#f3f5f7"
PANEL = "#ffffff"
TEXT = "#202832"
MUTED = "#65717d"
LINE = "#aab5bf"
ACCENT = "#356b8c"

DATASETS = {
    "WEBMAP": ("webmap.json", "nodes", "edges"),
    "WEBMACHINE": ("webmachine.json", "machines", "edges"),
    "WEBGAME": ("webgame.json", "servers", "edges"),
}


def iter_json_items(path: Path, prefix: str):
    """Stream a top-level JSON array; fallback for installations without ijson."""
    try:
        import ijson
    except ImportError:
        ijson = None

    if ijson is not None:
        with path.open("rb") as stream:
            yield from ijson.items(stream, f"{prefix}.item")
        return

    with path.open("r", encoding="utf-8-sig") as stream:
        data = json.load(stream)
    values = data.get(prefix, []) if isinstance(data, dict) else []
    if isinstance(values, list):
        yield from values


def node_key(item, index):
    for field in ("url", "id", "ip", "hostname", "name"):
        value = item.get(field)
        if value not in (None, ""):
            return str(value)
    return f"record-{index}"


def edge_pair(edge):
    if isinstance(edge, (list, tuple)) and len(edge) >= 2:
        return str(edge[0]), str(edge[1])
    if isinstance(edge, dict):
        source = edge.get("source", edge.get("from", edge.get("src")))
        target = edge.get("target", edge.get("to", edge.get("dst")))
        if source is not None and target is not None:
            return str(source), str(target)
    return None


class GraphWindow(tk.Toplevel):
    """Read-only graph viewer. Only edges present in the selected JSON are drawn."""

    def __init__(self, parent, data_dir: Path):
        super().__init__(parent)
        self.title("WebMap - Graph Explorer")
        self.geometry("1280x820")
        self.minsize(850, 560)
        self.configure(bg=BG)

        if isinstance(data_dir, dict):
            self.paths = {name: Path(data_dir[name]) for name in DATASETS if name in data_dir}
            self.data_dir = next(iter(self.paths.values())).parent if self.paths else Path.cwd()
        else:
            self.data_dir = Path(data_dir)
            self.paths = {name: self.data_dir / config[0] for name, config in DATASETS.items()}
        self.mode = "WEBMAP"
        self.nodes = []
        self.edges = []
        self.positions = {}
        self.scale = 1.0
        self.offset = [0.0, 0.0]
        self.drag_origin = None
        self.selected = None
        self.events = queue.Queue()
        self.generation = 0
        self.loading = False

        self._build()
        self.load_mode("WEBMAP")
        self.after(100, self._poll_events)

    def _build(self):
        header = tk.Frame(self, bg=BG)
        header.pack(fill="x", padx=18, pady=(16, 10))
        tk.Label(header, text="Graph Explorer", bg=BG, fg=TEXT,
                 font=("Segoe UI", 18, "bold")).pack(side="left")
        tk.Label(header, text="Visualisation des relations présentes dans le JSON",
                 bg=BG, fg=MUTED, font=("Segoe UI", 9)).pack(side="right")

        toolbar = tk.Frame(self, bg=BG)
        toolbar.pack(fill="x", padx=18, pady=(0, 10))
        self.mode_buttons = {}
        for name in DATASETS:
            button = tk.Button(toolbar, text=name, command=lambda n=name: self.load_mode(n),
                               bg="#e3e8ed", fg=TEXT, activebackground="#d2dce5",
                               relief="flat", padx=14, pady=8, cursor="hand2")
            button.pack(side="left", padx=(0, 6))
            self.mode_buttons[name] = button
        tk.Button(toolbar, text="Choisir un fichier JSON…", command=self._choose_json,
                  bg="#dce7ef", fg=TEXT, relief="flat", padx=12, pady=8).pack(side="right")
        tk.Button(toolbar, text="Recentrer", command=self.reset_view,
                  bg="#e3e8ed", fg=TEXT, relief="flat", padx=12, pady=8).pack(side="right", padx=6)

        self.file_label = tk.Label(self, text="", bg=BG, fg=MUTED,
                                   font=("Segoe UI", 9), anchor="w")
        self.file_label.pack(fill="x", padx=20, pady=(0, 6))

        content = tk.Frame(self, bg=BG)
        content.pack(fill="both", expand=True, padx=18, pady=(0, 12))
        graph_panel = tk.Frame(content, bg=PANEL, highlightbackground="#dce2e7",
                               highlightthickness=1)
        graph_panel.pack(side="left", fill="both", expand=True)
        side = tk.Frame(content, bg=PANEL, width=285, highlightbackground="#dce2e7",
                        highlightthickness=1)
        side.pack(side="right", fill="y", padx=(10, 0))
        side.pack_propagate(False)

        self.canvas = tk.Canvas(graph_panel, bg=PANEL, highlightthickness=0)
        self.canvas.pack(fill="both", expand=True, padx=1, pady=1)
        self.canvas.bind("<Configure>", lambda _e: self.draw())
        self.canvas.bind("<Button-1>", self._click)
        self.canvas.bind("<B1-Motion>", self._drag)
        self.canvas.bind("<ButtonRelease-1>", self._release)
        self.canvas.bind("<MouseWheel>", self._zoom)
        self.canvas.bind("<Button-4>", lambda e: self._zoom_at(1.12, e.x, e.y))
        self.canvas.bind("<Button-5>", lambda e: self._zoom_at(0.89, e.x, e.y))

        tk.Label(side, text="DÉTAILS DU NŒUD", bg=PANEL, fg=TEXT,
                 font=("Segoe UI", 10, "bold")).pack(anchor="w", padx=14, pady=(14, 8))
        self.info = tk.Text(side, bg="#f7f9fa", fg=TEXT, relief="flat",
                            wrap="word", padx=10, pady=10, font=("Consolas", 9))
        self.info.pack(fill="both", expand=True, padx=10, pady=(0, 10))
        self.info.insert("1.0", "Clique sur un nœud pour afficher ses données.")
        self.info.configure(state="disabled")

        footer = tk.Frame(self, bg=BG)
        footer.pack(fill="x", padx=20, pady=(0, 12))
        self.status = tk.StringVar(value="Prêt")
        tk.Label(footer, textvariable=self.status, bg=BG, fg=MUTED,
                 font=("Segoe UI", 9)).pack(side="left")

    def _choose_json(self):
        path = filedialog.askopenfilename(
            parent=self, title="Sélectionner le fichier JSON",
            initialdir=self.data_dir,
            filetypes=[("Fichiers JSON", "*.json"), ("Tous les fichiers", "*.*")]
        )
        if path:
            self.paths[self.mode] = Path(path)
            self.load_mode(self.mode)

    def load_mode(self, mode):
        self.mode = mode
        for name, button in self.mode_buttons.items():
            button.configure(bg="#d5e4ee" if name == mode else "#e3e8ed")
        self.generation += 1
        generation = self.generation
        self.loading = True
        self.nodes, self.edges, self.positions = [], [], {}
        self.selected = None
        filename, node_array, edge_array = DATASETS[mode]
        path = self.paths[mode]
        self.file_label.configure(text=f"{mode}  |  {path}")
        self.status.set("Chargement du JSON en arrière-plan…")
        self._draw_loading()

        def worker():
            try:
                nodes = []
                key_to_node = {}
                for index, item in enumerate(iter_json_items(path, node_array)):
                    if index and index % 2000 == 0:
                        self.events.put(("progress", generation, f"Lecture des nœuds : {index:,}"))
                    if not isinstance(item, dict):
                        continue
                    key = node_key(item, index)
                    if key in key_to_node:
                        continue
                    key_to_node[key] = dict(item)
                    nodes.append(dict(item, _graph_key=key))
                    if len(nodes) >= MAX_NODES:
                        break

                allowed = set(key_to_node)
                edges = []
                seen = set()
                try:
                    for edge_index, raw_edge in enumerate(iter_json_items(path, edge_array)):
                        if edge_index and edge_index % 5000 == 0:
                            self.events.put(("progress", generation, f"Lecture des connexions : {edge_index:,}"))
                        pair = edge_pair(raw_edge)
                        if not pair:
                            continue
                        source, target = pair
                        if source not in allowed or target not in allowed or source == target:
                            continue
                        edge = (source, target)
                        normalized = tuple(sorted(edge))
                        if normalized in seen:
                            continue
                        seen.add(normalized)
                        edges.append(edge)
                        if len(edges) >= MAX_EDGES:
                            break
                except (KeyError, TypeError):
                    # Some datasets have no edge array. Do not fabricate relationships.
                    edges = []

                self.events.put(("loaded", generation, nodes, edges, None))
            except Exception as exc:
                self.events.put(("loaded", generation, [], [], str(exc)))

        threading.Thread(target=worker, daemon=True, name="webmap-json-loader").start()

    def _poll_events(self):
        try:
            while True:
                event = self.events.get_nowait()
                if event[0] == "progress":
                    _, generation, message = event
                    if generation == self.generation:
                        self.status.set(message)
                    continue
                if event[0] != "loaded":
                    continue
                _, generation, nodes, edges, error = event
                if generation != self.generation:
                    continue
                self.loading = False
                if error:
                    self.status.set("Échec du chargement")
                    messagebox.showerror("Lecture JSON", error, parent=self)
                    continue
                self.nodes, self.edges = nodes, edges
                self._layout()
                self.draw()
                self.status.set(
                    f"{len(nodes):,} nœuds affichés · {len(edges):,} connexions réelles "
                    f"· limites : {MAX_NODES} nœuds / {MAX_EDGES} liens"
                )
        except queue.Empty:
            pass
        if self.winfo_exists():
            self.after(100, self._poll_events)

    def _draw_loading(self):
        self.canvas.delete("all")
        width = max(300, self.canvas.winfo_width())
        height = max(200, self.canvas.winfo_height())
        self.canvas.create_text(width / 2, height / 2,
                                text="Chargement des données…\nL’interface reste disponible.",
                                fill=MUTED, font=("Segoe UI", 12), justify="center")

    def _layout(self):
        self.positions = {}
        if not self.nodes:
            return
        width = max(self.canvas.winfo_width(), 500)
        height = max(self.canvas.winfo_height(), 400)
        cx, cy = width / 2, height / 2
        # A simple circular initial layout: no artificial central node or hub.
        radius = max(100, min(width, height) * 0.38)
        count = len(self.nodes)
        for index, node in enumerate(self.nodes):
            angle = 2 * math.pi * index / max(1, count) - math.pi / 2
            key = node["_graph_key"]
            self.positions[key] = (
                cx + math.cos(angle) * radius,
                cy + math.sin(angle) * radius,
            )

    def _screen(self, point):
        return point[0] * self.scale + self.offset[0], point[1] * self.scale + self.offset[1]

    def draw(self):
        if not hasattr(self, "canvas") or self.loading:
            return
        if not self.positions and self.nodes:
            self._layout()
        self.canvas.delete("all")
        # Draw edges first so nodes remain clickable and visible.
        for source, target in self.edges:
            if source not in self.positions or target not in self.positions:
                continue
            x1, y1 = self._screen(self.positions[source])
            x2, y2 = self._screen(self.positions[target])
            self.canvas.create_line(x1, y1, x2, y2, fill=LINE, width=1.2)
        for node in self.nodes:
            key = node["_graph_key"]
            x, y = self._screen(self.positions[key])
            selected = key == self.selected
            color = ACCENT if selected else "#527f68"
            radius = 7 if selected else 5
            self.canvas.create_oval(x-radius, y-radius, x+radius, y+radius,
                                    fill=color, outline=color)
            label = (node.get("url") or node.get("hostname") or node.get("ip")
                     or node.get("name") or node.get("id") or key)
            label = str(label).replace("https://", "").replace("http://", "")
            if len(label) > 28:
                label = label[:25] + "..."
            self.canvas.create_text(x + 9, y - 8, text=label, anchor="w",
                                    fill=TEXT, font=("Segoe UI", 8))
        if not self.nodes:
            self.canvas.create_text(max(250, self.canvas.winfo_width()/2),
                                    max(180, self.canvas.winfo_height()/2),
                                    text="Aucun nœud à afficher dans ce fichier.",
                                    fill=MUTED, font=("Segoe UI", 11))

    def reset_view(self):
        self.scale = 1.0
        self.offset = [0.0, 0.0]
        self._layout()
        self.draw()

    def _click(self, event):
        hit, distance = None, 16
        for node in self.nodes:
            key = node["_graph_key"]
            x, y = self._screen(self.positions[key])
            current = math.hypot(event.x - x, event.y - y)
            if current < distance:
                hit, distance = node, current
        if hit:
            self.selected = hit["_graph_key"]
            self._show_info(hit)
            self.draw()
        else:
            self.drag_origin = (event.x, event.y, self.offset[0], self.offset[1])

    def _drag(self, event):
        if self.drag_origin:
            x, y, ox, oy = self.drag_origin
            self.offset = [ox + event.x - x, oy + event.y - y]
            self.draw()

    def _release(self, _event):
        self.drag_origin = None

    def _zoom(self, event):
        self._zoom_at(1.12 if event.delta > 0 else 0.89, event.x, event.y)

    def _zoom_at(self, factor, x, y):
        old = self.scale
        self.scale = max(0.25, min(4.0, self.scale * factor))
        ratio = self.scale / old
        self.offset = [x - (x - self.offset[0]) * ratio,
                       y - (y - self.offset[1]) * ratio]
        self.draw()

    def _show_info(self, node):
        payload = {key: value for key, value in node.items() if key != "_graph_key"}
        pretty = json.dumps(payload, ensure_ascii=False, indent=2)
        self.info.configure(state="normal")
        self.info.delete("1.0", "end")
        self.info.insert("1.0", pretty)
        self.info.configure(state="disabled")
