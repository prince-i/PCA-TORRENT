# PCA-TORRENT

Portable Python BitTorrent desktop client modeled after `qBittorrentPortable`. Powered by `libtorrent`, using a `pywebview` native window with MaterializeCSS UI and 60fps animations, plus Tkinter native file/folder dialogs and a Tkinter fail-safe fallback UI.

## Portable Directory Layout

All runtime state is stored locally inside `Data/` next to the application:

- `Data/config/settings.json` - Validated application & security settings (with automatic corrupt-config backup and recovery)
- `Data/resume/` - Atomic `.fastresume` and `.torrent` cache
- `Data/logs/pca-torrent.log` - Rotating engine and error logs
- `Data/downloads/` - Default download directory

## Setup

```powershell
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
```

## Launch

- Standard desktop window (MaterializeCSS + pywebview):

```powershell
.\.venv\Scripts\python.exe main.py
```

- Windowless launcher:

```powershell
.\.venv\Scripts\pythonw.exe PCA-TORRENT.pyw
```

- Tkinter fallback interface:

```powershell
.\.venv\Scripts\python.exe main.py --tkinter
```

## Testing

```powershell
.\.venv\Scripts\python.exe -m pytest -v
```
