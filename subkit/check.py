from __future__ import annotations

from pathlib import Path
from typing import List, Tuple

import click

from .models import SubtitleEntry, SubtitleFile
from .parser import parse_file
from .scan import filter_range, scan_directory


def check_overlaps(entries: List[SubtitleEntry], tolerance_ms: int = 0) -> List[Tuple[int, int, int]]:
    problems: List[Tuple[int, int, int]] = []
    for i in range(len(entries) - 1):
        a = entries[i]
        b = entries[i + 1]
        if a.end_ms - tolerance_ms > b.start_ms:
            overlap = a.end_ms - b.start_ms
            problems.append((a.index, b.index, overlap))
    return problems


def check_empty(entries: List[SubtitleEntry]) -> List[int]:
    return [e.index for e in entries if e.is_empty()]


@click.group("check")
def check_grp() -> None:
    """校验字幕文件。"""


@check_grp.command("overlap")
@click.argument("directory", type=click.Path(exists=True, file_okay=False))
@click.option("-r/--recursive", "recursive", default=True, show_default=True)
@click.option("--tolerance", type=int, default=0, help="允许的重叠容差（毫秒）")
@click.option("--season", type=int, default=None)
@click.option("--ep-start", type=int, default=None)
@click.option("--ep-end", type=int, default=None)
@click.option("--lang", "language", default=None)
def check_overlap(directory: str, recursive: bool, tolerance: int, season: int | None, ep_start: int | None, ep_end: int | None, language: str | None) -> None:
    """检查时间轴重叠。"""
    root = Path(directory)
    files = scan_directory(root, recursive=recursive)
    files = filter_range(files, season=season, ep_start=ep_start, ep_end=ep_end, language=language)
    if not files:
        click.echo("未找到字幕文件。")
        return
    total = 0
    for sf in files:
        problems = check_overlaps(sf.entries, tolerance_ms=tolerance)
        if problems:
            click.echo(f"[重叠] {sf.path.name}")
            for a_idx, b_idx, overlap_ms in problems:
                click.echo(f"  条目 {a_idx} 与条目 {b_idx} 重叠 {overlap_ms}ms")
            total += len(problems)
    if total == 0:
        click.echo("未发现时间轴重叠。")
    else:
        click.echo(f"\n共发现 {total} 处时间轴重叠。")


@check_grp.command("empty")
@click.argument("directory", type=click.Path(exists=True, file_okay=False))
@click.option("-r/--recursive", "recursive", default=True, show_default=True)
@click.option("--season", type=int, default=None)
@click.option("--ep-start", type=int, default=None)
@click.option("--ep-end", type=int, default=None)
@click.option("--lang", "language", default=None)
def check_empty_cmd(directory: str, recursive: bool, season: int | None, ep_start: int | None, ep_end: int | None, language: str | None) -> None:
    """检查空行/空条目。"""
    root = Path(directory)
    files = scan_directory(root, recursive=recursive)
    files = filter_range(files, season=season, ep_start=ep_start, ep_end=ep_end, language=language)
    if not files:
        click.echo("未找到字幕文件。")
        return
    total = 0
    for sf in files:
        empties = check_empty(sf.entries)
        if empties:
            click.echo(f"[空行] {sf.path.name} — 条目 {empties}")
            total += len(empties)
    if total == 0:
        click.echo("未发现空行。")
    else:
        click.echo(f"\n共发现 {total} 个空条目。")
