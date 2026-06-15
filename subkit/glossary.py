from __future__ import annotations

import csv
from pathlib import Path
from typing import Dict, List, Tuple


def load_glossary(path: Path) -> List[Tuple[str, str]]:
    rows: List[Tuple[str, str]] = []
    text = path.read_text(encoding="utf-8-sig")
    dialect = csv.Sniffer().sniff(text[:4096])
    reader = csv.reader(text.splitlines(), dialect)
    for row in reader:
        if len(row) >= 2:
            orig, repl = row[0].strip(), row[1].strip()
            if orig:
                rows.append((orig, repl))
    return rows


def apply_glossary(text: str, pairs: List[Tuple[str, str]], whole_word: bool = False) -> str:
    for orig, repl in pairs:
        if whole_word:
            import re
            text = re.sub(rf"\b{re.escape(orig)}\b", repl, text)
        else:
            text = text.replace(orig, repl)
    return text


def build_glossary_map(pairs: List[Tuple[str, str]]) -> Dict[str, str]:
    return {orig: repl for orig, repl in pairs}
