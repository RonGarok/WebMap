"""Refresh publicly listed Steam game servers and preserve the complete database."""

from __future__ import annotations

import json
import os
import socket
import struct
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path

OUTPUT_FILE = Path("webgame.json")
MAX_NEW_PER_SESSION = 100
MAX_QUERIES_PER_SESSION = 600
MAX_WORKERS = 24
MASTER_SERVER = ("208.64.200.39", 27011)
MASTER_TIMEOUT = 3.0
QUERY_TIMEOUT = 1.5

GAMES = {
    "rust": 252490,
    "arkse": 346110,
    "cs2": 730,
    "tf2": 440,
    "unturned": 304930,
    "squad": 393380,
    "dayz": 221100,
    "valheim": 892970,
    "palworld": 1623730,
}

CENTRAL_NODE = {
    "id": "webmap",
    "name": "WebMap Central",
    "favicon": "https://webmap.ct.ws/assets/favicon.png",
    "x": 0,
    "y": 0,
}


def load_existing():
    if not OUTPUT_FILE.exists():
        return {"central": CENTRAL_NODE, "servers": [], "edges": [], "queue": []}
    with OUTPUT_FILE.open("r", encoding="utf-8") as stream:
        data = json.load(stream)
    data.setdefault("central", CENTRAL_NODE)
    data.setdefault("servers", [])
    data.setdefault("edges", [])
    data.setdefault("queue", [])
    return data


def save_json(data):
    temporary = OUTPUT_FILE.with_suffix(".json.tmp")
    with temporary.open("w", encoding="utf-8") as stream:
        json.dump(data, stream, ensure_ascii=False, separators=(",", ":"))
    os.replace(temporary, OUTPUT_FILE)


def fetch_server_list(app_id):
    """Fetch one public master-server page; always close the UDP socket."""
    query = b"\x31" + b"\xff" * 4 + f"\\appid\\{app_id}\\noplayers\\1".encode() + b"\x00"
    servers = set()
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as sock:
        sock.settimeout(MASTER_TIMEOUT)
        sock.sendto(query, MASTER_SERVER)
        while True:
            try:
                packet, _ = sock.recvfrom(1400)
            except socket.timeout:
                break
            if not packet.startswith(b"\xff\xff\xff\xff"):
                break
            payload = packet[6:]
            if payload.startswith(b"EOT"):
                break
            # Ignore a malformed trailing fragment rather than aborting the batch.
            usable = len(payload) - (len(payload) % 6)
            for offset in range(0, usable, 6):
                ip = ".".join(str(byte) for byte in payload[offset:offset + 4])
                port = struct.unpack(">H", payload[offset + 4:offset + 6])[0]
                if port:
                    servers.add((ip, port))
    return servers


def _read_c_string(data):
    end = data.find(b"\x00")
    if end < 0:
        raise ValueError("Malformed A2S_INFO string")
    return data[:end].decode("utf-8", errors="replace"), data[end + 1:]


def query_server(ip, port, game):
    """Read metadata from a server already returned by the public Steam master list."""
    try:
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as sock:
            sock.settimeout(QUERY_TIMEOUT)
            sock.sendto(b"\xff\xff\xff\xffTSource Engine Query\x00", (ip, port))
            packet, _ = sock.recvfrom(4096)
        if not packet.startswith(b"\xff\xff\xff\xffI"):
            return None

        data = packet[6:]
        name, data = _read_c_string(data)
        map_name, data = _read_c_string(data)
        folder, data = _read_c_string(data)
        game_name, data = _read_c_string(data)
        if not name:
            return None

        return {
            "id": f"{ip}:{port}", "ip": ip, "port": port, "game": game,
            "name": name, "players": 0, "max_players": 0, "map": map_name,
            "game_folder": folder, "game_name": game_name, "country": "??",
            "ping": 0, "tags": [], "last_seen": int(time.time()),
            "x": None, "y": None,
        }
    except (OSError, ValueError, TimeoutError):
        return None


def update_database():
    db = load_existing()
    existing = {server["id"]: server for server in db["servers"] if server.get("id")}
    candidates = {}

    # Retry a bounded number of previously deferred public server records first.
    pending = db.get("queue", [])
    next_queue = []
    for item in pending:
        ip, port, game = item.get("ip"), item.get("port"), item.get("game")
        if ip and port and game:
            candidates.setdefault(f"{ip}:{port}", (ip, int(port), game))

    for game, app_id in GAMES.items():
        try:
            for ip, port in fetch_server_list(app_id):
                candidates.setdefault(f"{ip}:{port}", (ip, port, game))
        except OSError as exc:
            print(f"[WARN] Master list unavailable for {game}: {exc}")

    # New records are capped; refreshing existing records has its own hard budget.
    ordered = list(candidates.items())
    new_candidates = [(sid, data) for sid, data in ordered if sid not in existing]
    old_candidates = [(sid, data) for sid, data in ordered if sid in existing]
    selected = old_candidates[:MAX_QUERIES_PER_SESSION]
    selected.extend(new_candidates[:MAX_NEW_PER_SESSION])
    deferred = new_candidates[MAX_NEW_PER_SESSION:]
    next_queue.extend({"ip": ip, "port": port, "game": game} for _, (ip, port, game) in deferred)

    refreshed = {}
    with ThreadPoolExecutor(max_workers=MAX_WORKERS) as pool:
        futures = {
            pool.submit(query_server, ip, port, game): sid
            for sid, (ip, port, game) in selected
        }
        for future in as_completed(futures):
            sid = futures[future]
            try:
                server = future.result()
            except Exception as exc:
                print(f"[WARN] Query failed for {sid}: {exc}")
                continue
            if server:
                refreshed[sid] = server

    # Preserve all old records, even when a server is temporarily offline.
    merged = dict(existing)
    for sid, server in refreshed.items():
        if sid in merged:
            merged[sid].update(server)
        else:
            merged[sid] = server

    db["servers"] = list(merged.values())
    db["queue"] = next_queue
    db["edges"] = [["webmap", server["id"]] for server in db["servers"]]
    save_json(db)

    added = sum(1 for sid in refreshed if sid not in existing)
    print(
        f"Done: {added} new, {len(refreshed) - added} refreshed, "
        f"{len(db['servers'])} total, {len(next_queue)} queued."
    )


if __name__ == "__main__":
    update_database()
