from __future__ import annotations

import json
import time
from datetime import datetime
from pathlib import Path
from typing import Any, Dict, List

import click

from .config import BatchConfig
from .check import check_empty, check_overlaps
from .extract import (
    _write_by_fmt,
    detect_bilingual,
    find_untranslated,
    generate_manifest,
    make_filename,
    split_bilingual,
)
from .glossary import apply_glossary, load_glossary
from .models import SubtitleEntry, SubtitleFile
from .naming import make_filename as _make_filename
from .pack import pack_files
from .scan import compute_stats, filter_range, scan_directory


def run_batch(cfg: BatchConfig) -> Dict[str, Any]:
    start_time = time.time()
    source_dir = Path(cfg.source_dir).resolve()
    output_root = Path(cfg.output_dir).resolve()
    output_root.mkdir(parents=True, exist_ok=True)

    report: Dict[str, Any] = {
        "started_at": datetime.now().isoformat(timespec="seconds"),
        "source_dir": str(source_dir),
        "output_dir": str(output_root),
        "config": _config_to_dict(cfg),
        "steps": {},
        "summary": {},
    }

    if not source_dir.is_dir():
        raise click.ClickException(f"source_dir 不存在或不是目录: {source_dir}")

    all_files = scan_directory(source_dir, recursive=cfg.recursive, fmt_filter=cfg.fmt)
    files = filter_range(
        all_files,
        season=cfg.season,
        ep_start=cfg.ep_start,
        ep_end=cfg.ep_end,
        language=cfg.language,
    )
    report["total_input_files"] = len(files)

    # ---- scan step ----
    if "scan" in cfg.steps or not cfg.steps:
        click.echo(f"\n[1/7] 扫描 {source_dir}")
        stats = compute_stats(files)
        scan_results: List[Dict[str, Any]] = []
        for sf, st in stats:
            rel_path = str(sf.path.resolve().relative_to(source_dir)).replace("\\", "/")
            scan_results.append({
                "file": rel_path,
                "language": sf.language,
                "season": sf.season,
                "episode": sf.episode,
                **st,
            })
            click.echo(f"  - {rel_path} | lang={sf.language or '-'} S{sf.season or 0:02d}E{sf.episode or 0:02d} | chars={st['chars']} entries={st['entries']}")
        report["steps"]["scan"] = {"results": scan_results}

    # ---- check step ----
    if "check" in cfg.steps:
        click.echo("\n[2/7] 校验字幕文件")
        overlap_issues = 0
        empty_issues = 0
        check_details: List[Dict[str, Any]] = []
        for sf in files:
            overlaps = check_overlaps(sf.entries, tolerance_ms=cfg.check.overlap_tolerance_ms)
            empties = check_empty(sf.entries)
            if overlaps:
                overlap_issues += len(overlaps)
                click.echo(f"  [重叠] {sf.path.name}: {len(overlaps)} 处")
            if empties:
                empty_issues += len(empties)
                click.echo(f"  [空行] {sf.path.name}: {len(empties)} 条")
            check_details.append({
                "file": sf.path.name,
                "overlap_count": len(overlaps),
                "empty_entry_count": len(empties),
            })
        report["steps"]["check"] = {
            "total_overlap_issues": overlap_issues,
            "total_empty_issues": empty_issues,
            "details": check_details,
        }

    # ---- split step (bilingual → monolingual) ----
    split_outputs: Dict[str, List[Path]] = {"left": [], "right": []}
    split_count = 0
    if "split" in cfg.steps and cfg.split.enabled:
        click.echo("\n[3/7] 拆分双语字幕")
        split_dir = output_root / "split"
        for sf in files:
            if not detect_bilingual(sf.entries, separator=cfg.split.separator):
                continue
            left, right = split_bilingual(sf.entries, separator=cfg.split.separator)
            left_name = _make_filename(
                show=sf.show, season=sf.season, episode=sf.episode,
                language=cfg.split.left_lang, version=sf.version, fmt=sf.fmt,
            )
            right_name = _make_filename(
                show=sf.show, season=sf.season, episode=sf.episode,
                language=cfg.split.right_lang, version=sf.version, fmt=sf.fmt,
            )
            lp = split_dir / left_name
            rp = split_dir / right_name
            if lp.exists() and not cfg.overwrite:
                click.echo(f"  [跳过] {lp} 已存在")
            else:
                _write_by_fmt(left, lp, sf.fmt)
                split_outputs["left"].append(lp)
            right_nonempty = [e for e in right if not e.is_empty()]
            if right_nonempty:
                if rp.exists() and not cfg.overwrite:
                    click.echo(f"  [跳过] {rp} 已存在")
                else:
                    for i, e in enumerate(right_nonempty, 1):
                        e.index = i
                    _write_by_fmt(right_nonempty, rp, sf.fmt)
                    split_outputs["right"].append(rp)
            split_count += 1
            click.echo(f"  [拆分] {sf.path.name} → {left_name} + {right_name}")
        report["steps"]["split"] = {
            "split_count": split_count,
            "left_files": [str(p) for p in split_outputs["left"]],
            "right_files": [str(p) for p in split_outputs["right"]],
        }

    # ---- untranslated step ----
    untranslated_count = 0
    untranslated_files: List[str] = []
    if "untranslated" in cfg.steps:
        click.echo("\n[4/7] 抽取未翻译条目")
        un_dir = output_root / "untranslated"
        for sf in files:
            un = find_untranslated(sf.entries)
            if not un:
                continue
            untranslated_count += len(un)
            base = _make_filename(
                show=sf.show, season=sf.season, episode=sf.episode,
                language=sf.language, version=sf.version, fmt=sf.fmt,
            )
            target_name = base.replace(f".{sf.fmt}", f"_untranslated.{sf.fmt}")
            target = un_dir / target_name
            if target.exists() and not cfg.overwrite:
                click.echo(f"  [跳过] {target} 已存在")
            else:
                _write_by_fmt(un, target, sf.fmt)
                untranslated_files.append(str(target))
            click.echo(f"  [缺译] {sf.path.name}: {len(un)} 条")
        report["steps"]["untranslated"] = {
            "total_untranslated_entries": untranslated_count,
            "files": untranslated_files,
        }

    # ---- glossary step ----
    glossary_used = False
    if "glossary" in cfg.steps and cfg.glossary:
        glossary_path = Path(cfg.glossary)
        if glossary_path.is_file():
            click.echo(f"\n[5/7] 应用术语表 {glossary_path}")
            pairs = load_glossary(glossary_path)
            g_dir = output_root / "glossaried"
            glossary_used = True
            processed: List[str] = []
            for sf in files:
                for e in sf.entries:
                    e.text = apply_glossary(e.text, pairs, whole_word=cfg.glossary_whole_word)
                dest = g_dir / sf.path.name
                if dest.exists() and not cfg.overwrite:
                    click.echo(f"  [跳过] {dest} 已存在")
                else:
                    _write_by_fmt(sf.entries, dest, sf.fmt)
                    processed.append(str(dest))
            click.echo(f"  共处理 {len(processed)} 个文件")
            report["steps"]["glossary"] = {
                "pairs": len(pairs),
                "files": processed,
            }
        else:
            click.echo(f"\n[5/7] 术语表未找到: {glossary_path}，跳过")

    # ---- manifest step ----
    manifest_path: Path | None = None
    if "manifest" in cfg.steps:
        click.echo("\n[6/7] 生成交付清单")
        manifest_path = output_root / "manifest.json"
        generate_manifest(files, manifest_path)
        click.echo(f"  清单位置: {manifest_path}")
        report["steps"]["manifest"] = {"path": str(manifest_path)}

    # ---- pack step ----
    if "pack" in cfg.steps and cfg.pack.enabled:
        click.echo("\n[7/7] 打包交付压缩包")
        pack_dir = output_root / "archives"
        archives = pack_files(
            files, pack_dir, root_dir=source_dir,
            group_by=cfg.pack.group_by, overwrite=cfg.overwrite,
        )
        report["steps"]["pack"] = {"archives": [str(p) for p in archives]}

    # ---- summary ----
    total_chars = sum(sf.total_chars for sf in files)
    total_duration_s = round(sum(sf.total_duration_ms for sf in files) / 1000, 2)
    languages = sorted({sf.language or "unknown" for sf in files})
    episodes = sorted({f.episode for f in files if f.episode is not None})
    report["summary"] = {
        "total_files": len(files),
        "total_characters": total_chars,
        "total_duration_seconds": total_duration_s,
        "languages": languages,
        "episodes": episodes,
        "split_count": split_count,
        "untranslated_entries": untranslated_count,
        "glossary_applied": glossary_used,
    }
    report["finished_at"] = datetime.now().isoformat(timespec="seconds")
    report["duration_seconds"] = round(time.time() - start_time, 2)

    # ---- 写报告文件 ----
    report_path = output_root / cfg.report_name
    report_path.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    click.echo(f"\n[完成] 批量任务已执行，总耗时 {report['duration_seconds']}s")
    click.echo(f"       汇总报告: {report_path}")
    return report


def _config_to_dict(cfg: BatchConfig) -> Dict[str, Any]:
    return {
        "source_dir": cfg.source_dir,
        "output_dir": cfg.output_dir,
        "season": cfg.season,
        "ep_start": cfg.ep_start,
        "ep_end": cfg.ep_end,
        "language": cfg.language,
        "fmt": cfg.fmt,
        "glossary": cfg.glossary,
        "glossary_whole_word": cfg.glossary_whole_word,
        "overwrite": cfg.overwrite,
        "recursive": cfg.recursive,
        "steps": cfg.steps,
        "split": cfg.split.__dict__,
        "check": cfg.check.__dict__,
        "pack": cfg.pack.__dict__,
    }
