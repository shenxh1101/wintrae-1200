from __future__ import annotations

import zipfile
from pathlib import Path
from typing import List, Optional

import click

from .models import SubtitleFile
from .scan import filter_range, scan_directory


def pack_files(
    files: List[SubtitleFile],
    output_dir: Path,
    root_dir: Optional[Path] = None,
    group_by: str = "language",
    overwrite: bool = False,
) -> List[Path]:
    output_dir.mkdir(parents=True, exist_ok=True)
    groups: dict[str, List[SubtitleFile]] = {}
    for sf in files:
        if group_by == "language":
            key = sf.language or "unknown"
        elif group_by == "version":
            key = f"v{sf.version}" if sf.version else "v1"
        elif group_by == "language_version":
            key = f"{sf.language or 'unknown'}_v{sf.version or '1'}"
        else:
            key = "all"
        groups.setdefault(key, []).append(sf)

    archives: List[Path] = []
    for key, group in sorted(groups.items()):
        archive_name = f"subtitles_{key}.zip"
        archive_path = output_dir / archive_name
        if archive_path.exists() and not overwrite:
            click.echo(f"[跳过] {archive_path} 已存在（使用 --overwrite 覆盖）")
            archives.append(archive_path)
            continue
        base_dir = root_dir.resolve() if root_dir else Path.cwd().resolve()
        seen: set[str] = set()
        with zipfile.ZipFile(str(archive_path), "w", zipfile.ZIP_DEFLATED) as zf:
            for sf in group:
                try:
                    rel = sf.path.resolve().relative_to(base_dir)
                    arc_name = rel.as_posix()
                except ValueError:
                    arc_name = sf.path.name
                if arc_name in seen:
                    suffix = 1
                    while True:
                        candidate = f"{sf.path.stem}_{suffix}{sf.path.suffix}"
                        if candidate not in seen:
                            arc_name = candidate
                            break
                        suffix += 1
                seen.add(arc_name)
                zf.write(str(sf.path), arc_name)
        click.echo(f"[打包] {archive_name} ({len(group)} 个文件)")
        archives.append(archive_path)
    return archives


@click.group("pack")
def pack_grp() -> None:
    """打包交付压缩包。"""


@pack_grp.command("zip")
@click.argument("directory", type=click.Path(exists=True, file_okay=False))
@click.option("--output", "-o", type=click.Path(), default=None, help="输出目录")
@click.option("--group-by", type=click.Choice(["language", "version", "language_version", "all"]), default="language", show_default=True, help="分组方式")
@click.option("--overwrite", is_flag=True, default=False, help="覆盖已有压缩包")
@click.option("--season", type=int, default=None, help="按季筛选")
@click.option("--ep-start", type=int, default=None, help="起始集数")
@click.option("--ep-end", type=int, default=None, help="结束集数")
@click.option("--lang", "language", default=None, help="按语言筛选")
@click.option("--fmt", type=click.Choice(["srt", "ass", "vtt"]), default=None, help="按格式筛选")
def pack_zip(directory: str, output: str | None, group_by: str, overwrite: bool, season: int | None, ep_start: int | None, ep_end: int | None, language: str | None, fmt: str | None) -> None:
    """按语言和版本输出压缩包。"""
    root = Path(directory)
    out_dir = Path(output) if output else root / "delivery"
    files = scan_directory(root, recursive=True, fmt_filter=fmt)
    files = filter_range(files, season=season, ep_start=ep_start, ep_end=ep_end, language=language)
    if not files:
        click.echo("未找到字幕文件。")
        return
    archives = pack_files(files, out_dir, root_dir=root, group_by=group_by, overwrite=overwrite)
    click.echo(f"\n共生成 {len(archives)} 个压缩包到 {out_dir}")
