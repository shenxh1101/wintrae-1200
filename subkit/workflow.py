from __future__ import annotations

import json
import time
import traceback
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
from .naming import make_filename as _make_filename, parse_episode
from .pack import pack_files
from .preflight import run_preflight
from .scan import compute_stats, filter_range, scan_directory


def run_batch(cfg: BatchConfig, config_dir: Optional[Path] = None, fail_fast: bool = True, resume_report: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
    """跑单个任务。

    fail_fast=False 时捕获异常并写入报告，不向外抛出。
    resume_report 传入上次的单任务报告时，仅处理其中失败/未完成的集数/文件，
    并将之前已成功的产出合并到新报告中。
    """
    start_time = time.time()
    cfg_dir = config_dir or Path.cwd()

    report: Dict[str, Any] = {
        "job_name": cfg.name,
        "status": "running",
        "started_at": datetime.now().isoformat(timespec="seconds"),
        "finished_at": None,
        "duration_seconds": 0,
        "error": None,
        "failed_step": None,
        "config": config_to_dict(cfg),
        "steps": {},
        "summary": {},
    }

    try:
        _run_batch_inner(cfg, cfg_dir, report, resume_report=resume_report)
        report["status"] = "success"
    except Exception as e:
        report["status"] = "failed"
        report["error"] = str(e)
        report["traceback"] = traceback.format_exc()
        if fail_fast:
            raise
        click.echo(f"  [失败] 任务「{cfg.name}」执行失败: {e}")
    finally:
        report["finished_at"] = datetime.now().isoformat(timespec="seconds")
        report["duration_seconds"] = round(time.time() - start_time, 2)
        _save_report(cfg, cfg_dir, report)

    return report


def _run_batch_inner(cfg: BatchConfig, cfg_dir: Path, report: Dict[str, Any], resume_report: Optional[Dict[str, Any]] = None) -> None:
    source_dir = (cfg_dir / cfg.source_dir).resolve() if not Path(cfg.source_dir).is_absolute() else Path(cfg.source_dir).resolve()
    output_root = (cfg_dir / cfg.output_dir).resolve() if not Path(cfg.output_dir).is_absolute() else Path(cfg.output_dir).resolve()
    output_root.mkdir(parents=True, exist_ok=True)

    report["source_dir"] = str(source_dir)
    report["output_dir"] = str(output_root)

    if resume_report:
        resume_info = _extract_resume_scope(resume_report)
        report["resumed_from"] = resume_info
    else:
        resume_info = None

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

    # 恢复模式：只处理上次未成功的集数/文件
    if resume_info and resume_info["scope_type"] != "all":
        if resume_info["scope_type"] == "episodes":
            keep_eps = set(resume_info["episodes"])
            files = [f for f in files if f.episode in keep_eps]
            click.echo(f"  [恢复模式] 仅处理失败集数: {sorted(keep_eps)}")
        elif resume_info["scope_type"] == "files":
            keep_names = set(resume_info["files"])
            files = [f for f in files if f.path.name in keep_names]
            click.echo(f"  [恢复模式] 仅处理失败文件: {sorted(keep_names)}")
        # 恢复模式：已存在的成品默认跳过
        cfg.overwrite = False

    report["total_input_files"] = len(files)

    step_counter = 0
    total_steps = len(cfg.steps)

    processed_dirs: Dict[str, Path] = {}

    # ---- preflight step ----
    if "preflight" in cfg.steps:
        step_counter += 1
        click.echo(f"\n[{step_counter}/{total_steps}] 运行预检")
        pf = run_preflight(cfg, config_dir=cfg_dir)
        report["steps"]["preflight"] = pf
        for issue in pf["issues"]:
            sev = issue["severity"]
            if sev == "error":
                click.echo(f"  x [错误] {issue['message']}")
            elif sev == "warning":
                click.echo(f"  ! [警告] {issue['message']}")
            else:
                click.echo(f"  . [信息] {issue['message']}")
        if not pf["passed"]:
            raise click.ClickException(f"预检未通过（{pf['error_count']} 个错误，{pf['warning_count']} 个警告）")
        click.echo(f"  OK 预检通过（{pf['error_count']} 个错误，{pf['warning_count']} 个警告）")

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
        report["failed_step"] = "scan"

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
        report["failed_step"] = "check"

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
        report["failed_step"] = "split"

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
        report["failed_step"] = "untranslated"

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
        report["failed_step"] = "glossary"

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
        report["failed_step"] = "manifest"

    # ---- pack step ----
    pack_results: List[Dict[str, Any]] = []
    if "pack" in cfg.steps and cfg.pack.enabled:
        step_counter += 1
        click.echo(f"\n[{step_counter}/{total_steps}] 打包交付压缩包")
        pack_dir = output_root / "archives"
        report_path_tmp = output_root / cfg.report_name

        # 先写一份草稿版报告（含前置步骤结果 + 预估 summary），让打包时能把报告放进 zip
        _prefill_summary(report, files, split_count, untranslated_count, glossary_used, cfg, 0)
        report["status"] = "running"
        report["steps"]["pack"] = {"source_mode": cfg.pack.source, "by_episode": cfg.pack.by_episode, "archives": []}
        report_path_tmp.parent.mkdir(parents=True, exist_ok=True)
        report_path_tmp.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")

        pack_results = pack_files(
            files, pack_dir, root_dir=source_dir,
            group_by=cfg.pack.group_by, overwrite=cfg.overwrite,
            source=cfg.pack.source,
            processed_dirs=processed_dirs or None,
            manifest_path=manifest_path,
            report_path=report_path_tmp,
            by_episode=cfg.pack.by_episode,
        )
        for pr in pack_results:
            if pr.get("skipped"):
                click.echo(f"  [跳过] {pr['archive']}: {pr.get('reason', '')}")
        report["steps"]["pack"] = {
            "source_mode": cfg.pack.source,
            "by_episode": cfg.pack.by_episode,
            "archives": [
                {
                    "path": pr["archive"],
                    "skipped": pr.get("skipped", False),
                    "skip_reason": pr.get("reason", ""),
                    "file_count": len(pr.get("contents", [])),
                    "contents": pr.get("contents", []),
                }
                for pr in pack_results
            ],
        }
        report["failed_step"] = "pack"

    # ---- summary ----
    archive_count = sum(1 for pr in pack_results if not pr.get("skipped"))
    _prefill_summary(report, files, split_count, untranslated_count, glossary_used, cfg, archive_count)
    report["failed_step"] = None


def _prefill_summary(report: Dict[str, Any], files: List[Any], split_count: int, untranslated_count: int, glossary_used: bool, cfg: BatchConfig, archive_count: int) -> None:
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
        "archive_count": archive_count,
    }


def _extract_resume_scope(prev_report: Dict[str, Any]) -> Dict[str, Any]:
    """从上一次任务报告中提取需要重新跑的范围。

    返回:
        {
            "scope_type": "all" | "episodes" | "files" | "none",
            "failed_step": str,
            "reason": str,
            "episodes": List[int],   # 若 scope_type=episodes
            "files": List[str],      # 若 scope_type=files
        }
    """
    base = {
        "scope_type": "all",
        "failed_step": prev_report.get("failed_step"),
        "reason": prev_report.get("error", "未知错误"),
    }
    status = prev_report.get("status")
    if status == "success":
        base["scope_type"] = "none"
        base["reason"] = "上次任务已成功，无需恢复"
        return base

    failed_step = prev_report.get("failed_step")
    if not failed_step:
        base["reason"] = prev_report.get("error", "无法定位失败步骤，全量重跑")
        return base

    steps = prev_report.get("steps", {})
    summary = prev_report.get("summary", {})

    # 拆分/术语/缺译：逐文件处理，可以精确到文件/集数
    if failed_step in ("split", "glossary", "untranslated"):
        step_data = steps.get(failed_step, {})
        produced = step_data.get("produced", [])
        skipped = step_data.get("skipped", [])
        all_episodes = set(summary.get("episodes", []))

        # 对 split/glossary：已成功的 produced 里的 source 对应的集数不用再跑
        completed_sources: set[str] = set()
        completed_eps: set[int] = set()
        for p in produced:
            src = p.get("source") or p.get("file")
            if src:
                completed_sources.add(src)
                ep = parse_episode(Path(src).stem)
                if ep:
                    completed_eps.add(ep)
        for s in skipped:
            src = s.get("file")
            reason = s.get("reason", "")
            # 跳过但有合理原因的（非失败）也算完成
            if "已存在" in reason or "无需拆分" in reason or "无缺译" in reason:
                if src:
                    completed_sources.add(src)
                    ep = parse_episode(Path(src).stem)
                    if ep:
                        completed_eps.add(ep)

        remaining_eps = all_episodes - completed_eps
        if remaining_eps:
            base["scope_type"] = "episodes"
            base["episodes"] = sorted(remaining_eps)
            base["reason"] = f"步骤「{failed_step}」上次失败，{len(remaining_eps)} 集未完成"
        else:
            base["scope_type"] = "none"
            base["reason"] = f"步骤「{failed_step}」的文件已全部完成，无需恢复（但可能需要重跑后续步骤）"
        return base

    # scan/check/preflight/manifest：在很前面的步骤失败，全量重跑
    if failed_step in ("scan", "check", "preflight", "manifest"):
        base["reason"] = f"步骤「{failed_step}」失败，需全量重跑"
        return base

    # pack：打包失败，之前步骤都完成了，只需重跑 pack
    if failed_step == "pack":
        base["scope_type"] = "all"
        base["reason"] = f"步骤「{failed_step}」失败，之前步骤已完成，重跑时会跳过已有成品"
        return base

    return base


def _save_report(cfg: BatchConfig, cfg_dir: Path, report: Dict[str, Any]) -> None:
    output_root = (cfg_dir / cfg.output_dir).resolve() if not Path(cfg.output_dir).is_absolute() else Path(cfg.output_dir).resolve()
    output_root.mkdir(parents=True, exist_ok=True)
    report_path = output_root / cfg.report_name
    report_path.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    report["report_path"] = str(report_path)
    if report["status"] == "success":
        click.echo(f"\n[完成] 任务「{cfg.name}」已执行，总耗时 {report['duration_seconds']}s")
    else:
        click.echo(f"\n[失败] 任务「{cfg.name}」执行失败，总耗时 {report['duration_seconds']}s")
    click.echo(f"       报告: {report_path}")


def run_jobs(jobs: Dict[str, BatchConfig], config_dir: Optional[Path] = None, fail_fast: bool = False, resume_context: Optional[Dict[str, Dict[str, Any]]] = None) -> Dict[str, Any]:
    """串行跑多个任务，返回总览报告。包含每个 job 的结果和汇总表。

    resume_context: { job_name: resume_report }  传入后对应的 job 会以增量恢复模式执行。
    """
    cfg_dir = config_dir or Path.cwd()
    overall_start = time.time()
    job_results: Dict[str, Dict[str, Any]] = {}
    resume_context = resume_context or {}

    click.echo(f"* 发现 {len(jobs)} 个任务，依次执行：")
    for idx, name in enumerate(sorted(jobs.keys()), 1):
        cfg = jobs[name]
        click.echo(f"\n{'='*60}")
        click.echo(f"[{idx}/{len(jobs)}] 任务: {cfg.name}")
        click.echo(f"{'='*60}")
        resume_report = resume_context.get(name)
        result = run_batch(cfg, config_dir=cfg_dir, fail_fast=fail_fast, resume_report=resume_report)
        job_results[name] = result

    # 总览
    success = [n for n, r in job_results.items() if r["status"] == "success"]
    failed = [n for n, r in job_results.items() if r["status"] == "failed"]
    overall = {
        "started_at": job_results[next(iter(sorted(job_results.keys())))]["started_at"] if job_results else None,
        "finished_at": datetime.now().isoformat(timespec="seconds"),
        "duration_seconds": round(time.time() - overall_start, 2),
        "total_jobs": len(job_results),
        "success_count": len(success),
        "failed_count": len(failed),
        "failed_jobs": failed,
        "success_jobs": success,
    }

    overview_report = {
        "type": "batch_overview",
        "overall": overall,
        "jobs": {
            name: _summarize_job(name, job_results[name])
            for name in sorted(job_results.keys())
        },
    }

    # 打印总览表
    _print_overview_table(overview_report)

    return overview_report


def _summarize_job(name: str, result: Dict[str, Any]) -> Dict[str, Any]:
    """从单个 job 报告里提取总览需要的字段。"""
    summary = result.get("summary", {})
    steps = result.get("steps", {})
    cfg = result.get("config", {})

    # 交付清单路径
    manifest_step = steps.get("manifest", {})
    manifest_paths = [p for p in manifest_step.get("produced", []) if isinstance(p, str)]

    # 压缩包路径
    pack_step = steps.get("pack", {})
    archives = []
    for a in pack_step.get("archives", []):
        if not a.get("skipped"):
            archives.append({
                "path": a["path"],
                "file_count": a.get("file_count", 0),
                "contents_preview": a.get("contents", [])[:5],
            })

    # 拆分产物清单
    split_step = steps.get("split", {})
    split_produced = split_step.get("produced", [])
    split_skipped = split_step.get("skipped", [])

    # 术语替换产物清单
    glossary_step = steps.get("glossary", {})
    glossary_produced = glossary_step.get("produced", [])
    glossary_skipped = glossary_step.get("skipped", [])

    # 未翻译条目清单
    untranslated_step = steps.get("untranslated", {})
    untranslated_produced = untranslated_step.get("produced", [])

    # 集数范围
    eps = summary.get("episodes", [])
    if eps:
        ep_range = f"E{min(eps):02d}-E{max(eps):02d}"
    else:
        ep_range = "-"

    return {
        "status": result.get("status", "unknown"),
        "error": result.get("error"),
        "failed_step": result.get("failed_step"),
        "source_dir": result.get("source_dir", ""),
        "output_dir": result.get("output_dir", ""),
        "config": {
            "language_filter": cfg.get("language"),
            "season": cfg.get("season"),
            "ep_start": cfg.get("ep_start"),
            "ep_end": cfg.get("ep_end"),
            "fmt": cfg.get("fmt"),
            "glossary": cfg.get("glossary"),
        },
        "language": summary.get("languages", []),
        "season": summary.get("season"),
        "episodes": eps,
        "episode_range": ep_range,
        "total_files": summary.get("total_files", 0),
        "total_characters": summary.get("total_characters", 0),
        "total_duration_seconds": summary.get("total_duration_seconds", 0),
        "archive_count": summary.get("archive_count", 0),
        "archives": archives,
        "manifest_paths": manifest_paths,
        "report_path": result.get("report_path", ""),
        "deliverables": {
            "split": {
                "produced_count": len(split_produced),
                "skipped_count": len(split_skipped),
                "produced": split_produced,
                "skipped": split_skipped,
            },
            "glossary": {
                "produced_count": len(glossary_produced),
                "skipped_count": len(glossary_skipped),
                "produced": glossary_produced,
                "skipped": glossary_skipped,
            },
            "untranslated": {
                "produced_count": len(untranslated_produced),
                "produced": untranslated_produced,
            },
        },
        "duration_seconds": result.get("duration_seconds", 0),
    }


def _print_overview_table(overview: Dict[str, Any]) -> None:
    click.echo(f"\n{'='*80}")
    click.echo("  批处理总览")
    click.echo(f"{'='*80}")
    o = overview["overall"]
    click.echo(f"  任务总数: {o['total_jobs']}   成功: {o['success_count']}   失败: {o['failed_count']}")
    click.echo(f"  总耗时: {o['duration_seconds']}s")
    if o["failed_jobs"]:
        click.echo(f"  失败任务: {', '.join(o['failed_jobs'])}")
    click.echo()

    click.echo(f"{'任务名':<20} {'状态':<10} {'输入文件':>6} {'字符数':>10} {'压缩包':>5} {'语言':<15} {'集数范围':<15} {'耗时(s)':>8}")
    click.echo("-" * 102)
    for name, info in overview["jobs"].items():
        status = info["status"]
        status_str = "[OK] 成功" if status == "success" else ("[FAIL] 失败" if status == "failed" else status)
        files = info["total_files"]
        chars = info["total_characters"]
        archives = info["archive_count"]
        langs = ", ".join(info["language"]) if info["language"] else "-"
        eps = info["episodes"]
        if eps:
            ep_range = f"E{min(eps):02d}-E{max(eps):02d}"
        else:
            ep_range = "-"
        dur = info["duration_seconds"]
        click.echo(f"{name:<20} {status_str:<10} {files:>6} {chars:>10} {archives:>5} {langs:<15} {ep_range:<15} {dur:>8}")

    click.echo(f"\n{'='*80}")
    if o["failed_count"] == 0:
        click.echo("  [OK] 全部任务完成")
    else:
        click.echo(f"  [!] 有 {o['failed_count']} 个任务失败，可使用 --retry-from 补跑失败任务")
    click.echo(f"{'='*80}")
