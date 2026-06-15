from __future__ import annotations

import re
from pathlib import Path
from typing import List, Optional

from .models import SubtitleEntry, SubtitleFile

SUFFIX_MAP = {
    ".srt": "srt",
    ".ass": "ass",
    ".ssa": "ass",
    ".vtt": "vtt",
}


def detect_format(path: Path) -> str:
    return SUFFIX_MAP.get(path.suffix.lower(), "")


def parse_file(path: Path) -> Optional[SubtitleFile]:
    fmt = detect_format(path)
    if fmt == "srt":
        entries = _parse_srt(path)
    elif fmt == "ass":
        entries = _parse_ass(path)
    elif fmt == "vtt":
        entries = _parse_vtt(path)
    else:
        return None
    sf = SubtitleFile(path=path, entries=entries, fmt=fmt)
    _guess_meta(sf)
    return sf


def _parse_srt(path: Path) -> List[SubtitleEntry]:
    text = path.read_text(encoding="utf-8-sig")
    blocks = re.split(r"\n\s*\n", text.strip())
    entries: List[SubtitleEntry] = []
    idx = 0
    for block in blocks:
        lines = block.strip().splitlines()
        if len(lines) < 2:
            continue
        time_match = re.match(
            r"(\d{1,2}:\d{2}:\d{2}[,.]\d{1,3})\s*-->\s*(\d{1,2}:\d{2}:\d{2}[,.]\d{1,3})",
            lines[1].strip(),
        )
        if not time_match:
            continue
        idx += 1
        start_ms = _srt_time_to_ms(time_match.group(1))
        end_ms = _srt_time_to_ms(time_match.group(2))
        content = "\n".join(lines[2:])
        entries.append(SubtitleEntry(index=idx, start_ms=start_ms, end_ms=end_ms, text=content))
    return entries


def _parse_ass(path: Path) -> List[SubtitleEntry]:
    text = path.read_text(encoding="utf-8-sig")
    entries: List[SubtitleEntry] = []
    idx = 0
    in_events = False
    fmt_fields: List[str] = []
    for line in text.splitlines():
        line = line.strip()
        if line.lower().startswith("[events]"):
            in_events = True
            continue
        if line.startswith("[") and in_events:
            break
        if not in_events:
            continue
        if line.lower().startswith("format:"):
            fmt_fields = [f.strip().lower() for f in line.split(":", 1)[1].split(",")]
            continue
        if line.lower().startswith("dialogue:"):
            idx += 1
            parts = line.split(":", 1)[1].split(",", len(fmt_fields) - 1 if fmt_fields else 9)
            if fmt_fields:
                field_map = {f: i for i, f in enumerate(fmt_fields)}
                start_raw = parts[field_map.get("start", 1)].strip()
                end_raw = parts[field_map.get("end", 2)].strip()
                content = parts[field_map.get("text", 9)].strip() if len(parts) > field_map.get("text", 9) else ""
            else:
                start_raw = parts[1].strip()
                end_raw = parts[2].strip()
                content = parts[9].strip() if len(parts) > 9 else ""
            content = content.replace("\\N", "\n").replace("\\n", "\n")
            entries.append(
                SubtitleEntry(index=idx, start_ms=_ass_time_to_ms(start_raw), end_ms=_ass_time_to_ms(end_raw), text=content)
            )
    return entries


def _parse_vtt(path: Path) -> List[SubtitleEntry]:
    text = path.read_text(encoding="utf-8-sig")
    lines = text.splitlines()
    entries: List[SubtitleEntry] = []
    idx = 0
    i = 0
    while i < len(lines) and not re.match(r"\d{2}:\d{2}", lines[i]):
        i += 1
    while i < len(lines):
        line = lines[i].strip()
        time_match = re.match(
            r"(\d{1,2}:\d{2}:\d{2}\.\d{3}|\d{1,2}:\d{2}\.\d{3}|\d{1,2}:\d{2}:\d{2},\d{3})\s*-->\s*(\d{1,2}:\d{2}:\d{2}\.\d{3}|\d{1,2}:\d{2}\.\d{3}|\d{1,2}:\d{2}:\d{2},\d{3})",
            line,
        )
        if time_match:
            idx += 1
            start_ms = _vtt_time_to_ms(time_match.group(1))
            end_ms = _vtt_time_to_ms(time_match.group(2))
            i += 1
            content_lines: List[str] = []
            while i < len(lines) and lines[i].strip():
                content_lines.append(lines[i])
                i += 1
            entries.append(SubtitleEntry(index=idx, start_ms=start_ms, end_ms=end_ms, text="\n".join(content_lines)))
        else:
            i += 1
    return entries


def _srt_time_to_ms(s: str) -> int:
    s = s.replace(",", ".")
    parts = s.split(":")
    h = int(parts[0])
    m = int(parts[1])
    sec_parts = parts[2].split(".")
    sec = int(sec_parts[0])
    ms = int(sec_parts[1].ljust(3, "0")[:3])
    return h * 3600000 + m * 60000 + sec * 1000 + ms


def _ass_time_to_ms(s: str) -> int:
    parts = s.split(":")
    h = int(parts[0])
    m = int(parts[1])
    sec_parts = parts[2].split(".")
    sec = int(sec_parts[0])
    cs = int(sec_parts[1].ljust(2, "0")[:2]) if len(sec_parts) > 1 else 0
    return h * 3600000 + m * 60000 + sec * 1000 + cs * 10


def _vtt_time_to_ms(s: str) -> int:
    s = s.replace(",", ".")
    parts = s.split(":")
    if len(parts) == 2:
        m = int(parts[0])
        sec_parts = parts[1].split(".")
        sec = int(sec_parts[0])
        ms = int(sec_parts[1].ljust(3, "0")[:3])
        return m * 60000 + sec * 1000 + ms
    h = int(parts[0])
    m = int(parts[1])
    sec_parts = parts[2].split(".")
    sec = int(sec_parts[0])
    ms = int(sec_parts[1].ljust(3, "0")[:3])
    return h * 3600000 + m * 60000 + sec * 1000 + ms


_EP_RE = re.compile(
    r"(?P<show>.*?)[\s._-]*"
    r"(?:S(?P<season>\d{1,2}))?[\s._-]*"
    r"E(?P<episode>\d{1,4})"
    r"(?:[\s._-]*P(?:art)?(?P<part>\d{1,2}))?",
    re.IGNORECASE,
)
_LANG_RE = re.compile(
    r"[._-](?P<lang>zh-CN|zh-TW|zh-Hans|zh-Hant|"
    r"zh-HK|zh-SG|zh-MO|"
    r"chs|cht|chi|zh|en|eng|ja|jpn|ko|kor|fr|fra|de|deu|es|spa|ru|rus|it|ita|pt|por|ar|ara)\b",
    re.IGNORECASE,
)
_VER_RE = re.compile(r"[._-]v(?P<ver>\d+)", re.IGNORECASE)


def _guess_meta(sf: SubtitleFile) -> None:
    stem = sf.path.stem
    ep_m = _EP_RE.search(stem)
    if ep_m:
        sf.show = (ep_m.group("show") or "").strip(" ._-")
        if ep_m.group("season"):
            sf.season = int(ep_m.group("season"))
        sf.episode = int(ep_m.group("episode"))
        if ep_m.group("part"):
            sf.part = int(ep_m.group("part"))
    lang_m = _LANG_RE.search(stem)
    if lang_m:
        sf.language = normalize_lang(lang_m.group("lang"))
    ver_m = _VER_RE.search(stem)
    if ver_m:
        sf.version = ver_m.group("ver")


_LANG_NORM = {
    "chs": "zh-CN", "cht": "zh-TW", "chi": "zh-CN",
    "zh-hans": "zh-CN", "zh-hant": "zh-TW",
    "zh-hk": "zh-HK", "zh-sg": "zh-SG", "zh-mo": "zh-MO",
    "zh-cn": "zh-CN", "zh-tw": "zh-TW",
    "eng": "en", "jpn": "ja", "kor": "ko",
    "fra": "fr", "fre": "fr", "deu": "de", "ger": "de",
    "spa": "es", "rus": "ru", "ita": "it", "por": "pt", "ara": "ar",
}


def normalize_lang(code: str) -> str:
    if not code:
        return ""
    low = code.strip().lower()
    if low in _LANG_NORM:
        return _LANG_NORM[low]
    if len(code) == 2:
        return code.lower()
    return code


def write_srt(entries: List[SubtitleEntry], path: Path) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    lines: List[str] = []
    for i, e in enumerate(entries, 1):
        lines.append(str(i))
        lines.append(f"{_ms_to_srt(e.start_ms)} --> {_ms_to_srt(e.end_ms)}")
        lines.append(e.text)
        lines.append("")
    path.write_text("\n".join(lines), encoding="utf-8")


def write_vtt(entries: List[SubtitleEntry], path: Path) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    lines = ["WEBVTT", ""]
    for i, e in enumerate(entries, 1):
        lines.append(f"{_ms_to_vtt(e.start_ms)} --> {_ms_to_vtt(e.end_ms)}")
        lines.append(e.text)
        lines.append("")
    path.write_text("\n".join(lines), encoding="utf-8")


def write_ass(entries: List[SubtitleEntry], path: Path, styles_header: str = "") -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    header = styles_header or _default_ass_header()
    dialogue_lines: List[str] = []
    for i, e in enumerate(entries, 1):
        start = _ms_to_ass(e.start_ms)
        end = _ms_to_ass(e.end_ms)
        text = e.text.replace("\n", "\\N")
        dialogue_lines.append(f"Dialogue: 0,{start},{end},Default,,0,0,0,,{text}")
    content = header + "\n".join(dialogue_lines) + "\n"
    path.write_text(content, encoding="utf-8")


def _ms_to_srt(ms: int) -> str:
    h = ms // 3600000
    ms %= 3600000
    m = ms // 60000
    ms %= 60000
    s = ms // 1000
    ms %= 1000
    return f"{h:02d}:{m:02d}:{s:02d},{ms:03d}"


def _ms_to_vtt(ms: int) -> str:
    h = ms // 3600000
    ms %= 3600000
    m = ms // 60000
    ms %= 60000
    s = ms // 1000
    ms %= 1000
    return f"{h:02d}:{m:02d}:{s:02d}.{ms:03d}"


def _ms_to_ass(ms: int) -> str:
    h = ms // 3600000
    ms %= 3600000
    m = ms // 60000
    ms %= 60000
    s = ms // 1000
    cs = (ms % 1000) // 10
    return f"{h}:{m:02d}:{s:02d}.{cs:02d}"


def _default_ass_header() -> str:
    return (
        "[Script Info]\n"
        "ScriptType: v4.00+\n"
        "WrapStyle: 0\n"
        "PlayResX: 1920\n"
        "PlayResY: 1080\n"
        "\n"
        "[V4+ Styles]\n"
        "Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, "
        "OutlineColour, BackColour, Bold, Italic, Underline, StrikeOut, "
        "ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, "
        "Alignment, MarginL, MarginR, MarginV, Encoding\n"
        "Style: Default,Arial,48,&H00FFFFFF,&H000000FF,&H00000000,&H80000000,"
        "-1,0,0,0,100,100,0,0,1,2,1,2,10,10,10,1\n"
        "\n"
        "[Events]\n"
        "Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text\n"
    )
