from __future__ import annotations

import json
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Dict, List, Optional


@dataclass
class BatchConfig:
    name: str = "default"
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
    smart: bool = True


@dataclass
class CheckConfig:
    enabled: bool = True
    overlap_tolerance_ms: int = 0


@dataclass
class PackConfig:
    enabled: bool = True
    group_by: str = "language"
    source: str = "original"
    by_episode: bool = False


def _parse_job_raw(raw: Dict[str, Any]) -> BatchConfig:
    cfg = BatchConfig()
    cfg.name = raw.get("name", cfg.name)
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
        smart=bool(s_raw.get("smart", True)),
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
        source=p_raw.get("source", "original"),
        by_episode=bool(p_raw.get("by_episode", False)),
    )
    return cfg


def load_config(path: Path) -> BatchConfig:
    raw = json.loads(path.read_text(encoding="utf-8-sig"))
    if "jobs" in raw and isinstance(raw["jobs"], list):
        return _parse_job_raw(raw["jobs"][0])
    if "jobs" in raw and isinstance(raw["jobs"], dict):
        first_key = next(iter(raw["jobs"]))
        return _parse_job_raw(raw["jobs"][first_key])
    return _parse_job_raw(raw)


def load_all_jobs(path: Path) -> Dict[str, BatchConfig]:
    raw = json.loads(path.read_text(encoding="utf-8-sig"))
    jobs: Dict[str, BatchConfig] = {}
    if "jobs" in raw and isinstance(raw["jobs"], list):
        for item in raw["jobs"]:
            cfg = _parse_job_raw(item)
            jobs[cfg.name] = cfg
    elif "jobs" in raw and isinstance(raw["jobs"], dict):
        for key, item in raw["jobs"].items():
            if not isinstance(item, dict):
                continue
            item.setdefault("name", key)
            cfg = _parse_job_raw(item)
            jobs[cfg.name] = cfg
    else:
        cfg = _parse_job_raw(raw)
        cfg.name = "default"
        jobs["default"] = cfg
    return jobs


def save_template(path: Path) -> None:
    template: Dict[str, Any] = {
        "jobs": [
            {
                "name": "season1_zh",
                "source_dir": "./subtitles/s1",
                "output_dir": "./delivery/s1_zh",
                "season": 1,
                "ep_start": 1,
                "ep_end": 12,
                "language": "zh-CN",
                "fmt": "srt",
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
                    "smart": True,
                },
                "check": {
                    "enabled": True,
                    "overlap_tolerance_ms": 0,
                },
                "pack": {
                    "enabled": True,
                    "group_by": "language",
                    "source": "original",
                    "by_episode": False,
                },
            },
            {
                "name": "season1_en",
                "source_dir": "./subtitles/s1",
                "output_dir": "./delivery/s1_en",
                "season": 1,
                "ep_start": 1,
                "ep_end": 12,
                "language": "en",
                "fmt": "srt",
                "glossary": None,
                "overwrite": False,
                "recursive": True,
                "steps": ["scan", "check", "manifest", "pack"],
                "report_name": "batch_report.json",
                "split": {
                    "enabled": False,
                },
                "check": {
                    "enabled": True,
                    "overlap_tolerance_ms": 0,
                },
                "pack": {
                    "enabled": True,
                    "group_by": "language",
                    "source": "original",
                    "by_episode": False,
                },
            },
        ]
    }
    path.write_text(json.dumps(template, ensure_ascii=False, indent=2), encoding="utf-8")


def config_to_dict(cfg: BatchConfig) -> Dict[str, Any]:
    return {
        "name": cfg.name,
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
        "report_name": cfg.report_name,
        "split": cfg.split.__dict__,
        "check": cfg.check.__dict__,
        "pack": {
            "enabled": cfg.pack.enabled,
            "group_by": cfg.pack.group_by,
            "source": cfg.pack.source,
            "by_episode": cfg.pack.by_episode,
        },
    }
