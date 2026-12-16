#!/usr/bin/env python3
"""Repository consistency and Markdown quality checker for IELTS-studying-notes."""

from __future__ import annotations

import re
import sys
import urllib.parse
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "背单词"))

import word as vocab_tool  # noqa: E402

LINK_RE = re.compile(r"!?\[[^\]]*\]\(([^)]+)\)")
CORPUS_EXPECTED = {
    "交通类.md": 3,
    "健康类.md": 11,
    "媒体广告类.md": 6,
    "工作类.md": 5,
    "教育类.md": 20,
    "文化类.md": 6,
    "环境类.md": 9,
    "犯罪类.md": 3,
    "社会生活类.md": 8,
}


def strip_fenced_blocks(lines: list[str]) -> list[tuple[int, str]]:
    """Return (1-based line_no, line) outside fenced ``` code blocks."""
    result: list[tuple[int, str]] = []
    in_fence = False
    for idx, line in enumerate(lines, 1):
        if line.lstrip().startswith("```"):
            in_fence = not in_fence
            continue
        if not in_fence:
            result.append((idx, line))
    return result


def check_repo() -> tuple[list[str], dict[str, int]]:
    errors: list[str] = []

    # 1. Disallowed leftover binaries / office docs / progress artifacts
    for p in sorted(ROOT.rglob("*")):
        if ".git" in p.parts:
            continue
        if p.is_file() and (p.suffix.lower() in {".docx", ".exe"} or p.name == ".progress.json"):
            errors.append(f"Disallowed file present: {p.relative_to(ROOT)}")

    # 2. Markdown scanning
    md_files = sorted(
        p for p in ROOT.rglob("*.md") if ".git" not in p.parts and p.is_file()
    )
    checked_links = 0

    for md in md_files:
        rel = md.relative_to(ROOT)
        text = md.read_text(encoding="utf-8")
        if not text.strip():
            errors.append(f"Empty markdown file: {rel}")
            continue

        for idx, line in strip_fenced_blocks(text.splitlines()):
            if re.match(r"^#+[^# \t\n]", line):
                errors.append(f"{rel}:{idx}: missing space after '#' in heading: {line!r}")
            if re.match(r"^\s*[-*+]\s*$", line):
                errors.append(f"{rel}:{idx}: empty list item: {line!r}")
            if re.match(r"^\s*\d+\.[^\s\d]", line):
                errors.append(f"{rel}:{idx}: missing space after ordered list marker: {line!r}")

            for raw_target in LINK_RE.findall(line):
                target = raw_target.strip()
                if target.startswith(("http://", "https://", "mailto:", "#")):
                    continue
                path_part = urllib.parse.unquote(target.split("#", 1)[0])
                if not path_part:
                    continue
                resolved = (md.parent / path_part).resolve()
                checked_links += 1
                if not resolved.exists():
                    errors.append(f"{rel}:{idx}: broken local link {target!r} -> {resolved}")

    # 3. Extracted writing assets
    for i in range(1, 5):
        img = ROOT / "写作" / "assets" / f"image{i}.png"
        if not img.is_file() or img.stat().st_size == 0:
            errors.append(f"Missing or empty extracted image: {img.relative_to(ROOT)}")

    # 4. Speaking keywords table & tab sanity
    kw_path = ROOT / "口语" / "素材库" / "关键词.md"
    if not kw_path.is_file():
        errors.append("Missing 口语/素材库/关键词.md")
    else:
        kw_text = kw_path.read_text(encoding="utf-8")
        if "\t" in kw_text:
            errors.append("口语/素材库/关键词.md contains tab characters")
        for idx, line in enumerate(kw_text.splitlines(), 1):
            if line.startswith("|") and not line.rstrip().endswith("|"):
                errors.append(f"口语/素材库/关键词.md:{idx}: unclosed table row: {line!r}")

    # 5. Writing corpus checks
    corpus_dir = ROOT / "写作" / "语料库"
    if not corpus_dir.is_dir():
        errors.append("Missing 写作/语料库 directory")
    else:
        actual_files = {p.name for p in corpus_dir.iterdir() if p.is_file()}
        expected_files = set(CORPUS_EXPECTED.keys())
        if actual_files != expected_files:
            errors.append(
                f"写作/语料库 files mismatch: actual={sorted(actual_files)}, expected={sorted(expected_files)}"
            )
        total_corpus = 0
        for fname, exp_count in CORPUS_EXPECTED.items():
            fpath = corpus_dir / fname
            if fpath.is_file():
                secs = re.findall(r"^## \d+$", fpath.read_text(encoding="utf-8"), flags=re.M)
                if len(secs) != exp_count:
                    errors.append(
                        f"写作/语料库/{fname}: expected {exp_count} items, found {len(secs)}"
                    )
                total_corpus += len(secs)
    # 6. Vocabulary table consistency (单词本.xlsx vs 单词表.md)
    xlsx_path = ROOT / "背单词" / "单词本.xlsx"
    vocab_md_path = ROOT / "背单词" / "单词表.md"
    entries, _ = vocab_tool.load_vocab(xlsx_path)
    if not vocab_md_path.is_file():
        errors.append("Missing 背单词/单词表.md")
    else:
        md_lines = vocab_md_path.read_text(encoding="utf-8").splitlines()
        in_full_section = False
        md_row_words: list[str] = []
        for idx, line in enumerate(md_lines, 1):
            if line.startswith("|") and not line.rstrip().endswith("|"):
                errors.append(f"背单词/单词表.md:{idx}: unclosed table row")
            if line == "## 完整词表（按字母分组）":
                in_full_section = True
                continue
            if in_full_section and line.startswith("| "):
                m = re.match(r"^\|\s*\d+\s*\|\s*\*\*(.+?)\*\*\s*\|", line)
                if m:
                    md_row_words.append(m.group(1).lower())
        xlsx_words = sorted(e.word.lower() for e in entries)
        if sorted(md_row_words) != xlsx_words:
            errors.append(
                f"背单词/单词表.md word list ({len(md_row_words)}) does not match 单词本.xlsx ({len(xlsx_words)})"
            )

    stats = {
        "md_files": len(md_files),
        "checked_links": checked_links,
        "corpus_items": sum(CORPUS_EXPECTED.values()),
        "vocab_entries": len(entries),
    }
    return errors, stats


def main() -> int:
    errors, stats = check_repo()
    if errors:
        print(f"Repository check FAILED with {len(errors)} error(s):", file=sys.stderr)
        for err in errors:
            print(f"  - {err}", file=sys.stderr)
        return 1
    print(
        "Repository check PASSED: "
        f"{stats['md_files']} markdown files, "
        f"{stats['checked_links']} local links, "
        f"{stats['corpus_items']} corpus items, "
        f"{stats['vocab_entries']} vocab entries verified."
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
