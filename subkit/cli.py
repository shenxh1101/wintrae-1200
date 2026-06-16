from __future__ import annotations

import json
from pathlib import Path
from typing import Optional

import click

from . import __version__
from .config import load_all_jobs, save_template
from .scan import scan_grp
from .check import check_grp
from .merge import merge_grp
from .extract import extract_grp
from .pack import pack_grp
from .preflight import run_preflight
from .workflow import run_batch, run_jobs


@click.group()
@click.version_option(version=__version__, prog_name="subkit")
def root() -> None:
    """SubKit – 视频翻译团队批量字幕整理工具"""


@root.command("init-config")
@click.option("--output", "-o", type=click.Path(), default="subkit.json", show_default=True, help="配置文件输出路径")
def init_config(output: str) -> None:
    """生成批量任务配置模板。"""
    path = Path(output)
    save_template(path)
    click.echo(f"已生成配置模板: {path.resolve()}")


@root.command("preflight")
@click.argument("config", type=click.Path(exists=True, dir_okay=False))
@click.option("--job", "job_name", default=None, help="指定要预检的任务名（不指定则预检全部）")
def preflight_cmd(config: str, job_name: Optional[str]) -> None:
    """预检配置文件中的任务，检查源文件、术语表、同名冲突等。"""
    config_path = Path(config).resolve()
    config_dir = config_path.parent
    all_jobs = load_all_jobs(config_path)

    if not all_jobs:
        raise click.ClickException("配置文件中未找到任何任务。")

    if job_name:
        if job_name not in all_jobs:
            available = ", ".join(sorted(all_jobs.keys()))
            raise click.ClickException(f"未找到任务「{job_name}」。可用任务: {available}")
        jobs_to_check = {job_name: all_jobs[job_name]}
    else:
        jobs_to_check = all_jobs

    click.echo(f"* 预检 {len(jobs_to_check)} 个任务\n")

    total_errors = 0
    total_warnings = 0
    for name in sorted(jobs_to_check.keys()):
        cfg = jobs_to_check[name]
        result = run_preflight(cfg, config_dir=config_dir)
        status = "[PASS]" if result["passed"] else "[FAIL]"
        click.echo(f"{status} {name}")
        click.echo(f"    源目录: {result['source_dir']}")
        click.echo(f"    输出目录: {result['output_dir']}")
        click.echo(f"    匹配文件: {result['stats']['total_files']} 个")
        for issue in result["issues"]:
            icon = "x" if issue["severity"] == "error" else "!"
            click.echo(f"    [{icon}] {issue['category']}: {issue['message']}")
        total_errors += result["error_count"]
        total_warnings += result["warning_count"]
        click.echo()

    click.echo(f"共 {len(jobs_to_check)} 个任务，{total_errors} 个错误，{total_warnings} 个警告")
    if total_errors > 0:
        raise SystemExit(1)


@root.command("run")
@click.argument("config", type=click.Path(exists=True, dir_okay=False))
@click.option("--job", "job_name", default=None, help="指定要运行的任务名（不指定则运行全部）")
@click.option("--overwrite/--no-overwrite", "overwrite", default=None, help="覆盖配置中的 overwrite 设置")
@click.option("--preflight-only", is_flag=True, default=False, help="只运行预检，不执行实际任务")
@click.option("--fail-fast", is_flag=True, default=False, help="遇到失败立即停止（默认继续跑剩余任务）")
@click.option("--retry-from", "retry_from", default=None, type=click.Path(exists=True, dir_okay=False), help="从总览报告中读取失败任务并重跑（按任务级）")
@click.option("--resume-from", "resume_from", default=None, type=click.Path(exists=True, dir_okay=False), help="从单任务回执报告中恢复（按失败集数/文件增量补跑）")
@click.option("--overview-out", default=None, type=click.Path(), help="总览报告输出路径（默认保存到配置同目录 batch_overview.json）")
def run_cmd(config: str, job_name: Optional[str], overwrite: Optional[bool], preflight_only: bool, fail_fast: bool, retry_from: Optional[str], resume_from: Optional[str], overview_out: Optional[str]) -> None:
    """按配置文件串联执行 scan/check/extract/pack，产出汇总报告。"""
    config_path = Path(config).resolve()
    config_dir = config_path.parent
    all_jobs = load_all_jobs(config_path)

    if not all_jobs:
        raise click.ClickException("配置文件中未找到任何任务。")

    # 选要跑的 job + 准备恢复模式上下文
    prev_overview: Optional[Dict[str, Any]] = None
    resume_context: Dict[str, Dict[str, Any]] = {}  # job_name -> resume_report

    if resume_from:
        resume_path = Path(resume_from).resolve()
        try:
            single_report = json.loads(resume_path.read_text(encoding="utf-8-sig"))
        except Exception as e:
            raise click.ClickException(f"无法读取恢复报告: {resume_path} ({e})")
        job_name_from_report = single_report.get("job_name")
        if not job_name_from_report:
            raise click.ClickException(f"恢复报告缺少 job_name 字段，无法定位任务: {resume_path}")
        if job_name_from_report not in all_jobs:
            raise click.ClickException(f"恢复报告指向的任务「{job_name_from_report}」在当前配置中不存在")
        jobs_to_run = {job_name_from_report: all_jobs[job_name_from_report]}
        resume_context[job_name_from_report] = single_report
        click.echo(f"* 从单任务报告恢复，仅增量处理失败的集数/文件: {job_name_from_report}")
    elif retry_from:
        retry_path = Path(retry_from).resolve()
        try:
            prev_overview = json.loads(retry_path.read_text(encoding="utf-8-sig"))
        except Exception as e:
            raise click.ClickException(f"无法读取补跑报告: {retry_path} ({e})")
        failed_jobs = prev_overview.get("overall", {}).get("failed_jobs", [])
        if not failed_jobs:
            click.echo("报告中没有失败任务，无需补跑。")
            return
        missing = [j for j in failed_jobs if j not in all_jobs]
        if missing:
            raise click.ClickException(f"失败任务在当前配置中不存在: {', '.join(missing)}")
        jobs_to_run = {name: all_jobs[name] for name in failed_jobs}
        click.echo(f"* 从总览报告读取到 {len(failed_jobs)} 个失败任务，准备补跑：{', '.join(failed_jobs)}")
    elif job_name:
        if job_name not in all_jobs:
            available = ", ".join(sorted(all_jobs.keys()))
            raise click.ClickException(f"未找到任务「{job_name}」。可用任务: {available}")
        jobs_to_run = {job_name: all_jobs[job_name]}
    else:
        jobs_to_run = all_jobs

    # 覆盖 overwrite 设置
    for cfg in jobs_to_run.values():
        if overwrite is not None:
            cfg.overwrite = overwrite
        if preflight_only:
            cfg.steps = ["preflight"]

    # 所有情况统一走 run_jobs，保证总览文件一致生成
    overview = run_jobs(jobs_to_run, config_dir=config_dir, fail_fast=fail_fast, resume_context=resume_context)

    # 如果是补跑模式，把新结果合并进旧总览（更新失败项，保留原成功项）
    if prev_overview:
        overview = _merge_overview(prev_overview, overview)

    # 保存总览报告
    if overview_out:
        out_path = Path(overview_out).resolve()
    else:
        out_path = config_dir / "batch_overview.json"
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(json.dumps(overview, ensure_ascii=False, indent=2), encoding="utf-8")
    click.echo(f"\n总览报告已保存: {out_path}")

    if overview["overall"]["failed_count"] > 0:
        raise SystemExit(1)


def _merge_overview(old: Dict[str, Any], new: Dict[str, Any]) -> Dict[str, Any]:
    """把补跑后的新总览合并进旧总览：保留旧总览里原本就成功的任务，替换补跑过的任务。"""
    merged_jobs: Dict[str, Any] = {}
    # 先放旧的全部
    for name, info in old.get("jobs", {}).items():
        merged_jobs[name] = dict(info)
        merged_jobs[name].setdefault("_merged_from", "original")
    # 用新的覆盖补跑过的
    for name, info in new.get("jobs", {}).items():
        merged_jobs[name] = dict(info)
        merged_jobs[name]["_merged_from"] = "rerun"

    success = [n for n, r in merged_jobs.items() if r.get("status") == "success"]
    failed = [n for n, r in merged_jobs.items() if r.get("status") == "failed"]

    overall = {
        "started_at": old.get("overall", {}).get("started_at"),
        "finished_at": new.get("overall", {}).get("finished_at"),
        "duration_seconds": round(
            (old.get("overall", {}).get("duration_seconds", 0) or 0)
            + (new.get("overall", {}).get("duration_seconds", 0) or 0),
            2,
        ),
        "total_jobs": len(merged_jobs),
        "success_count": len(success),
        "failed_count": len(failed),
        "failed_jobs": failed,
        "success_jobs": success,
        "merged": True,
    }

    return {
        "type": "batch_overview",
        "overall": overall,
        "jobs": {name: merged_jobs[name] for name in sorted(merged_jobs.keys())},
    }


@root.command("list-jobs")
@click.argument("config", type=click.Path(exists=True, dir_okay=False))
def list_jobs(config: str) -> None:
    """列出配置文件中的所有任务。"""
    config_path = Path(config).resolve()
    all_jobs = load_all_jobs(config_path)
    if not all_jobs:
        click.echo("配置文件中未找到任何任务。")
        return
    click.echo(f"共 {len(all_jobs)} 个任务：\n")
    click.echo(f"{'名称':<20} {'源目录':<30} {'输出目录':<30} {'语言':<10} {'集数范围':<15}")
    click.echo("-" * 105)
    for name in sorted(all_jobs.keys()):
        cfg = all_jobs[name]
        ep_start = cfg.ep_start or "-"
        ep_end = cfg.ep_end or "-"
        ep_range = f"{ep_start}-{ep_end}" if ep_start != "-" or ep_end != "-" else "-"
        click.echo(f"{cfg.name:<20} {cfg.source_dir:<30} {cfg.output_dir:<30} {cfg.language or '-':<10} {ep_range:<15}")


root.add_command(scan_grp)
root.add_command(check_grp)
root.add_command(merge_grp)
root.add_command(extract_grp)
root.add_command(pack_grp)


if __name__ == "__main__":
    root()
