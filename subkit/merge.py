from __future__ import annotations

from pathlib import Path
from typing import List, Optional

import click

from .glossary import apply_glossary, load_glossary
from .models import SubtitleEntry, SubtitleFile
from .naming import make_filename, rename_file
from .parser import parse_file, write_srt, write_vtt, write_ass
from .scan import filter_range, scan_directory


def merge_entries(segments: List[SubtitleFile], gap_ms: int = 100) -> List[SubtitleEntry]:
    all_entries: List[SubtitleEntry] = []
    for seg in segments:
        all_entries.extend(seg.entries)
    all_entries.sort(key=lambda e: e.start_ms)
    for i, e in enumerate(all_entries, 1):
        e.index = i
    return all_entries


def renumber_entries(entries: List[SubtitleEntry]) -> List[SubtitleEntry]:
    for i, e in enumerate(entries, 1):
        e.index = i
    return entries


def apply_glossary_to_file(sf: SubtitleFile, pairs: list[tuple[str, str]], whole_word: bool = False) -> SubtitleFile:
    for e in sf.entries:
        e.text = apply_glossary(e.text, pairs, whole_word=whole_word)
    return sf


def _write_by_fmt(entries: List[SubtitleEntry], path: Path, fmt: str) -> None:
    if fmt == "srt":
        write_srt(entries, path)
    elif fmt == "vtt":
        write_vtt(entries, path)
    elif fmt == "ass":
        write_ass(entries, path)
    else:
        write_srt(entries, path)


@click.group("merge")
def merge_grp() -> None:
    """合并与整理字幕。"""


@merge_grp.command("join")
@click.argument("directory", type=click.Path(exists=True, file_okay=False))
@click.option("--output", "-o", type=click.Path(), default=None, help="输出目录")
@click.option("--season", type=int, default=None)
@click.option("--ep-start", type=int, default=None)
@click.option("--ep-end", type=int, default=None)
@click.option("--gap", type=int, default=100, help="合并时条目间最小间距(ms)")
@click.option("--overwrite", is_flag=True, default=False, help="覆盖已有文件")
def merge_join(directory: str, output: str | None, season: int | None, ep_start: int | None, ep_end: int | None, gap: int, overwrite: bool) -> None:
    """合并同一集的多段字幕为整集。"""
    root = Path(directory)
    out_dir = Path(output) if output else root / "merged"
    files = scan_directory(root, recursive=True)
    files = filter_range(files, season=season, ep_start=ep_start, ep_end=ep_end)
    episodes: dict[tuple, List[SubtitleFile]] = {}
    for sf in files:
        if sf.episode is None:
            continue
        key = (sf.show, sf.season or 0, sf.episode, sf.language, sf.version)
        episodes.setdefault(key, []).append(sf)
    if not episodes:
        click.echo("未找到可合并的字幕文件。")
        return
    for key, segs in sorted(episodes.items()):
        show, season_n, ep, lang, ver = key
        merged_entries = merge_entries(segs, gap_ms=gap)
        out_name = make_filename(show=show, season=season_n or None, episode=ep, language=lang, version=ver, fmt=segs[0].fmt)
        out_path = out_dir / out_name
        if out_path.exists() and not overwrite:
            click.echo(f"[跳过] {out_path} 已存在（使用 --overwrite 覆盖）")
            continue
        _write_by_fmt(merged_entries, out_path, segs[0].fmt)
        click.echo(f"[合并] {len(segs)} 段 → {out_path}")


@merge_grp.command("renumber")
@click.argument("directory", type=click.Path(exists=True, file_okay=False))
@click.option("--output", "-o", type=click.Path(), default=None)
@click.option("--overwrite", is_flag=True, default=False)
def merge_renumber(directory: str, output: str | None, overwrite: bool) -> None:
    """重新编号字幕条目。"""
    root = Path(directory)
    out_dir = Path(output) if output else root
    files = scan_directory(root, recursive=True)
    for sf in files:
        renumber_entries(sf.entries)
        out_path = out_dir / sf.path.name
        if out_path.exists() and not overwrite and out_path != sf.path:
            click.echo(f"[跳过] {out_path} 已存在")
            continue
        _write_by_fmt(sf.entries, out_path, sf.fmt)
        click.echo(f"[编号] {sf.path.name} → {out_path}")


@merge_grp.command("rename")
@click.argument("directory", type=click.Path(exists=True, file_okay=False))
@click.option("--output", "-o", type=click.Path(), default=None)
@click.option("--dry-run", is_flag=True, default=False, help="仅预览不执行")
@click.option("--overwrite", is_flag=True, default=False)
def merge_rename(directory: str, output: str | None, dry_run: bool, overwrite: bool) -> None:
    """统一文件命名规则。"""
    root = Path(directory)
    out_dir = Path(output) if output else root / "renamed"
    files = scan_directory(root, recursive=True)
    for sf in files:
        new_name = make_filename(
            show=sf.show, season=sf.season, episode=sf.episode,
            part=sf.part, language=sf.language, version=sf.version, fmt=sf.fmt,
        )
        dest = out_dir / new_name
        if dest.exists() and not overwrite:
            click.echo(f"[跳过] {dest} 已存在")
            continue
        if dry_run:
            click.echo(f"[预览] {sf.path.name} → {new_name}")
        else:
            dest.parent.mkdir(parents=True, exist_ok=True)
            import shutil
            shutil.copy2(str(sf.path), str(dest))
            click.echo(f"[重命名] {sf.path.name} → {dest}")


@merge_grp.command("glossary")
@click.argument("directory", type=click.Path(exists=True, file_okay=False))
@click.argument("glossary_file", type=click.Path(exists=True))
@click.option("--output", "-o", type=click.Path(), default=None)
@click.option("--whole-word", is_flag=True, default=False, help="全词匹配")
@click.option("--overwrite", is_flag=True, default=False)
def merge_glossary(directory: str, glossary_file: str, output: str | None, whole_word: bool, overwrite: bool) -> None:
    """批量替换术语表。"""
    root = Path(directory)
    out_dir = Path(output) if output else root / "glossaried"
    pairs = load_glossary(Path(glossary_file))
    if not pairs:
        click.echo("术语表为空。")
        return
    files = scan_directory(root, recursive=True)
    for sf in files:
        apply_glossary_to_file(sf, pairs, whole_word=whole_word)
        dest = out_dir / sf.path.name
        if dest.exists() and not overwrite:
            click.echo(f"[跳过] {dest} 已存在")
            continue
        _write_by_fmt(sf.entries, dest, sf.fmt)
        click.echo(f"[术语] {sf.path.name} → {dest}")
