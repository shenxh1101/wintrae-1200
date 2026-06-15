from __future__ import annotations

import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import List, Optional


@dataclass
class SubtitleEntry:
    index: int
    start_ms: int
    end_ms: int
    text: str

    @property
    def duration_ms(self) -> int:
        return max(0, self.end_ms - self.start_ms)

    @property
    def char_count(self) -> int:
        return len(re.sub(r"\s+", "", self.text))

    def is_empty(self) -> bool:
        return self.text.strip() == ""


@dataclass
class SubtitleFile:
    path: Path
    entries: List[SubtitleEntry] = field(default_factory=list)
    fmt: str = ""
    language: str = ""
    show: str = ""
    season: Optional[int] = None
    episode: Optional[int] = None
    part: Optional[int] = None
    version: str = ""

    @property
    def total_duration_ms(self) -> int:
        if not self.entries:
            return 0
        return max(e.end_ms for e in self.entries) - min(e.start_ms for e in self.entries)

    @property
    def total_chars(self) -> int:
        return sum(e.char_count for e in self.entries)

    def sort_key(self) -> tuple:
        return (
            self.show or "",
            self.season or 0,
            self.episode or 0,
            self.part or 0,
            self.language or "",
            self.version or "",
        )
