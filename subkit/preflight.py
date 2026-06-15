from __future__ import annotations

import csv
from pathlib import Path
from typing import Any, Dict, List, Optional

from .config import BatchConfig
from .parser import normalize_lang
from .scan import filter_range, scan_directory


SEVERITY_ERROR = "error"
SEVERITY_WARNING = "warning"
SEVERITY_INFO = "info"


def run_preflight(cfg: BatchConfig, config_dir: Optional[Path] = None) -> Dict[str, Any]:
    """对单个任务执行预检，返回 issues 列表和统计信息。"""
    cfg_dir = config_dir or Path.cwd()
    issues: List[Dict[str, Any]] = []
    files: List[Any] = []

    source_dir = (cfg_dir / cfg.source_dir).resolve() if not Path(cfg.source_dir).is_absolute() else Path(cfg.source_dir).resolve()
    output_dir = (cfg_dir / cfg.output_dir).resolve() if not Path(cfg.output_dir).is_absolute() else Path(cfg.output_dir).resolve()

    # ---- 源目录 ----
    if not source_dir.exists():
        issues.append({"severity": SEVERITY_ERROR, "category": "source_dir", "message": f"源目录不存在: {source_dir}"})
    elif not source_dir.is_dir():
        issues.append({"severity": SEVERITY_ERROR, "category": "source_dir", "message": f"源路径不是目录: {source_dir}"})
    else:
        all_files = scan_directory(source_dir, recursive=cfg.recursive, fmt_filter=cfg.fmt)
        if not all_files:
            issues.append({"severity": SEVERITY_WARNING, "category": "source_dir", "message": f"源目录中未找到任何字幕文件: {source_dir}"})

        files = filter_range(
            all_files,
            season=cfg.season,
            ep_start=cfg.ep_start,
            ep_end=cfg.ep_end,
            language=cfg.language,
        )

        if not files and all_files:
            issues.append({
                "severity": SEVERITY_WARNING,
                "category": "filter",
                "message": f"按当前筛选条件（season={cfg.season}, ep={cfg.ep_start}-{cfg.ep_end}, lang={cfg.language}）过滤后无匹配文件",
            })

        # ---- 同名冲突 ----
        if cfg.pack.enabled and files:
            group_by = cfg.pack.group_by
            groups: Dict[str, List[str]] = {}
            for sf in files:
                if group_by == "language":
                    key = sf.language or "unknown"
                elif group_by == "version":
                    key = f"v{sf.version}" if sf.version else "v1"
                elif group_by == "language_version":
                    key = f"{sf.language or 'unknown'}_v{sf.version or '1'}"
                else:
                    key = "all"
                groups.setdefault(key, []).append(sf.path.name)

            for key, names in groups.items():
                seen: Dict[str, str] = {}
                for name in names:
                    if name in seen:
                        issues.append({
                            "severity": SEVERITY_WARNING,
                            "category": "name_conflict",
                            "message": f"分组「{key}」内存在同名文件: {name}（{seen[name]} 与另一处），打包时可能被覆盖或重命名",
                        })
                    else:
                        seen[name] = name

    # ---- 术语表 ----
    if "glossary" in cfg.steps and cfg.glossary:
        gpath = (cfg_dir / cfg.glossary).resolve() if not Path(cfg.glossary).is_absolute() else Path(cfg.glossary).resolve()
        if not gpath.exists():
            issues.append({"severity": SEVERITY_ERROR, "category": "glossary", "message": f"术语表文件不存在: {gpath}"})
        elif not gpath.is_file():
            issues.append({"severity": SEVERITY_ERROR, "category": "glossary", "message": f"术语表路径不是文件: {gpath}"})
        else:
            try:
                with gpath.open("r", encoding="utf-8-sig", newline="") as f:
                    reader = csv.reader(f)
                    rows = [r for r in reader if r and any(c.strip() for c in r)]
                if not rows:
                    issues.append({"severity": SEVERITY_WARNING, "category": "glossary", "message": f"术语表为空: {gpath}"})
                elif len(rows) < 2:
                    issues.append({"severity": SEVERITY_WARNING, "category": "glossary", "message": f"术语表仅有一行，疑似缺少表头或数据: {gpath}"})
            except Exception as e:
                issues.append({"severity": SEVERITY_ERROR, "category": "glossary", "message": f"术语表读取失败: {gpath} ({e})"})

    # ---- 拆分配置 ----
    if "split" in cfg.steps and cfg.split.enabled:
        left = normalize_lang(cfg.split.left_lang)
        right = normalize_lang(cfg.split.right_lang)
        if left == right:
            issues.append({"severity": SEVERITY_ERROR, "category": "split", "message": f"拆分的左右语言相同（{left}），无法拆分"})

    # ---- 输出目录 ----
    try:
        output_dir.mkdir(parents=True, exist_ok=True)
        test_file = output_dir / ".subkit_write_test"
        test_file.write_text("test", encoding="utf-8")
        test_file.unlink()
    except Exception as e:
        issues.append({"severity": SEVERITY_ERROR, "category": "output_dir", "message": f"输出目录不可写: {output_dir} ({e})"})

    # ---- 统计 ----
    languages = sorted({sf.language or "unknown" for sf in files})
    episodes = sorted({f.episode for f in files if f.episode is not None})
    stats = {
        "total_files": len(files),
        "languages": languages,
        "episodes": episodes,
        "season": cfg.season,
        "ep_range": [cfg.ep_start, cfg.ep_end],
    }

    errors = [i for i in issues if i["severity"] == SEVERITY_ERROR]
    warnings = [i for i in issues if i["severity"] == SEVERITY_WARNING]

    return {
        "job_name": cfg.name,
        "source_dir": str(source_dir),
        "output_dir": str(output_dir),
        "stats": stats,
        "issues": issues,
        "error_count": len(errors),
        "warning_count": len(warnings),
        "passed": len(errors) == 0,
    }
