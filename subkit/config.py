from __future__ import annotations

import json
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, List, Optional


@dataclass
class BatchConfig:
    source_dir: str = ""
    output_dir: str = ""
    season: Optional[int] = None
    ep_start: Optional[int] = None
    ep_end: Optional[int] = None
    language: Optional[str] = None
    fmt: Optional[str] = None
    glossary: Optional[str] = None
    glossary_whole_word: bool = False
    overwrite: bool = False
    recursive: bool = True
    split: "SplitConfig" = field(default_factory=lambda: SplitConfig())
    check: "CheckConfig" = field(default_factory=lambda: CheckConfig())
    pack: "PackConfig" = field(default_factory=lambda: PackConfig())
    steps: List[str] = field(default_factory=lambda: ["scan", "check", "split", "untranslated", "glossary", "manifest", "pack"])
    report_name: str = "batch_report.json"


@dataclass
class SplitConfig:
    enabled: bool = True
    left_lang: str = "en"
    right_lang: str = "zh-CN"
    separator: str = "\n"


@dataclass
class CheckConfig:
    enabled: bool = True
    overlap_tolerance_ms: int = 0


@dataclass
class PackConfig:
    enabled: bool = True
    group_by: str = "language"


def load_config(path: Path) -> BatchConfig:
    raw = json.loads(path.read_text(encoding="utf-8-sig"))
    cfg = BatchConfig()
    cfg.source_dir = raw.get("source_dir", cfg.source_dir)
    cfg.output_dir = raw.get("output_dir", cfg.output_dir)
    cfg.season = raw.get("season")
    cfg.ep_start = raw.get("ep_start")
    cfg.ep_end = raw.get("ep_end")
    cfg.language = raw.get("language")
    cfg.fmt = raw.get("fmt")
    cfg.glossary = raw.get("glossary")
    cfg.glossary_whole_word = bool(raw.get("glossary_whole_word", False))
    cfg.overwrite = bool(raw.get("overwrite", False))
    cfg.recursive = bool(raw.get("recursive", True))
    cfg.steps = list(raw.get("steps", cfg.steps))
    cfg.report_name = raw.get("report_name", cfg.report_name)

    s_raw = raw.get("split", {})
    cfg.split = SplitConfig(
        enabled=bool(s_raw.get("enabled", True)),
        left_lang=s_raw.get("left_lang", "en"),
        right_lang=s_raw.get("right_lang", "zh-CN"),
        separator=s_raw.get("separator", "\n"),
    )
    c_raw = raw.get("check", {})
    cfg.check = CheckConfig(
        enabled=bool(c_raw.get("enabled", True)),
        overlap_tolerance_ms=int(c_raw.get("overlap_tolerance_ms", 0)),
    )
    p_raw = raw.get("pack", {})
    cfg.pack = PackConfig(
        enabled=bool(p_raw.get("enabled", True)),
        group_by=p_raw.get("group_by", "language"),
    )
    return cfg


def save_template(path: Path) -> None:
    template: dict[str, Any] = {
        "source_dir": "./subtitles",
        "output_dir": "./delivery",
        "season": None,
        "ep_start": None,
        "ep_end": None,
        "language": None,
        "fmt": None,
        "glossary": "./glossary.csv",
        "glossary_whole_word": False,
        "overwrite": False,
        "recursive": True,
        "steps": ["scan", "check", "split", "untranslated", "glossary", "manifest", "pack"],
        "report_name": "batch_report.json",
        "split": {
            "enabled": True,
            "left_lang": "en",
            "right_lang": "zh-CN",
            "separator": "\n",
        },
        "check": {
            "enabled": True,
            "overlap_tolerance_ms": 0,
        },
        "pack": {
            "enabled": True,
            "group_by": "language",
        },
    }
    path.write_text(json.dumps(template, ensure_ascii=False, indent=2), encoding="utf-8")
