from __future__ import annotations

from pathlib import Path
from typing import List, Optional, Tuple

import click

from .models import SubtitleFile
from .parser import detect_format, normalize_lang, parse_file

SUBTITLE_EXTS = {".srt", ".ass", ".ssa", ".vtt"}


def scan_directory(
    root: Path,
    recursive: bool = True,
    fmt_filter: Optional[str] = None,
) -> List[SubtitleFile]:
    files: List[SubtitleFile] = []
    pattern = "**/*" if recursive else "*"
    for p in sorted(root.glob(pattern)):
        if not p.is_file():
            continue
        if p.suffix.lower() not in SUBTITLE_EXTS:
            continue
        if fmt_filter and detect_format(p) != fmt_filter:
            continue
        sf = parse_file(p)
        if sf:
            files.append(sf)
    files.sort(key=lambda f: f.sort_key())
    return files


def filter_range(
    files: List[SubtitleFile],
    season: Optional[int] = None,
    ep_start: Optional[int] = None,
    ep_end: Optional[int] = None,
    language: Optional[str] = None,
) -> List[SubtitleFile]:
    result = files[:]
    if season is not None:
        result = [f for f in result if f.season == season]
    if ep_start is not None:
        result = [f for f in result if f.episode is not None and f.episode >= ep_start]
    if ep_end is not None:
        result = [f for f in result if f.episode is not None and f.episode <= ep_end]
    if language is not None:
        target = normalize_lang(language)
        result = [f for f in result if normalize_lang(f.language) == target]
    return result


def compute_stats(files: List[SubtitleFile]) -> List[Tuple[SubtitleFile, dict]]:
    stats_list: List[Tuple[SubtitleFile, dict]] = []
    for sf in files:
        total_ms = sf.total_duration_ms
        duration_s = total_ms / 1000.0
        chars = sf.total_chars
        entry_count = len(sf.entries)
        empty_count = sum(1 for e in sf.entries if e.is_empty())
        stats_list.append((sf, {
            "entries": entry_count,
            "empty_entries": empty_count,
            "chars": chars,
            "duration_s": round(duration_s, 2),
        }))
    return stats_list


@click.group("scan")
def scan_grp() -> None:
    """扫描目录中的字幕文件。"""


@scan_grp.command("list")
@click.argument("directory", type=click.Path(exists=True, file_okay=False))
@click.option("-r/--recursive", "recursive", default=True, show_default=True, help="递归扫描子目录")
@click.option("--fmt", "fmt", type=click.Choice(["srt", "ass", "vtt"]), default=None, help="按格式筛选")
@click.option("--season", type=int, default=None, help="按季筛选")
@click.option("--ep-start", type=int, default=None, help="起始集数")
@click.option("--ep-end", type=int, default=None, help="结束集数")
@click.option("--lang", "language", default=None, help="按语言筛选")
def scan_list(directory: str, recursive: bool, fmt: str | None, season: int | None, ep_start: int | None, ep_end: int | None, language: str | None) -> None:
    """列出目录中的字幕文件，按集数自动排序。"""
    root = Path(directory)
    files = scan_directory(root, recursive=recursive, fmt_filter=fmt)
    files = filter_range(files, season=season, ep_start=ep_start, ep_end=ep_end, language=language)
    if not files:
        click.echo("未找到字幕文件。")
        return
    click.echo(f"共找到 {len(files)} 个字幕文件：\n")
    click.echo(f"{'文件路径':<50} {'格式':<6} {'语言':<8} {'季':<4} {'集':<4} {'段':<4}")
    click.echo("-" * 80)
    for sf in files:
        s = str(sf.season) if sf.season is not None else "-"
        e = str(sf.episode) if sf.episode is not None else "-"
        p = str(sf.part) if sf.part is not None else "-"
        click.echo(f"{str(sf.path):<50} {sf.fmt:<6} {sf.language:<8} {s:<4} {e:<4} {p:<4}")


@scan_grp.command("stats")
@click.argument("directory", type=click.Path(exists=True, file_okay=False))
@click.option("-r/--recursive", "recursive", default=True, show_default=True, help="递归扫描子目录")
@click.option("--season", type=int, default=None, help="按季筛选")
@click.option("--ep-start", type=int, default=None, help="起始集数")
@click.option("--ep-end", type=int, default=None, help="结束集数")
@click.option("--lang", "language", default=None, help="按语言筛选")
def scan_stats(directory: str, recursive: bool, season: int | None, ep_start: int | None, ep_end: int | None, language: str | None) -> None:
    """统计每集字幕的字数与时长。"""
    root = Path(directory)
    files = scan_directory(root, recursive=recursive)
    files = filter_range(files, season=season, ep_start=ep_start, ep_end=ep_end, language=language)
    if not files:
        click.echo("未找到字幕文件。")
        return
    stats = compute_stats(files)
    click.echo(f"{'文件':<40} {'条目数':>6} {'空行':>6} {'字数':>8} {'时长(s)':>10}")
    click.echo("-" * 75)
    total_entries = 0
    total_chars = 0
    total_duration = 0.0
    for sf, st in stats:
        click.echo(f"{sf.path.name:<40} {st['entries']:>6} {st['empty_entries']:>6} {st['chars']:>8} {st['duration_s']:>10.2f}")
        total_entries += st["entries"]
        total_chars += st["chars"]
        total_duration += st["duration_s"]
    click.echo("-" * 75)
    click.echo(f"{'合计':<40} {total_entries:>6} {'':6} {total_chars:>8} {total_duration:>10.2f}")
