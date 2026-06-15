from __future__ import annotations

import re
from pathlib import Path
from typing import Optional

from .models import SubtitleFile

SUFFIX_MAP = {".srt": "srt", ".ass": "ass", ".ssa": "ass", ".vtt": "vtt"}


def make_filename(
    show: str = "",
    season: Optional[int] = None,
    episode: Optional[int] = None,
    part: Optional[int] = None,
    language: str = "",
    version: str = "",
    fmt: str = "srt",
) -> str:
    segments: list[str] = []
    if show:
        segments.append(show)
    ep_parts: list[str] = []
    if season is not None:
        ep_parts.append(f"S{season:02d}")
    if episode is not None:
        ep_parts.append(f"E{episode:02d}")
    if ep_parts:
        segments.append("".join(ep_parts))
    if part is not None:
        segments.append(f"P{part:02d}")
    if language:
        segments.append(language)
    if version:
        segments.append(f"v{version}")
    name = "_".join(segments)
    ext = _fmt_to_ext(fmt)
    return f"{name}.{ext}" if name else f"untitled.{ext}"


def rename_file(sf: SubtitleFile, output_dir: Optional[Path] = None, dry_run: bool = False) -> Path:
    new_name = make_filename(
        show=sf.show,
        season=sf.season,
        episode=sf.episode,
        part=sf.part,
        language=sf.language,
        version=sf.version,
        fmt=sf.fmt,
    )
    dest = (output_dir or sf.path.parent) / new_name
    if not dry_run:
        dest.parent.mkdir(parents=True, exist_ok=True)
        sf.path = sf.path.rename(dest)
    return dest


def _fmt_to_ext(fmt: str) -> str:
    inv = {v: k for k, v in SUFFIX_MAP.items()}
    ext = inv.get(fmt, fmt)
    return ext.lstrip(".")


def parse_episode(stem: str) -> Optional[int]:
    m = re.search(r"E(\d{1,4})", stem, re.IGNORECASE)
    if m:
        return int(m.group(1))
    m = re.search(r"(\d{1,4})", stem)
    if m:
        return int(m.group(1))
    return None
