from __future__ import annotations

import json
import re
from pathlib import Path
from typing import List, Optional, Tuple

import click

from .models import SubtitleEntry, SubtitleFile
from .naming import make_filename
from .parser import parse_file, write_srt, write_vtt, write_ass
from .scan import filter_range, scan_directory

BILINGUAL_SEP = re.compile(r"\n|\r\n|\\N")


def detect_bilingual(entries: List[SubtitleEntry], separator: str = "\n", threshold: float = 0.5) -> bool:
    if not entries:
        return False
    bilingual_count = 0
    for e in entries:
        if e.is_empty():
            continue
        parts = e.text.split(separator, 1)
        if len(parts) == 2 and parts[0].strip() and parts[1].strip():
            bilingual_count += 1
    ratio = bilingual_count / max(1, len([e for e in entries if not e.is_empty()]))
    return ratio >= threshold


def split_bilingual(entries: List[SubtitleEntry], separator: str = "\n") -> Tuple[List[SubtitleEntry], List[SubtitleEntry]]:
    left_entries: List[SubtitleEntry] = []
    right_entries: List[SubtitleEntry] = []
    for i, e in enumerate(entries, 1):
        parts = e.text.split(separator, 1)
        if len(parts) == 2:
            left_entries.append(SubtitleEntry(index=i, start_ms=e.start_ms, end_ms=e.end_ms, text=parts[0].strip()))
            right_entries.append(SubtitleEntry(index=i, start_ms=e.start_ms, end_ms=e.end_ms, text=parts[1].strip()))
        else:
            left_entries.append(SubtitleEntry(index=i, start_ms=e.start_ms, end_ms=e.end_ms, text=e.text.strip()))
            right_entries.append(SubtitleEntry(index=i, start_ms=e.start_ms, end_ms=e.end_ms, text=""))
    return left_entries, right_entries


def find_untranslated(entries: List[SubtitleEntry], source_lang: str = "en") -> List[SubtitleEntry]:
    untranslated: List[SubtitleEntry] = []
    for e in entries:
        lines = e.text.split("\n")
        if len(lines) >= 2:
            source = lines[0].strip()
            target = lines[1].strip()
            if source and not target:
                untranslated.append(e)
        elif e.text.strip() and _is_source_script(e.text, source_lang):
            untranslated.append(e)
    return untranslated


def _is_source_script(text: str, lang: str) -> bool:
    if lang in ("en", "eng"):
        return bool(re.match(r"^[\x00-\x7F\s]+$", text))
    return False


def generate_manifest(files: List[SubtitleFile], output_path: Path) -> Path:
    manifest: list[dict] = []
    for sf in files:
        manifest.append({
            "path": str(sf.path),
            "format": sf.fmt,
            "show": sf.show,
            "season": sf.season,
            "episode": sf.episode,
            "part": sf.part,
            "language": sf.language,
            "version": sf.version,
            "entries": len(sf.entries),
            "chars": sf.total_chars,
            "duration_s": round(sf.total_duration_ms / 1000, 2),
        })
    output_path.parent.mkdir(parents=True, exist_ok=True)
    output_path.write_text(json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8")
    return output_path


def _write_by_fmt(entries: List[SubtitleEntry], path: Path, fmt: str) -> None:
    if fmt == "srt":
        write_srt(entries, path)
    elif fmt == "vtt":
        write_vtt(entries, path)
    elif fmt == "ass":
        write_ass(entries, path)
    else:
        write_srt(entries, path)


@click.group("extract")
def extract_grp() -> None:
    """抽取与拆分字幕。"""


@extract_grp.command("split")
@click.argument("directory", type=click.Path(exists=True, file_okay=False))
@click.option("--output", "-o", type=click.Path(), default=None, help="输出目录")
@click.option("--left-lang", default="en", help="上方语言代码")
@click.option("--right-lang", default="zh-CN", help="下方语言代码")
@click.option("--separator", default="\n", help="双语分隔符")
@click.option("--overwrite", is_flag=True, default=False)
@click.option("--season", type=int, default=None)
@click.option("--ep-start", type=int, default=None)
@click.option("--ep-end", type=int, default=None)
def extract_split(directory: str, output: str | None, left_lang: str, right_lang: str, separator: str, overwrite: bool, season: int | None, ep_start: int | None, ep_end: int | None) -> None:
    """将双语字幕拆成单语版本。单语文件自动跳过。"""
    root = Path(directory)
    out_dir = Path(output) if output else root / "split"
    files = scan_directory(root, recursive=True)
    files = filter_range(files, season=season, ep_start=ep_start, ep_end=ep_end)
    if not files:
        click.echo("未找到字幕文件。")
        return
    total_splits = 0
    for sf in files:
        if not detect_bilingual(sf.entries, separator=separator):
            click.echo(f"[跳过-单语] {sf.path.name}")
            continue
        left, right = split_bilingual(sf.entries, separator=separator)
        right_nonempty = [e for e in right if not e.is_empty()]
        left_name = make_filename(show=sf.show, season=sf.season, episode=sf.episode, language=left_lang, version=sf.version, fmt=sf.fmt)
        right_name = make_filename(show=sf.show, season=sf.season, episode=sf.episode, language=right_lang, version=sf.version, fmt=sf.fmt)
        left_path = out_dir / left_name
        right_path = out_dir / right_name
        if left_path.exists() and not overwrite:
            click.echo(f"[跳过] {left_path} 已存在")
        else:
            _write_by_fmt(left, left_path, sf.fmt)
            click.echo(f"[拆分-上] {sf.path.name} → {left_path}")
        if right_path.exists() and not overwrite:
            click.echo(f"[跳过] {right_path} 已存在")
        elif right_nonempty:
            for i, e in enumerate(right_nonempty, 1):
                e.index = i
            _write_by_fmt(right_nonempty, right_path, sf.fmt)
            click.echo(f"[拆分-下] {sf.path.name} → {right_path}")
        total_splits += 1
    click.echo(f"\n共拆分 {total_splits} 份双语文件。")


@extract_grp.command("untranslated")
@click.argument("directory", type=click.Path(exists=True, file_okay=False))
@click.option("--output", "-o", type=click.Path(), default=None, help="输出目录")
@click.option("--source-lang", default="en", help="源语言代码")
@click.option("--overwrite", is_flag=True, default=False)
@click.option("--season", type=int, default=None)
@click.option("--ep-start", type=int, default=None)
@click.option("--ep-end", type=int, default=None)
def extract_untranslated(directory: str, output: str | None, source_lang: str, overwrite: bool, season: int | None, ep_start: int | None, ep_end: int | None) -> None:
    """抽取未翻译条目。"""
    root = Path(directory)
    out_dir = Path(output) if output else root / "untranslated"
    files = scan_directory(root, recursive=True)
    files = filter_range(files, season=season, ep_start=ep_start, ep_end=ep_end)
    if not files:
        click.echo("未找到字幕文件。")
        return
    total = 0
    for sf in files:
        untranslated = find_untranslated(sf.entries, source_lang=source_lang)
        if not untranslated:
            click.echo(f"[无缺译] {sf.path.name}")
            continue
        total += len(untranslated)
        out_name = make_filename(show=sf.show, season=sf.season, episode=sf.episode, language=sf.language, version=sf.version, fmt=sf.fmt)
        out_name = out_name.replace(f".{sf.fmt}", f"_untranslated.{sf.fmt}")
        out_path = out_dir / out_name
        if out_path.exists() and not overwrite:
            click.echo(f"[跳过] {out_path} 已存在")
            continue
        _write_by_fmt(untranslated, out_path, sf.fmt)
        click.echo(f"[缺译] {sf.path.name}: {len(untranslated)} 条 → {out_path}")
    click.echo(f"\n共发现 {total} 条未翻译。")


@extract_grp.command("manifest")
@click.argument("directory", type=click.Path(exists=True, file_okay=False))
@click.option("--output", "-o", type=click.Path(), default=None, help="输出文件路径")
@click.option("--season", type=int, default=None)
@click.option("--ep-start", type=int, default=None)
@click.option("--ep-end", type=int, default=None)
@click.option("--lang", "language", default=None)
def extract_manifest(directory: str, output: str | None, season: int | None, ep_start: int | None, ep_end: int | None, language: str | None) -> None:
    """生成交付清单。"""
    root = Path(directory)
    out_path = Path(output) if output else root / "manifest.json"
    files = scan_directory(root, recursive=True)
    files = filter_range(files, season=season, ep_start=ep_start, ep_end=ep_end, language=language)
    if not files:
        click.echo("未找到字幕文件。")
        return
    generate_manifest(files, out_path)
    click.echo(f"[清单] 已生成 {out_path}，共 {len(files)} 个文件。")
