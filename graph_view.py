from __future__ import annotations

import json
import math
import tkinter as tk
from pathlib import Path
from tkinter import ttk

MAX_NODES = 240
BG = "#080d14"
PANEL = "#101a27"
CYAN = "#62d9e8"
MUTED = "#8292a8"
TEXT = "#e5edf6"


def _records(path: Path, key: str):
    try:
        import ijson
        with path.open("rb") as stream:
            yield from ijson.items(stream, f"{key}.item")
    except ImportError:
        with path.open("r", encoding="utf-8") as stream:
            data = json.load(stream)
        value = data.get(key, []) if isinstance(data, dict) else []
        yield from value


def _central(path: Path):
    try:
        import ijson
        with path.open("rb") as stream:
            for item in ijson.items(stream, "central"):
                return item
    except (ImportError, StopIteration):
        pass
    return {"id": "webmap", "name": "WebMap Central", "x": 0, "y": 0}


class GraphWindow(tk.Toplevel):
    """Read-only graph explorer for WebMap datasets."""

    MODES = (
        ("WEBMAP CENTRAL", "central"),
        ("WEBMAP LINKS", "links"),
        ("WEBMACHINE", "machines"),
    )

    def __init__(self, parent, data_dir: Path):
        super().__init__(parent)
        self.title("WEBMAP / GRAPH EXPLORER")
        self.geometry("1320x850")
        self.minsize(900, 600)
        self.configure(bg=BG)
        self.data_dir = Path(data_dir)
        self.nodes = []
        self.edges = []
        self.positions = {}
        self.scale = 1.0
        self.offset = [0.0, 0.0]
        self.drag_origin = None
        self.selected = None
        self.mode = "central"
        self._build()
        self.load_mode("central")

    def _build(self):
        header = tk.Frame(self, bg=BG)
        header.pack(fill="x", padx=20, pady=(16, 10))
        tk.Label(header, text="WEBMAP / GRAPH EXPLORER", bg=BG, fg=CYAN,
                 font=("Segoe UI Semibold", 17)).pack(side="left")
        tk.Label(header, text="READ-ONLY GRAPH VIEW", bg=BG, fg=MUTED,
                 font=("Segoe UI", 9)).pack(side="right")

        modes = tk.Frame(self, bg=BG)
        modes.pack(fill="x", padx=20, pady=(0, 10))
        self.mode_buttons = {}
        for label, key in self.MODES:
            button = tk.Button(
                modes, text=label, command=lambda value=key: self.load_mode(value),
                bg="#172638", fg=TEXT, activebackground="#1b4858",
                activeforeground="white", relief="flat", padx=18, pady=10,
                font=("Segoe UI Semibold", 9), cursor="hand2"
            )
            button.pack(side="left", padx=(0, 8))
            self.mode_buttons[key] = button

        self.description = tk.Label(self, text="", bg=BG, fg=MUTED,
                                    font=("Segoe UI", 9), anchor="w")
        self.description.pack(fill="x", padx=22, pady=(0, 8))

        content = tk.Frame(self, bg=BG)
        content.pack(fill="both", expand=True, padx=20, pady=(0, 14))
        graph_panel = tk.Frame(content, bg=PANEL)
        graph_panel.pack(side="left", fill="both", expand=True)
        side = tk.Frame(content, bg=PANEL, width=285)
        side.pack(side="right", fill="y", padx=(12, 0))
        side.pack_propagate(False)

        self.canvas = tk.Canvas(graph_panel, bg="#080e17", highlightthickness=0)
        self.canvas.pack(fill="both", expand=True, padx=1, pady=1)
        self.canvas.bind("<Configure>", lambda _e: self.draw())
        self.canvas.bind("<Button-1>", self._click)
        self.canvas.bind("<B1-Motion>", self._drag)
        self.canvas.bind("<ButtonRelease-1>", self._release)
        self.canvas.bind("<MouseWheel>", self._zoom)
        self.canvas.bind("<Button-4>", lambda e: self._zoom_factor(1.12, e.x, e.y))
        self.canvas.bind("<Button-5>", lambda e: self._zoom_factor(0.89, e.x, e.y))

        tk.Label(side, text="NODE INSPECTOR", bg=PANEL, fg=CYAN,
                 font=("Segoe UI Semibold", 10)).pack(anchor="w", padx=15, pady=(16, 8))
        self.info = tk.Text(side, bg="#0b131e", fg=TEXT, insertbackground="white",
                            relief="flat", wrap="word", padx=12, pady=12,
                            font=("Cascadia Code", 9))
        self.info.pack(fill="both", expand=True, padx=12, pady=(0, 12))
        self.info.insert("1.0", "Select a node to inspect its data.")
        self.info.configure(state="disabled")

        footer = tk.Frame(self, bg=BG)
        footer.pack(fill="x", padx=22, pady=(0, 12))
        self.status = tk.StringVar(value="Ready")
        tk.Label(footer, textvariable=self.status, bg=BG, fg=MUTED,
                 font=("Segoe UI", 9)).pack(side="left")
        tk.Button(footer, text="Reset view", command=self.reset_view,
                  bg="#172638", fg=TEXT, relief="flat", padx=12, pady=6).pack(side="right")

    def load_mode(self, mode):
        self.mode = mode
        for key, button in self.mode_buttons.items():
            button.configure(bg="#174354" if key == mode else "#172638",
                             fg=CYAN if key == mode else TEXT)
        self.nodes, self.edges = [], []
        self.selected = None
        try:
            if mode in ("central", "links"):
                self._load_webmap(mode)
            else:
                self._load_machines()
        except Exception as exc:
            self.status.set(f"Load error: {exc}")
            self.draw()
            return
        self.reset_view()
        self.status.set(f"{len(self.nodes):,} nodes · {len(self.edges):,} links · display limit {MAX_NODES}")

    def _load_webmap(self, mode):
        path = self.data_dir / "webmap.json"
        if not path.exists():
            raise FileNotFoundError(path)
        by_id = {}
        for item in _records(path, "nodes"):
            if not isinstance(item, dict):
                continue
            key = item.get("url")
            if key and len(by_id) < MAX_NODES:
                by_id[str(key)] = item
            if len(by_id) >= MAX_NODES:
                break

        center = {"url": "https://webmap.ct.ws", "name": "WebMap Central", "x": 0, "y": 0}
        for item in by_id.values():
            if item.get("url", "").rstrip("/").lower() in ("https://webmap.ct.ws", "http://webmap.ct.ws"):
                center = item
                break

        center_key = str(center.get("url"))
        if mode == "central":
            self.nodes = [center] + [n for n in by_id.values()
                                     if n.get("url") != center.get("url")]
        else:
            self.nodes = [n for n in by_id.values() if str(n.get("url")) != center_key]
        keys = {str(n.get("url")) for n in self.nodes}
        if mode == "central":
            keys.add(center_key)
        self.edges = []
        for edge in _records(path, "edges"):
            if isinstance(edge, (list, tuple)) and len(edge) >= 2:
                source, target = str(edge[0]), str(edge[1])
            elif isinstance(edge, dict):
                source = str(edge.get("source") or edge.get("from") or "")
                target = str(edge.get("target") or edge.get("to") or "")
            else:
                continue
            if source in keys and target in keys and len(self.edges) < 4000:
                if mode == "central" or (source != center_key and target != center_key):
                    self.edges.append((source, target))

        if mode == "central":
            keys = {str(n.get("url")) for n in self.nodes}
            self.edges = [(a, b) for a, b in self.edges if a in keys and b in keys]
            center_key = str(center.get("url"))
            connected = {x for edge in self.edges for x in edge}
            for key in keys:
                if key != center_key and key not in connected:
                    self.edges.append((center_key, key))
            self.description.configure(
                text="WebMap Central : les sites sont affichés autour du nœud central. "
                     "Les liens centraux manquants dans le fichier sont représentés comme liens de contexte."
            )
        else:
            center_key = str(center.get("url"))
            self.description.configure(
                text="WebMap Links : uniquement les relations enregistrées entre sites ; "
                     "le nœud central et ses connexions sont exclus."
            )

    def _load_machines(self):
        path = self.data_dir / "webmachine.json"
        if not path.exists():
            raise FileNotFoundError(path)
        machines = []
        for item in _records(path, "machines"):
            if isinstance(item, dict):
                machines.append(item)
                if len(machines) >= MAX_NODES:
                    break
        groups = {}
        for item in machines:
            asn = str(item.get("asn") or item.get("provider") or "ASN unknown")
            groups.setdefault(asn, []).append(item)

        self.nodes = []
        for item in machines:
            machine = dict(item)
            machine["_graph_id"] = str(item.get("id") or item.get("ip") or item.get("hostname") or len(self.nodes))
            self.nodes.append(machine)
        self.edges = []
        # The source dataset has no explicit machine-to-machine edge list.
        # ASN hubs show shared provider/ASN membership, not a proven network path.
        for asn, members in groups.items():
            if len(members) < 2:
                continue
            hub_id = f"ASN::{asn}"
            self.nodes.append({"_graph_id": hub_id, "id": hub_id, "asn": asn,
                               "type_machine": "ASN_GROUP", "_hub": True})
            for item in members:
                machine_id = str(item.get("id") or item.get("ip") or item.get("hostname"))
                self.edges.append((machine_id, hub_id))
        self.description.configure(
            text="WebMachine : regroupement visuel des machines partageant un ASN/fournisseur. "
                 "Ce sont des relations de classification, pas des connexions réseau vérifiées."
        )

    def reset_view(self):
        self.scale = 1.0
        self.offset = [0.0, 0.0]
        self._layout()
        self.draw()

    def _layout(self):
        self.positions = {}
        width = max(self.canvas.winfo_width(), 500)
        height = max(self.canvas.winfo_height(), 400)
        cx, cy = width / 2, height / 2
        if not self.nodes:
            return
        if self.mode == "central":
            center = self.nodes[0]
            center_id = str(center.get("url"))
            self.positions[center_id] = (cx, cy)
            others = [n for n in self.nodes if str(n.get("url")) != center_id]
            radius = min(width, height) * 0.39
            for i, node in enumerate(others):
                angle = (2 * math.pi * i / max(1, len(others))) - math.pi / 2
                self.positions[str(node.get("url"))] = (cx + math.cos(angle) * radius,
                                                        cy + math.sin(angle) * radius)
        else:
            if self.mode == "machines":
                hubs = [n for n in self.nodes if n.get("_hub")]
                machines = [n for n in self.nodes if not n.get("_hub")]
                for i, hub in enumerate(hubs):
                    angle = 2 * math.pi * i / max(1, len(hubs)) - math.pi / 2
                    radius = min(width, height) * 0.27
                    self.positions[self._node_key(hub)] = (
                        cx + math.cos(angle) * radius, cy + math.sin(angle) * radius
                    )
                for i, node in enumerate(machines):
                    asn = str(node.get("asn") or node.get("provider") or "ASN unknown")
                    hub = next((h for h in hubs if str(h.get("asn")) == asn), None)
                    hub_pos = self.positions.get(self._node_key(hub), (cx, cy)) if hub else (cx, cy)
                    angle = (i * 2.399963) % (2 * math.pi)
                    self.positions[self._node_key(node)] = (
                        hub_pos[0] + math.cos(angle) * 78,
                        hub_pos[1] + math.sin(angle) * 78
                    )
            else:
                for i, node in enumerate(self.nodes):
                    angle = (2 * math.pi * i / max(1, len(self.nodes))) - math.pi / 2
                    radius = min(width, height) * 0.39
                    self.positions[self._node_key(node)] = (
                        cx + math.cos(angle) * radius, cy + math.sin(angle) * radius
                    )

    def _node_key(self, node):
        return str(node.get("_graph_id") or node.get("url") or node.get("id"))

    def _screen(self, point):
        return (point[0] * self.scale + self.offset[0],
                point[1] * self.scale + self.offset[1])

    def draw(self):
        if not hasattr(self, "canvas"):
            return
        if not self.positions and self.nodes:
            self._layout()
        self.canvas.delete("all")
        for a, b in self.edges:
            if a in self.positions and b in self.positions:
                x1, y1 = self._screen(self.positions[a])
                x2, y2 = self._screen(self.positions[b])
                self.canvas.create_line(x1, y1, x2, y2, fill="#26394c", width=1.1)
        for node in self.nodes:
            key = self._node_key(node)
            if key not in self.positions:
                continue
            x, y = self._screen(self.positions[key])
            hub = bool(node.get("_hub"))
            central = self.mode == "central" and node is self.nodes[0]
            radius = 12 if central else (8 if hub else 5)
            color = CYAN if central else ("#e5a84b" if hub else
                     ("#4eaf89" if node.get("status", 1) else "#b45c66"))
            self.canvas.create_oval(x-radius, y-radius, x+radius, y+radius,
                                    fill=color, outline="#d9f7fa" if central else color, width=1)
            label = (node.get("name") if hub else
                     node.get("url") or node.get("hostname") or node.get("ip") or node.get("id") or "")
            if label:
                label = str(label).replace("https://", "").replace("http://", "")
                if len(label) > 30:
                    label = label[:27] + "..."
                self.canvas.create_text(x + radius + 5, y, text=label, anchor="w",
                                        fill="#9fb2c6", font=("Segoe UI", 8))
        if self.selected:
            node = next((n for n in self.nodes if self._node_key(n) == self.selected), None)
            if node:
                self._show_info(node)

    def _click(self, event):
        hit, distance = None, 18
        for node in self.nodes:
            key = self._node_key(node)
            point = self.positions.get(key)
            if not point:
                continue
            x, y = self._screen(point)
            d = math.hypot(event.x - x, event.y - y)
            if d < distance:
                hit, distance = node, d
        if hit:
            self.selected = self._node_key(hit)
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
        self._zoom_factor(1.12 if event.delta > 0 else 0.89, event.x, event.y)

    def _zoom_factor(self, factor, x, y):
        old = self.scale
        self.scale = max(0.25, min(4.0, self.scale * factor))
        ratio = self.scale / old
        self.offset = [x - (x - self.offset[0]) * ratio,
                       y - (y - self.offset[1]) * ratio]
        self.draw()

    def _show_info(self, node):
        pretty = json.dumps(node, ensure_ascii=False, indent=2)
        self.info.configure(state="normal")
        self.info.delete("1.0", "end")
        self.info.insert("1.0", pretty)
        self.info.configure(state="disabled")
