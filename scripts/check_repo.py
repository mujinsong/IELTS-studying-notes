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
HEADING_RE = re.compile(r"^#{1,6}\s+(.+?)\s*$")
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


def github_slug(heading: str) -> str:
    """Compute a GitHub-compatible heading anchor slug."""
    s = heading.strip()
    s = re.sub(r"\[([^\]]+)\]\([^)]+\)", r"\1", s)
    s = s.replace("`", "").replace("*", "")
    s = s.lower()
    out: list[str] = []
    for ch in s:
        if ch == " ":
            out.append("-")
        elif ch == "-" or ch.isalnum() or "\u4e00" <= ch <= "\u9fff":
            out.append(ch)
    return "".join(out)


def collect_slugs(text: str) -> set[str]:
    slugs: set[str] = set()
    counts: dict[str, int] = {}
    for _, line in strip_fenced_blocks(text.splitlines()):
        m = HEADING_RE.match(line)
        if not m:
            continue
        base = github_slug(m.group(1))
        n = counts.get(base, 0)
        counts[base] = n + 1
        slugs.add(base if n == 0 else f"{base}-{n}")
    return slugs


def check_repo() -> tuple[list[str], dict[str, int]]:
    errors: list[str] = []

    # 1. Disallowed leftover binaries / office docs / progress artifacts
    for p in sorted(ROOT.rglob("*")):
        if ".git" in p.parts:
            continue
        if p.is_file() and (
            p.suffix.lower() in {".docx", ".exe"} or p.name == ".progress.json"
        ):
            errors.append(f"Disallowed file present: {p.relative_to(ROOT)}")

    # 2. Markdown scanning & slug cache
    md_files = sorted(
        p for p in ROOT.rglob("*.md") if ".git" not in p.parts and p.is_file()
    )
    texts_by_path: dict[Path, str] = {}
    slugs_by_path: dict[Path, set[str]] = {}
    for md in md_files:
        resolved = md.resolve()
        text = md.read_text(encoding="utf-8")
        texts_by_path[resolved] = text
        slugs_by_path[resolved] = collect_slugs(text)

    checked_links = 0
    checked_anchors = 0
    referenced_assets: set[Path] = set()

    for md in md_files:
        rel = md.relative_to(ROOT)
        text = texts_by_path[md.resolve()]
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
            if line.startswith("|") and not line.rstrip().endswith("|"):
                errors.append(f"{rel}:{idx}: unclosed markdown table row: {line!r}")

            for raw_target in LINK_RE.findall(line):
                target = raw_target.strip()
                if target.startswith(("http://", "https://", "mailto:")):
                    continue
                if " " in target:
                    errors.append(f"{rel}:{idx}: unencoded space in link target: {target!r}")
                if target.startswith("#"):
                    anchor = urllib.parse.unquote(target[1:])
                    checked_anchors += 1
                    if anchor not in slugs_by_path[md.resolve()]:
                        errors.append(f"{rel}:{idx}: broken anchor #{anchor}")
                    continue

                parts = target.split("#", 1)
                path_part = urllib.parse.unquote(parts[0])
                anchor_part = urllib.parse.unquote(parts[1]) if len(parts) > 1 else ""
                if not path_part:
                    continue
                resolved = (md.parent / path_part).resolve()
                checked_links += 1
                if not resolved.exists():
                    errors.append(f"{rel}:{idx}: broken local link {target!r} -> {resolved}")
                    continue
                referenced_assets.add(resolved)
                if anchor_part and resolved.suffix.lower() == ".md":
                    checked_anchors += 1
                    if anchor_part not in slugs_by_path.get(resolved, set()):
                        errors.append(
                            f"{rel}:{idx}: broken cross-file anchor {target!r}"
                        )

    # 3. Extracted writing assets (present, non-empty, and referenced)
    assets_dir = ROOT / "写作" / "assets"
    for i in range(1, 5):
        img = (assets_dir / f"image{i}.png").resolve()
        if not img.is_file() or img.stat().st_size == 0:
            errors.append(f"Missing or empty extracted image: 写作/assets/image{i}.png")
    if assets_dir.is_dir():
        for asset in sorted(assets_dir.iterdir()):
            if asset.is_file() and asset.resolve() not in referenced_assets:
                errors.append(f"Orphaned asset not referenced by any markdown: {asset.relative_to(ROOT)}")

    # 4. Speaking keywords tab sanity
    kw_path = ROOT / "口语" / "素材库" / "关键词.md"
    if not kw_path.is_file():
        errors.append("Missing 口语/素材库/关键词.md")
    elif "\t" in kw_path.read_text(encoding="utf-8"):
        errors.append("口语/素材库/关键词.md contains tab characters")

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
        for fname, exp_count in CORPUS_EXPECTED.items():
            fpath = corpus_dir / fname
            if fpath.is_file():
                secs = re.findall(r"^## \d+$", fpath.read_text(encoding="utf-8"), flags=re.M)
                if len(secs) != exp_count:
                    errors.append(
                        f"写作/语料库/{fname}: expected {exp_count} items, found {len(secs)}"
                    )

    # 6. Vocabulary table exact consistency (单词本.xlsx vs 单词表.md)
    xlsx_path = ROOT / "背单词" / "单词本.xlsx"
    vocab_md_path = ROOT / "背单词" / "单词表.md"
    entries, _ = vocab_tool.load_vocab(xlsx_path)
    if not vocab_md_path.is_file():
        errors.append("Missing 背单词/单词表.md")
    else:
        expected_md = vocab_tool.render_vocab_markdown(entries)
        actual_md = vocab_md_path.read_text(encoding="utf-8")
        if actual_md != expected_md:
            errors.append(
                "背单词/单词表.md is out of sync with 单词本.xlsx; re-run: "
                "python3 背单词/word.py --export-md 背单词/单词表.md"
            )

    stats = {
        "md_files": len(md_files),
        "checked_links": checked_links,
        "checked_anchors": checked_anchors,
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
        f"{stats['checked_anchors']} anchors, "
        f"{stats['corpus_items']} corpus items, "
        f"{stats['vocab_entries']} vocab entries verified."
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
