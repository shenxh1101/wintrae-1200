from __future__ import annotations

from pathlib import Path

import click

from . import __version__
from .config import BatchConfig, load_config, save_template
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
@click.option("--overwrite/--no-overwrite", "overwrite", default=None, help="覆盖配置中的 overwrite 设置")
def run_cmd(config: str, overwrite: bool | None) -> None:
    """按配置文件串联执行 scan/check/extract/pack，产出汇总报告。"""
    cfg = load_config(Path(config))
    if overwrite is not None:
        cfg.overwrite = overwrite
    run_batch(cfg)


root.add_command(scan_grp)
root.add_command(check_grp)
root.add_command(merge_grp)
root.add_command(extract_grp)
root.add_command(pack_grp)


if __name__ == "__main__":
    root()
