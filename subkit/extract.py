from __future__ import annotations

import json
import re
import unicodedata
from pathlib import Path
from typing import Dict, List, Optional, Tuple

import click

from .models import SubtitleEntry, SubtitleFile
from .naming import make_filename
from .parser import parse_file, write_srt, write_vtt, write_ass
from .scan import filter_range, scan_directory


def _char_script(ch: str) -> str:
    try:
        name = unicodedata.name(ch, "")
    except ValueError:
        return "other"
    if any(name.startswith(p) for p in ("CJK ", "HIRAGANA", "KATAKANA", "HANGUL", "HALFWIDTH AND FULLWIDTH")):
        return "cjk"
    if name.startswith("ARABIC"):
        return "arabic"
    if name.startswith("DEVANAGARI"):
        return "devanagari"
    if name.startswith("THAI"):
        return "thai"
    if name.startswith("CYRILLIC"):
        return "cyrillic"
    if name.startswith("GREEK"):
        return "greek"
    return "latin"


def _dominant_script(text: str) -> str:
    counts: Dict[str, int] = {}
    for ch in text:
        if ch.isspace() or ch in ".,;:!?-—…·、。！？，；：""''（）【】《》〈〉「」『』":
            continue
        if unicodedata.category(ch).startswith("P") or unicodedata.category(ch) == "Sk":
            continue
        s = _char_script(ch)
        counts[s] = counts.get(s, 0) + 1
    if not counts:
        return "unknown"
    return max(counts, key=counts.get)


def _strip_ass_tags(text: str) -> str:
    return re.sub(r"\{[^}]*\}", "", text)


def detect_bilingual(entries: List[SubtitleEntry], threshold: float = 0.4) -> bool:
    if not entries:
        return False
    non_empty = [e for e in entries if not e.is_empty()]
    if not non_empty:
        return False
    bilingual_count = 0
    for e in non_empty:
        lines = [ln.strip() for ln in _strip_ass_tags(e.text).split("\n") if ln.strip()]
        if len(lines) < 2:
            continue
        scripts = {_dominant_script(ln) for ln in lines}
        scripts.discard("unknown")
        if len(scripts) >= 2:
            bilingual_count += 1
    ratio = bilingual_count / len(non_empty)
    return ratio >= threshold


def _classify_lines(lines: List[str]) -> List[Tuple[str, str]]:
    classified: List[Tuple[str, str]] = []
    for ln in lines:
        s = _dominant_script(_strip_ass_tags(ln))
        classified.append((ln, s))
    return classified


def split_bilingual_smart(
    entries: List[SubtitleEntry],
    left_lang: str = "en",
    right_lang: str = "zh-CN",
) -> Tuple[List[SubtitleEntry], List[SubtitleEntry]]:
    left_entries: List[SubtitleEntry] = []
    right_entries: List[SubtitleEntry] = []

    left_script = _lang_to_script(left_lang)
    right_script = _lang_to_script(right_lang)

    for i, e in enumerate(entries, 1):
        lines = [ln for ln in e.text.split("\n")]
        classified = _classify_lines([ln for ln in lines if ln.strip()])

        left_lines: List[str] = []
        right_lines: List[str] = []

        if len(classified) >= 2:
            scripts_seen = {s for _, s in classified}
            if len(scripts_seen) >= 2:
                for ln, s in classified:
                    if s == left_script:
                        left_lines.append(ln)
                    elif s == right_script:
                        right_lines.append(ln)
                    else:
                        if left_script in ("latin",) and s in ("latin", "unknown"):
                            left_lines.append(ln)
                        elif right_script in ("cjk",) and s in ("cjk", "unknown"):
                            right_lines.append(ln)
                        else:
                            left_lines.append(ln)
            else:
                left_lines = [ln for ln, _ in classified]
        elif len(classified) == 1:
            ln, s = classified[0]
            if s == right_script:
                right_lines.append(ln)
            else:
                left_lines.append(ln)
        else:
            left_lines = lines

        if not right_lines:
            left_lines = [ln for ln, _ in classified] if classified else lines

        left_text = "\n".join(left_lines).strip()
        right_text = "\n".join(right_lines).strip()

        left_entries.append(SubtitleEntry(index=i, start_ms=e.start_ms, end_ms=e.end_ms, text=left_text))
        right_entries.append(SubtitleEntry(index=i, start_ms=e.start_ms, end_ms=e.end_ms, text=right_text))

    return left_entries, right_entries


_SCRIPT_MAP = {
    "en": "latin", "fr": "latin", "de": "latin", "es": "latin", "it": "latin",
    "pt": "latin", "ar": "arabic", "ru": "cyrillic", "el": "greek",
    "zh-CN": "cjk", "zh-TW": "cjk", "zh-HK": "cjk", "zh": "cjk",
    "ja": "cjk", "ko": "cjk", "th": "thai", "hi": "devanagari",
}


def _lang_to_script(lang: str) -> str:
    return _SCRIPT_MAP.get(lang, "latin")


def split_bilingual(entries: List[SubtitleEntry], separator: str = "\n") -> Tuple[List[SubtitleEntry], List[SubtitleEntry]]:
    left_entries: List[SubtitleEntry] = []
    right_entries: List[SubtitleEntry] = []
    for i, e in enumerate(entries, 1):
        parts = e.text.split(separator, 1)
        if len(parts) == 2:
            left_entries.append(SubtitleEntry(index=i, start_ms=e.start_ms, end_ms=e.end_ms, text=parts[0].strip()))
            right_entries.append(SubtitleEntry(index=i, start_ms=e.start_ms, end_ms=e.end_ms, text=parts[1].strip()))
        else:
            left_entries.append(SubtitleEntry(index=i, start_ms=e.start_ms, end_ms=e.end_ms, text=e.text.strip()))
            right_entries.append(SubtitleEntry(index=i, start_ms=e.start_ms, end_ms=e.end_ms, text=""))
    return left_entries, right_entries


def find_untranslated(entries: List[SubtitleEntry], source_lang: str = "en") -> List[SubtitleEntry]:
    untranslated: List[SubtitleEntry] = []
    for e in entries:
        lines = e.text.split("\n")
        if len(lines) >= 2:
            source = lines[0].strip()
            target = lines[1].strip()
            if source and not target:
                untranslated.append(e)
        elif e.text.strip() and _is_source_script(e.text, source_lang):
            untranslated.append(e)
    return untranslated


def _is_source_script(text: str, lang: str) -> bool:
    if lang in ("en", "eng"):
        return _dominant_script(text) == "latin"
    return False


def generate_manifest(files: List[SubtitleFile], output_path: Path, base_dir: Optional[Path] = None) -> Path:
    manifest: list[dict] = []
    for sf in files:
        if base_dir:
            try:
                rel = str(sf.path.resolve().relative_to(base_dir.resolve())).replace("\\", "/")
            except ValueError:
                rel = sf.path.name
        else:
            rel = sf.path.name
        manifest.append({
            "path": rel,
            "format": sf.fmt,
            "show": sf.show,
            "season": sf.season,
            "episode": sf.episode,
            "part": sf.part,
            "language": sf.language,
            "version": sf.version,
            "entries": len(sf.entries),
            "chars": sf.total_chars,
            "duration_s": round(sf.total_duration_ms / 1000, 2),
        })
    output_path.parent.mkdir(parents=True, exist_ok=True)
    output_path.write_text(json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8")
    return output_path


def _write_by_fmt(entries: List[SubtitleEntry], path: Path, fmt: str) -> None:
    if fmt == "srt":
        write_srt(entries, path)
    elif fmt == "vtt":
        write_vtt(entries, path)
    elif fmt == "ass":
        write_ass(entries, path)
    else:
        write_srt(entries, path)


@click.group("extract")
def extract_grp() -> None:
    """抽取与拆分字幕。"""


@extract_grp.command("split")
@click.argument("directory", type=click.Path(exists=True, file_okay=False))
@click.option("--output", "-o", type=click.Path(), default=None, help="输出目录")
@click.option("--left-lang", default="en", help="上方语言代码")
@click.option("--right-lang", default="zh-CN", help="下方语言代码")
@click.option("--smart/--no-smart", "smart", default=True, show_default=True, help="智能脚本检测模式")
@click.option("--separator", default="\n", help="非智能模式的分隔符")
@click.option("--overwrite", is_flag=True, default=False)
@click.option("--season", type=int, default=None)
@click.option("--ep-start", type=int, default=None)
@click.option("--ep-end", type=int, default=None)
def extract_split(directory: str, output: str | None, left_lang: str, right_lang: str, smart: bool, separator: str, overwrite: bool, season: int | None, ep_start: int | None, ep_end: int | None) -> None:
    """将双语字幕拆成单语版本。单语文件自动跳过。"""
    root = Path(directory)
    out_dir = Path(output) if output else root / "split"
    files = scan_directory(root, recursive=True)
    files = filter_range(files, season=season, ep_start=ep_start, ep_end=ep_end)
    if not files:
        click.echo("未找到字幕文件。")
        return
    total_splits = 0
    for sf in files:
        if not detect_bilingual(sf.entries):
            click.echo(f"[跳过-单语] {sf.path.name}")
            continue
        if smart:
            left, right = split_bilingual_smart(sf.entries, left_lang=left_lang, right_lang=right_lang)
        else:
            left, right = split_bilingual(sf.entries, separator=separator)
        right_nonempty = [e for e in right if not e.is_empty()]
        left_name = make_filename(show=sf.show, season=sf.season, episode=sf.episode, language=left_lang, version=sf.version, fmt=sf.fmt)
        right_name = make_filename(show=sf.show, season=sf.season, episode=sf.episode, language=right_lang, version=sf.version, fmt=sf.fmt)
        left_path = out_dir / left_name
        right_path = out_dir / right_name
        if left_path.exists() and not overwrite:
            click.echo(f"[跳过] {left_path} 已存在")
        else:
            _write_by_fmt(left, left_path, sf.fmt)
            click.echo(f"[拆分-上] {sf.path.name} → {left_path}")
        if right_path.exists() and not overwrite:
            click.echo(f"[跳过] {right_path} 已存在")
        elif right_nonempty:
            for i, e in enumerate(right_nonempty, 1):
                e.index = i
            _write_by_fmt(right_nonempty, right_path, sf.fmt)
            click.echo(f"[拆分-下] {sf.path.name} → {right_path}")
        total_splits += 1
    click.echo(f"\n共拆分 {total_splits} 份双语文件。")


@extract_grp.command("untranslated")
@click.argument("directory", type=click.Path(exists=True, file_okay=False))
@click.option("--output", "-o", type=click.Path(), default=None, help="输出目录")
@click.option("--source-lang", default="en", help="源语言代码")
@click.option("--overwrite", is_flag=True, default=False)
@click.option("--season", type=int, default=None)
@click.option("--ep-start", type=int, default=None)
@click.option("--ep-end", type=int, default=None)
def extract_untranslated(directory: str, output: str | None, source_lang: str, overwrite: bool, season: int | None, ep_start: int | None, ep_end: int | None) -> None:
    """抽取未翻译条目。"""
    root = Path(directory)
    out_dir = Path(output) if output else root / "untranslated"
    files = scan_directory(root, recursive=True)
    files = filter_range(files, season=season, ep_start=ep_start, ep_end=ep_end)
    if not files:
        click.echo("未找到字幕文件。")
        return
    total = 0
    for sf in files:
        untranslated = find_untranslated(sf.entries, source_lang=source_lang)
        if not untranslated:
            click.echo(f"[无缺译] {sf.path.name}")
            continue
        total += len(untranslated)
        out_name = make_filename(show=sf.show, season=sf.season, episode=sf.episode, language=sf.language, version=sf.version, fmt=sf.fmt)
        out_name = out_name.replace(f".{sf.fmt}", f"_untranslated.{sf.fmt}")
        out_path = out_dir / out_name
        if out_path.exists() and not overwrite:
            click.echo(f"[跳过] {out_path} 已存在")
            continue
        _write_by_fmt(untranslated, out_path, sf.fmt)
        click.echo(f"[缺译] {sf.path.name}: {len(untranslated)} 条 → {out_path}")
    click.echo(f"\n共发现 {total} 条未翻译。")


@extract_grp.command("manifest")
@click.argument("directory", type=click.Path(exists=True, file_okay=False))
@click.option("--output", "-o", type=click.Path(), default=None, help="输出文件路径")
@click.option("--season", type=int, default=None)
@click.option("--ep-start", type=int, default=None)
@click.option("--ep-end", type=int, default=None)
@click.option("--lang", "language", default=None)
def extract_manifest(directory: str, output: str | None, season: int | None, ep_start: int | None, ep_end: int | None, language: str | None) -> None:
    """生成交付清单。"""
    root = Path(directory)
    out_path = Path(output) if output else root / "manifest.json"
    files = scan_directory(root, recursive=True)
    files = filter_range(files, season=season, ep_start=ep_start, ep_end=ep_end, language=language)
    if not files:
        click.echo("未找到字幕文件。")
        return
    generate_manifest(files, out_path, base_dir=root)
    click.echo(f"[清单] 已生成 {out_path}，共 {len(files)} 个文件。")
