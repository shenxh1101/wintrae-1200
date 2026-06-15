from __future__ import annotations

from pathlib import Path

import click

from . import __version__
from .config import load_all_jobs, save_template
from .scan import scan_grp
from .check import check_grp
from .merge import merge_grp
from .extract import extract_grp
from .pack import pack_grp
from .workflow import run_batch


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


@root.command("run")
@click.argument("config", type=click.Path(exists=True, dir_okay=False))
@click.option("--job", "job_name", default=None, help="指定要运行的任务名（不指定则运行全部）")
@click.option("--overwrite/--no-overwrite", "overwrite", default=None, help="覆盖配置中的 overwrite 设置")
def run_cmd(config: str, job_name: str | None, overwrite: bool | None) -> None:
    """按配置文件串联执行 scan/check/extract/pack，产出汇总报告。"""
    config_path = Path(config).resolve()
    config_dir = config_path.parent
    all_jobs = load_all_jobs(config_path)

    if not all_jobs:
        raise click.ClickException("配置文件中未找到任何任务。")

    if job_name:
        if job_name not in all_jobs:
            available = ", ".join(sorted(all_jobs.keys()))
            raise click.ClickException(f"未找到任务「{job_name}」。可用任务: {available}")
        cfg = all_jobs[job_name]
        if overwrite is not None:
            cfg.overwrite = overwrite
        click.echo(f"▶ 运行任务: {cfg.name}")
        run_batch(cfg, config_dir=config_dir)
    else:
        click.echo(f"▶ 发现 {len(all_jobs)} 个任务，依次执行：")
        for name in sorted(all_jobs.keys()):
            cfg = all_jobs[name]
            if overwrite is not None:
                cfg.overwrite = overwrite
            click.echo(f"\n{'='*60}")
            click.echo(f"▶ 任务: {cfg.name}")
            click.echo(f"{'='*60}")
            run_batch(cfg, config_dir=config_dir)
        click.echo(f"\n{'='*60}")
        click.echo(f"全部 {len(all_jobs)} 个任务执行完毕。")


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
    click.echo(f"{'名称':<20} {'源目录':<30} {'输出目录':<30} {'语言':<10}")
    click.echo("-" * 90)
    for name in sorted(all_jobs.keys()):
        cfg = all_jobs[name]
        click.echo(f"{cfg.name:<20} {cfg.source_dir:<30} {cfg.output_dir:<30} {cfg.language or '-':<10}")


root.add_command(scan_grp)
root.add_command(check_grp)
root.add_command(merge_grp)
root.add_command(extract_grp)
root.add_command(pack_grp)


if __name__ == "__main__":
    root()
