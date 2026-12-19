"""Optional yt-dlp overlay directory from VGET_YTDLP_DIR.

Nix makeWrapper PYTHONPATH can put store site-packages ahead of a later
overlay, so the overlay is applied with sys.path.insert(0, ...) before
yt_dlp is imported. An unset, empty, or incomplete directory leaves the
Nix-packaged yt-dlp in place.
"""
from __future__ import annotations

import os
import sys
from pathlib import Path


def apply_ytdlp_dir(directory: str | None = None) -> str | None:
    raw = directory if directory is not None else os.environ.get("VGET_YTDLP_DIR", "")
    raw = (raw or "").strip()
    if not raw:
        return None
    path = Path(raw)
    if not path.is_dir() or not (path / "yt_dlp").exists():
        return None
    resolved = str(path.resolve())
    if not sys.path or sys.path[0] != resolved:
        sys.path.insert(0, resolved)
    return resolved
