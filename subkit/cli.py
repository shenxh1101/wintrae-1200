from __future__ import annotations

import click

from . import __version__
from .scan import scan_grp
from .check import check_grp
from .merge import merge_grp
from .extract import extract_grp
from .pack import pack_grp


@click.group()
@click.version_option(version=__version__, prog_name="subkit")
def root() -> None:
    """SubKit – 视频翻译团队批量字幕整理工具"""


root.add_command(scan_grp)
root.add_command(check_grp)
root.add_command(merge_grp)
root.add_command(extract_grp)
root.add_command(pack_grp)


if __name__ == "__main__":
    root()
