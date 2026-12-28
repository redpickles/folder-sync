# AI Project State

## Project Overview
Folder comparison desktop app (no sync yet). Two panes let the user pick a left/right folder and see color-coded differences (identical / newer on one side / only on one side).

## Stack & Architecture
- **Language/Framework:** Python 3.12, tkinter (stdlib only)
- **Core Dependencies:** none third-party; `requirements.txt` exists only to satisfy launch.bat's hash-check flow
- **Entrypoints:** `launch.bat` → `venv\Scripts\python.exe folder_sync.py`
- **Data Flow:** `compare.py` (pure logic: `scan_directory`, `compare` → `Row`s with `Status`) → `folder_sync.py` GUI (FolderPane treeviews, color tags)

## Status & Constraints
- **Current Status:** recursive comparison with content hashing + type-mismatch detection; venv created; launched via launch.bat; paths persistent via settings.json
- **Version:** `__version__ = "0.1.1.0"` in folder_sync.py (single source of truth)
- **Known Blockers / Constraints:** comparison runs synchronously on the UI thread (large trees with many changed files may briefly freeze the window); mtime tolerance 1s; symlinks/permission errors skipped silently

## Decisions & Gotchas
- Sync intentionally excluded; keep `compare.py` GUI-free so a sync engine reuses it without refactoring.
- Items missing on the opposite side are shown only in the pane where they exist (avoids confusing empty rows).
- Settings saved both on successful Compare and on window close (WM_DELETE_WINDOW), so paths survive even if the window is killed.
- `HashCache` lives in App and is passed into `compare()`; keyed by (path, size, mtime) so unchanged files are never re-read.
- Identical subtrees short-circuit: parent row only, children not walked into the UI (but both sides are still scanned to decide).
- launch.bat prefers `venv` over `.venv`; default creation name is `.venv`.

## Latest Session Delta
- Recursive comparison, SHA-256 content hashing with cache, type-mismatch + subtree-differs statuses, tree view; relaunched app fresh.

## Immediate Next Actions
1. Future: recursive/subfolder content comparison and sync action layer on top of `compare.py`.
