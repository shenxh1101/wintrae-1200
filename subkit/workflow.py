from __future__ import annotations

import json
import time
from datetime import datetime
from pathlib import Path
from typing import Any, Dict, List, Optional

import click

from .config import BatchConfig, config_to_dict
from .check import check_empty, check_overlaps
from .extract import (
    _write_by_fmt,
    detect_bilingual,
    find_untranslated,
    generate_manifest,
    split_bilingual_smart,
)
from .glossary import apply_glossary, load_glossary
from .models import SubtitleEntry, SubtitleFile
from .naming import make_filename as _make_filename
from .pack import pack_files
from .scan import compute_stats, filter_range, scan_directory


def run_batch(cfg: BatchConfig, config_dir: Optional[Path] = None) -> Dict[str, Any]:
    start_time = time.time()
    cfg_dir = config_dir or Path.cwd()

    source_dir = (cfg_dir / cfg.source_dir).resolve() if not Path(cfg.source_dir).is_absolute() else Path(cfg.source_dir).resolve()
    output_root = (cfg_dir / cfg.output_dir).resolve() if not Path(cfg.output_dir).is_absolute() else Path(cfg.output_dir).resolve()
    output_root.mkdir(parents=True, exist_ok=True)

    report: Dict[str, Any] = {
        "job_name": cfg.name,
        "started_at": datetime.now().isoformat(timespec="seconds"),
        "source_dir": str(source_dir),
        "output_dir": str(output_root),
        "config": config_to_dict(cfg),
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

    step_counter = 0
    total_steps = len(cfg.steps)

    processed_dirs: Dict[str, Path] = {}

    # ---- scan step ----
    if "scan" in cfg.steps:
        step_counter += 1
        click.echo(f"\n[{step_counter}/{total_steps}] 扫描 {source_dir}")
        stats = compute_stats(files)
        scan_items: List[Dict[str, Any]] = []
        for sf, st in stats:
            rel_path = str(sf.path.resolve().relative_to(source_dir)).replace("\\", "/")
            scan_items.append({
                "file": rel_path,
                "language": sf.language,
                "season": sf.season,
                "episode": sf.episode,
                "entries": st["entries"],
                "chars": st["chars"],
                "duration_s": st["duration_s"],
                "status": "found",
            })
            click.echo(f"  - {rel_path} | lang={sf.language or '-'} S{sf.season or 0:02d}E{sf.episode or 0:02d} | chars={st['chars']}")
        report["steps"]["scan"] = {"items": scan_items, "produced": [], "skipped": []}

    # ---- check step ----
    if "check" in cfg.steps:
        step_counter += 1
        click.echo(f"\n[{step_counter}/{total_steps}] 校验字幕文件")
        check_items: List[Dict[str, Any]] = []
        for sf in files:
            overlaps = check_overlaps(sf.entries, tolerance_ms=cfg.check.overlap_tolerance_ms)
            empties = check_empty(sf.entries)
            issues = []
            if overlaps:
                issues.append({"type": "overlap", "count": len(overlaps)})
                click.echo(f"  [重叠] {sf.path.name}: {len(overlaps)} 处")
            if empties:
                issues.append({"type": "empty", "count": len(empties)})
                click.echo(f"  [空行] {sf.path.name}: {len(empties)} 条")
            check_items.append({"file": sf.path.name, "issues": issues, "status": "checked"})
        report["steps"]["check"] = {"items": check_items, "produced": [], "skipped": []}

    # ---- split step ----
    split_count = 0
    split_produced: List[Dict[str, str]] = []
    split_skipped: List[Dict[str, str]] = []
    if "split" in cfg.steps and cfg.split.enabled:
        step_counter += 1
        click.echo(f"\n[{step_counter}/{total_steps}] 拆分双语字幕")
        split_dir = output_root / "split"
        for sf in files:
            if not detect_bilingual(sf.entries):
                split_skipped.append({"file": sf.path.name, "reason": "单语文件，无需拆分"})
                click.echo(f"  [跳过-单语] {sf.path.name}")
                continue
            if cfg.split.smart:
                left, right = split_bilingual_smart(sf.entries, left_lang=cfg.split.left_lang, right_lang=cfg.split.right_lang)
            else:
                from .extract import split_bilingual
                left, right = split_bilingual(sf.entries)
            right_nonempty = [e for e in right if not e.is_empty()]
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
                split_skipped.append({"file": left_name, "reason": "目标文件已存在，未指定 overwrite"})
            else:
                _write_by_fmt(left, lp, sf.fmt)
                split_produced.append({"file": left_name, "source": sf.path.name})
            if right_nonempty:
                if rp.exists() and not cfg.overwrite:
                    split_skipped.append({"file": right_name, "reason": "目标文件已存在，未指定 overwrite"})
                else:
                    for i, e in enumerate(right_nonempty, 1):
                        e.index = i
                    _write_by_fmt(right_nonempty, rp, sf.fmt)
                    split_produced.append({"file": right_name, "source": sf.path.name})
            split_count += 1
            click.echo(f"  [拆分] {sf.path.name} → {left_name} + {right_name}")
        processed_dirs["split"] = split_dir
        report["steps"]["split"] = {"produced": split_produced, "skipped": split_skipped, "split_count": split_count}

    # ---- untranslated step ----
    untranslated_produced: List[Dict[str, str]] = []
    untranslated_skipped: List[Dict[str, str]] = []
    untranslated_count = 0
    if "untranslated" in cfg.steps:
        step_counter += 1
        click.echo(f"\n[{step_counter}/{total_steps}] 抽取未翻译条目")
        un_dir = output_root / "untranslated"
        for sf in files:
            un = find_untranslated(sf.entries)
            if not un:
                untranslated_skipped.append({"file": sf.path.name, "reason": "无缺译条目"})
                continue
            untranslated_count += len(un)
            base = _make_filename(
                show=sf.show, season=sf.season, episode=sf.episode,
                language=sf.language, version=sf.version, fmt=sf.fmt,
            )
            target_name = base.replace(f".{sf.fmt}", f"_untranslated.{sf.fmt}")
            target = un_dir / target_name
            if target.exists() and not cfg.overwrite:
                untranslated_skipped.append({"file": target_name, "reason": "目标文件已存在"})
            else:
                _write_by_fmt(un, target, sf.fmt)
                untranslated_produced.append({"file": target_name, "source": sf.path.name, "entries": len(un)})
            click.echo(f"  [缺译] {sf.path.name}: {len(un)} 条")
        report["steps"]["untranslated"] = {"produced": untranslated_produced, "skipped": untranslated_skipped, "total_entries": untranslated_count}

    # ---- glossary step ----
    glossary_produced: List[Dict[str, str]] = []
    glossary_skipped: List[Dict[str, str]] = []
    glossary_used = False
    if "glossary" in cfg.steps and cfg.glossary:
        glossary_path = (cfg_dir / cfg.glossary).resolve() if not Path(cfg.glossary).is_absolute() else Path(cfg.glossary).resolve()
        if glossary_path.is_file():
            step_counter += 1
            click.echo(f"\n[{step_counter}/{total_steps}] 应用术语表 {glossary_path}")
            pairs = load_glossary(glossary_path)
            g_dir = output_root / "glossaried"
            glossary_used = True
            for sf in files:
                for e in sf.entries:
                    e.text = apply_glossary(e.text, pairs, whole_word=cfg.glossary_whole_word)
                dest = g_dir / sf.path.name
                if dest.exists() and not cfg.overwrite:
                    glossary_skipped.append({"file": sf.path.name, "reason": "目标文件已存在"})
                else:
                    _write_by_fmt(sf.entries, dest, sf.fmt)
                    glossary_produced.append({"file": sf.path.name})
            click.echo(f"  共处理 {len(glossary_produced)} 个文件，跳过 {len(glossary_skipped)} 个")
            processed_dirs["glossaried"] = g_dir
            report["steps"]["glossary"] = {"pairs": len(pairs), "produced": glossary_produced, "skipped": glossary_skipped}
        else:
            step_counter += 1
            glossary_skipped.append({"file": str(glossary_path), "reason": "术语表文件未找到"})
            click.echo(f"\n[{step_counter}/{total_steps}] 术语表未找到: {glossary_path}，跳过")
            report["steps"]["glossary"] = {"pairs": 0, "produced": [], "skipped": glossary_skipped}

    # ---- manifest step ----
    manifest_path: Path | None = None
    manifest_produced: List[str] = []
    if "manifest" in cfg.steps:
        step_counter += 1
        click.echo(f"\n[{step_counter}/{total_steps}] 生成交付清单")
        manifest_path = output_root / "manifest.json"
        generate_manifest(files, manifest_path, base_dir=source_dir)
        manifest_produced.append(str(manifest_path))
        click.echo(f"  清单位置: {manifest_path}")
        report["steps"]["manifest"] = {"produced": manifest_produced, "skipped": []}

    # ---- pack step ----
    pack_results: List[Dict[str, Any]] = []
    if "pack" in cfg.steps and cfg.pack.enabled:
        step_counter += 1
        click.echo(f"\n[{step_counter}/{total_steps}] 打包交付压缩包")
        pack_dir = output_root / "archives"
        report_path_tmp = output_root / cfg.report_name
        pack_results = pack_files(
            files, pack_dir, root_dir=source_dir,
            group_by=cfg.pack.group_by, overwrite=cfg.overwrite,
            source=cfg.pack.source,
            processed_dirs=processed_dirs or None,
            manifest_path=manifest_path,
            report_path=report_path_tmp if report_path_tmp.is_file() else None,
        )
        for pr in pack_results:
            if pr.get("skipped"):
                click.echo(f"  [跳过] {pr['archive']}: {pr.get('reason', '')}")
        report["steps"]["pack"] = {
            "source_mode": cfg.pack.source,
            "archives": [
                {
                    "path": pr["archive"],
                    "skipped": pr.get("skipped", False),
                    "skip_reason": pr.get("reason", ""),
                    "contents": pr.get("contents", []),
                }
                for pr in pack_results
            ],
        }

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
        "pack_source": cfg.pack.source,
    }
    report["finished_at"] = datetime.now().isoformat(timespec="seconds")
    report["duration_seconds"] = round(time.time() - start_time, 2)

    report_path = output_root / cfg.report_name
    report_path.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    click.echo(f"\n[完成] 任务「{cfg.name}」已执行，总耗时 {report['duration_seconds']}s")
    click.echo(f"       汇总报告: {report_path}")
    return report
