# Folder Sync

A Python desktop app for **comparing two folders** side by side. No sync yet — that is reserved for a future version.

## Features

- Two panes (left / right), each with its own folder picker and Browse button.
- Recursive comparison: subfolder contents are walked and shown as an expandable tree; identical subtrees start collapsed — double-click any folder to expand/collapse it.
- Content hashing (SHA-256): files with the same content but different metadata count as identical; digests are cached per file across comparisons.
- File-vs-folder name collisions are flagged as "type mismatch".
- Folder paths persist between runs in `settings.json` (saved on Compare and on window close).
- Window opens at 1680×960.
- **Single instance:** launching again while the app runs brings the existing window to the front instead of opening a new one (named-mutex lock, manual-reset readiness event, focus pipe, tagged-window stray sweep, kill-on-close job object). See `docs/one-app-instance-enforce.md` for the mechanism.
- Comparison of top-level files and subfolders, color-coded:
  - **White** — identical (same size and modification time, or same content hash)
  - **Green** — newer on the left
  - **Orange** — newer on the right
  - **Yellow** — exists only on the left
  - **Red** — exists only on the right
  - **Purple** — type mismatch (file on one side, folder on the other)
  - **Gray** — folder whose subtree content differs
- Summary line with counts per category, plus a color legend.

## Requirements

- Python 3 (tested with 3.12). No third-party packages — the UI uses `tkinter` from the standard library.

## Run

Double-click `launch.bat`. It:

1. Finds or creates a virtual environment (`venv`, falling back to `.venv`).
2. Installs `requirements.txt` when it changes (currently dependency-free).
3. Starts `folder_sync.py` and keeps the console window for logs.

Alternatively, run manually:

```bat
venv\Scripts\python.exe folder_sync.py
```

## Usage

1. Choose a folder for the **left** pane and one for the **right** pane (Browse… or type a path).
2. Click **Compare**.
3. Read the color-coded rows in each pane; items missing on the opposite side appear only in the pane where they exist.

## Architecture

- `compare.py` — pure comparison logic (recursive scan, status enum, rows, SHA-256 `HashCache`, summary). No GUI imports; a future sync engine can reuse it directly.
- `settings.py` — persistent folder paths (`settings.json` next to the app).
- `single_instance.py` — Windows single-instance enforcement per `docs/one-app-instance-enforce.md` (job object, mutex, manual-reset readiness event, focus pipe, tagged-window sweep).
- `folder_sync.py` — tkinter UI (panes, tags, legend) and entry point. Version is defined once as `__version__`.
