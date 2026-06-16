from __future__ import annotations

import json
import zipfile
from datetime import datetime
from pathlib import Path
from typing import Dict, List, Optional

import click

from .models import SubtitleFile
from .naming import parse_episode
from .scan import filter_range, scan_directory


def pack_files(
    files: List[SubtitleFile],
    output_dir: Path,
    root_dir: Optional[Path] = None,
    group_by: str = "language",
    overwrite: bool = False,
    source: str = "original",
    processed_dirs: Optional[Dict[str, Path]] = None,
    manifest_path: Optional[Path] = None,
    report_path: Optional[Path] = None,
    by_episode: bool = False,
) -> List[Dict[str, any]]:
    output_dir.mkdir(parents=True, exist_ok=True)
    groups: Dict[str, List[SubtitleFile]] = {}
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

    base_dir = root_dir.resolve() if root_dir else Path.cwd().resolve()
    results: List[Dict[str, any]] = []

    for key, group in sorted(groups.items()):
        archive_name = f"subtitles_{key}.zip"
        archive_path = output_dir / archive_name
        if archive_path.exists() and not overwrite:
            results.append({"archive": str(archive_path), "skipped": True, "reason": "文件已存在，未指定 --overwrite", "contents": []})
            continue

        file_list: List[str] = []
        seen: set[str] = set()

        with zipfile.ZipFile(str(archive_path), "w", zipfile.ZIP_DEFLATED) as zf:
            if source in ("original", "both"):
                for sf in group:
                    arc = _arc_name(sf.path, base_dir, seen, prefix="original", by_episode=by_episode, episode=sf.episode)
                    zf.write(str(sf.path), arc)
                    file_list.append(arc)

            if source in ("processed", "both") and processed_dirs:
                for dir_label, dir_path in processed_dirs.items():
                    if not dir_path.is_dir():
                        continue
                    for p in sorted(dir_path.rglob("*")):
                        if not p.is_file():
                            continue
                        if p.suffix.lower() not in (".srt", ".ass", ".ssa", ".vtt"):
                            continue
                        try:
                            rel = p.resolve().relative_to(dir_path.resolve())
                            arc = rel.as_posix()
                        except ValueError:
                            arc = p.name
                        ep = parse_episode(p.stem) if by_episode else None
                        arc = _arc_from_str(arc, p.stem, p.suffix, seen, prefix=f"processed/{dir_label}", by_episode=by_episode, episode=ep)
                        zf.write(str(p), arc)
                        file_list.append(arc)

            if manifest_path and manifest_path.is_file():
                zf.write(str(manifest_path), "manifest.json")
                file_list.append("manifest.json")

            if report_path and report_path.is_file():
                zf.write(str(report_path), "batch_report.json")
                file_list.append("batch_report.json")

            # 生成可读说明页
            readme = _build_readme(
                key=key,
                source=source,
                by_episode=by_episode,
                group=group,
                processed_dirs=processed_dirs or {},
                file_list=file_list,
                root_dir=base_dir,
            )
            zf.writestr("README.txt", readme)
            file_list.append("README.txt")

        results.append({"archive": str(archive_path), "skipped": False, "contents": file_list})
        click.echo(f"[打包] {archive_name} ({len(file_list)} 个文件)")

    return results


def _arc_name(file_path: Path, base_dir: Path, seen: set[str], prefix: str = "", by_episode: bool = False, episode: Optional[int] = None) -> str:
    try:
        rel = file_path.resolve().relative_to(base_dir)
        arc_body = rel.as_posix()
    except ValueError:
        arc_body = file_path.name
    return _finalize_arc(arc_body, file_path.stem, file_path.suffix, seen, prefix=prefix, by_episode=by_episode, episode=episode)


def _arc_from_str(arc_body: str, stem: str, suffix: str, seen: set[str], prefix: str = "", by_episode: bool = False, episode: Optional[int] = None) -> str:
    return _finalize_arc(arc_body, stem, suffix, seen, prefix=prefix, by_episode=by_episode, episode=episode)


def _finalize_arc(arc_body: str, stem: str, suffix: str, seen: set[str], prefix: str = "", by_episode: bool = False, episode: Optional[int] = None) -> str:
    parts = []
    if prefix:
        parts.append(prefix)
    if by_episode:
        ep_dir = f"E{episode:02d}" if episode is not None else "other"
        parts.append(ep_dir)
    parts.append(arc_body)
    full = "/".join(parts)

    if full in seen:
        suffix_num = 1
        while True:
            new_name = f"{stem}_{suffix_num}{suffix}"
            new_parts = []
            if prefix:
                new_parts.append(prefix)
            if by_episode:
                ep_dir = f"E{episode:02d}" if episode is not None else "other"
                new_parts.append(ep_dir)
            new_parts.append(new_name)
            candidate = "/".join(new_parts)
            if candidate not in seen:
                full = candidate
                break
            suffix_num += 1
    seen.add(full)
    return full


def _build_readme(
    key: str,
    source: str,
    by_episode: bool,
    group: List[SubtitleFile],
    processed_dirs: Dict[str, Path],
    file_list: List[str],
    root_dir: Path,
) -> str:
    """生成交付包内的可读说明页。"""
    lines: List[str] = []
    lines.append("=" * 70)
    lines.append("  字幕交付包说明")
    lines.append("=" * 70)
    lines.append(f"打包时间 : {datetime.now().strftime('%Y-%m-%d %H:%M:%S')}")
    lines.append(f"分组标识 : {key}")
    lines.append(f"打包模式 : {source} (原始/处理后/两者)")
    lines.append(f"按集分层 : {'是' if by_episode else '否'}")
    lines.append(f"总文件数 : {len(file_list)}")
    lines.append("")

    # 目录说明
    lines.append("-" * 70)
    lines.append("  目录说明")
    lines.append("-" * 70)
    lines.append("original/            → 原始字幕（未处理的源文件）")
    lines.append("processed/split/     → 拆分后的单语字幕（由拆分步骤生成）")
    lines.append("processed/glossaried/→ 经过术语表替换后的字幕（由术语替换步骤生成）")
    lines.append("manifest.json        → 交付清单（JSON 格式，含所有文件元数据）")
    lines.append("batch_report.json    → 交付回执（JSON 格式，含每步产出/跳过原因）")
    lines.append("README.txt           → 本说明文件")
    lines.append("")

    # 原始稿清单
    if source in ("original", "both"):
        lines.append("-" * 70)
        lines.append("  原始稿清单（按集数分组）")
        lines.append("-" * 70)
        ep_map: Dict[str, List[str]] = {}
        for sf in group:
            ep = f"E{sf.episode:02d}" if sf.episode else "other"
            ep_map.setdefault(ep, []).append(sf.path.name)
        for ep in sorted(ep_map.keys()):
            lines.append(f"[{ep}]")
            for nm in ep_map[ep]:
                lines.append(f"  - {nm}")
        lines.append("")

    # 处理稿清单
    if source in ("processed", "both") and processed_dirs:
        lines.append("-" * 70)
        lines.append("  处理稿清单（按阶段 × 集数分组）")
        lines.append("-" * 70)
        for dir_label, dir_path in processed_dirs.items():
            if not dir_path.is_dir():
                continue
            lines.append(f"[阶段: {dir_label}]")
            ep_map2: Dict[str, List[str]] = {}
            for p in dir_path.rglob("*"):
                if not p.is_file() or p.suffix.lower() not in (".srt", ".ass", ".ssa", ".vtt"):
                    continue
                ep = parse_episode(p.stem)
                ep_key = f"E{ep:02d}" if ep else "other"
                ep_map2.setdefault(ep_key, []).append(p.name)
            if not ep_map2:
                lines.append("  (无文件)")
                continue
            for ep in sorted(ep_map2.keys()):
                lines.append(f"  {ep}:")
                for nm in ep_map2[ep]:
                    lines.append(f"    - {nm}")
            lines.append("")

    # 成品索引
    lines.append("-" * 70)
    lines.append("  成品完整索引")
    lines.append("-" * 70)
    for f in sorted(file_list):
        lines.append(f"  {f}")
    lines.append("")

    lines.append("=" * 70)
    lines.append("  详细步骤/跳过原因请查阅 batch_report.json → steps")
    lines.append("=" * 70)
    lines.append("")
    return "\n".join(lines)


@click.group("pack")
def pack_grp() -> None:
    """打包交付压缩包。"""


@pack_grp.command("zip")
@click.argument("directory", type=click.Path(exists=True, file_okay=False))
@click.option("--output", "-o", type=click.Path(), default=None, help="输出目录")
@click.option("--group-by", type=click.Choice(["language", "version", "language_version", "all"]), default="language", show_default=True, help="分组方式")
@click.option("--source", type=click.Choice(["original", "processed", "both"]), default="original", show_default=True, help="打原始/处理后/两者")
@click.option("--by-episode", is_flag=True, default=False, help="按集数分子目录")
@click.option("--processed-dir", "processed_dirs", multiple=True, help="处理后文件目录（可多次指定）")
@click.option("--manifest", "manifest_path", type=click.Path(), default=None, help="交付清单文件路径")
@click.option("--report", "report_path", type=click.Path(), default=None, help="汇总报告文件路径")
@click.option("--overwrite", is_flag=True, default=False, help="覆盖已有压缩包")
@click.option("--season", type=int, default=None, help="按季筛选")
@click.option("--ep-start", type=int, default=None, help="起始集数")
@click.option("--ep-end", type=int, default=None, help="结束集数")
@click.option("--lang", "language", default=None, help="按语言筛选")
@click.option("--fmt", type=click.Choice(["srt", "ass", "vtt"]), default=None, help="按格式筛选")
def pack_zip(directory: str, output: str | None, group_by: str, source: str, by_episode: bool, processed_dirs: tuple[str, ...], manifest_path: str | None, report_path: str | None, overwrite: bool, season: int | None, ep_start: int | None, ep_end: int | None, language: str | None, fmt: str | None) -> None:
    """按语言和版本输出压缩包。"""
    root = Path(directory)
    out_dir = Path(output) if output else root / "delivery"
    files = scan_directory(root, recursive=True, fmt_filter=fmt)
    files = filter_range(files, season=season, ep_start=ep_start, ep_end=ep_end, language=language)
    if not files:
        click.echo("未找到字幕文件。")
        return
    p_dirs: Dict[str, Path] = {}
    for i, d in enumerate(processed_dirs):
        p_dirs[f"dir{i+1}"] = Path(d)
    m_path = Path(manifest_path) if manifest_path else None
    r_path = Path(report_path) if report_path else None
    results = pack_files(
        files, out_dir, root_dir=root, group_by=group_by, overwrite=overwrite,
        source=source, processed_dirs=p_dirs or None,
        manifest_path=m_path, report_path=r_path, by_episode=by_episode,
    )
    archived = sum(1 for r in results if not r.get("skipped"))
    skipped = sum(1 for r in results if r.get("skipped"))
    click.echo(f"\n共生成 {archived} 个压缩包，跳过 {skipped} 个，输出到 {out_dir}")
