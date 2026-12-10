# WebMap Database Console

A standalone Python desktop viewer for the three WebMap datasets:

- **WebMap** — website nodes from `webmap.json`
- **WebMachine** — infrastructure records from `webmachine.json`
- **WebGame** — game server records from `webgame.json`

## Run

Python 3.10+ is recommended. Tkinter is included with most standard Python installations.

```powershell
py -m venv .venv
.venv\Scripts\Activate.ps1
pip install -r requirements-app.txt
python app.py
```

On Linux, install the OS Tk package if needed (for Debian/Ubuntu: `sudo apt install python3-tk`).

Use **Choose data folder** to select the directory containing the three JSON files. The app does not modify the source datasets.

## Performance design

- Imports records into a local SQLite cache, with indexed dataset and search columns.
- Uses `ijson` to stream large JSON arrays instead of loading the 87 MB WebMap file into RAM.
- Imports in a worker thread so the interface remains responsive.
- Batches writes in groups of 1,000 records and uses SQLite WAL.
- Uses 150-row pagination; full record JSON is only rendered when selected.
- Skips re-import when file path, size and modification time have not changed.

The first import takes longer; later launches reuse the cache. If `ijson` is unavailable, the app falls back to Python's standard JSON parser (which uses more memory).

## Dataset compatibility

The viewer reads `nodes`, `machines`, and `servers` arrays respectively. It is intentionally read-only: it does not crawl networks, probe ports, or modify the original data.

## Notes

The existing crawler scripts remain separate from this viewer. This UI is a safe, local inspection layer; it does not launch crawlers automatically.
