#!/usr/bin/env python3
"""Zero-dependency IELTS vocabulary practice CLI reading 单词本.xlsx."""

from __future__ import annotations

import argparse
import json
import os
import random
import re
import sys
import tempfile
import zipfile
import xml.etree.ElementTree as ET
from dataclasses import asdict, dataclass
from datetime import datetime, timezone
from pathlib import Path


@dataclass
class WordEntry:
    word: str
    meaning: str


@dataclass
class ProgressRecord:
    word: str
    correct: int = 0
    wrong: int = 0
    streak: int = 0
    needs_review: bool = False
    last_practiced: str = ""


HEADER_TOKENS = {
    "基础",
    "单词",
    "word",
    "english",
    "释义",
    "meaning",
    "chinese",
    "中文",
}

_CELL_COL_RE = re.compile(r"^([A-Za-z]+)")


def normalize_space(text: str) -> str:
    return " ".join(text.split())


def normalize_meaning(text: str) -> str:
    lines = [normalize_space(line) for line in text.replace("\r\n", "\n").splitlines()]
    return " ".join(line for line in lines if line)


def is_header_row(col0: str, col1: str) -> bool:
    return col0.lower() in HEADER_TOKENS or col1.lower() in HEADER_TOKENS


def col_ref_to_index(ref: str) -> int:
    match = _CELL_COL_RE.match(ref)
    if not match:
        return -1
    idx = 0
    for ch in match.group(1).upper():
        idx = idx * 26 + (ord(ch) - ord("A") + 1)
    return idx - 1


def _local_name(tag: str) -> str:
    return tag.rsplit("}", 1)[-1]


def _extract_text(element: ET.Element) -> str:
    return "".join(elem.text or "" for elem in element.iter() if _local_name(elem.tag) == "t")


def _resolve_sheet_entry(z: zipfile.ZipFile, sheet_name: str) -> tuple[str, str]:
    names = set(z.namelist())
    if "xl/workbook.xml" in names and "xl/_rels/workbook.xml.rels" in names:
        wb_tree = ET.fromstring(z.read("xl/workbook.xml"))
        rels_tree = ET.fromstring(z.read("xl/_rels/workbook.xml.rels"))

        rid_to_target: dict[str, str] = {}
        for rel in rels_tree:
            rid = rel.attrib.get("Id")
            target = rel.attrib.get("Target", "")
            if rid and target:
                norm = target.lstrip("/")
                if not norm.startswith("xl/"):
                    norm = f"xl/{norm}"
                rid_to_target[rid] = norm

        sheets: list[tuple[str, str]] = []
        for elem in wb_tree.iter():
            if _local_name(elem.tag) == "sheet":
                name = elem.attrib.get("name", "")
                rid = next(
                    (v for k, v in elem.attrib.items() if k.endswith("}id") or k == "id"),
                    "",
                )
                target = rid_to_target.get(rid, "")
                if target in names:
                    sheets.append((name, target))

        for name, target in sheets:
            if name == sheet_name:
                return name, target
        if sheets:
            return sheets[0]

    fallback = "xl/worksheets/sheet1.xml"
    if fallback in names:
        return "Sheet1", fallback
    raise ValueError("工作簿中未找到任何可用工作表")


def load_vocab(xlsx_path: str | Path, sheet_name: str = "Sheet1") -> tuple[list[WordEntry], str]:
    path = Path(xlsx_path)
    if not path.is_file():
        raise FileNotFoundError(f"找不到词表文件: {path}")

    with zipfile.ZipFile(path, "r") as z:
        shared_strings: list[str] = []
        if "xl/sharedStrings.xml" in z.namelist():
            ss_tree = ET.fromstring(z.read("xl/sharedStrings.xml"))
            for si in ss_tree:
                if _local_name(si.tag) == "si":
                    shared_strings.append(_extract_text(si))

        used_sheet, sheet_entry = _resolve_sheet_entry(z, sheet_name)
        sheet_tree = ET.fromstring(z.read(sheet_entry))

    entries: list[WordEntry] = []
    index_by_key: dict[str, int] = {}
    seen_non_empty = False

    for row_el in sheet_tree.iter():
        if _local_name(row_el.tag) != "row":
            continue
        cells: dict[int, str] = {}
        fallback_col = 0
        for cell in row_el:
            if _local_name(cell.tag) != "c":
                continue
            ref = cell.attrib.get("r", "")
            col_idx = col_ref_to_index(ref) if ref else fallback_col
            fallback_col = col_idx + 1
            if col_idx not in (0, 1):
                continue

            ctype = cell.attrib.get("t", "")
            value = ""
            if ctype == "inlineStr":
                for ch in cell:
                    if _local_name(ch.tag) == "is":
                        value = _extract_text(ch)
                        break
            else:
                v_el = next((ch for ch in cell if _local_name(ch.tag) == "v"), None)
                if v_el is not None and v_el.text is not None:
                    if ctype == "s":
                        try:
                            sidx = int(v_el.text)
                        except ValueError:
                            value = ""
                        else:
                            if 0 <= sidx < len(shared_strings):
                                value = shared_strings[sidx]
                    elif ctype == "b":
                        value = "TRUE" if v_el.text == "1" else "FALSE"
                    else:
                        value = v_el.text
            cells[col_idx] = value

        word = normalize_space(cells.get(0, ""))
        meaning = normalize_meaning(cells.get(1, ""))
        if not word or not meaning:
            continue
        if not seen_non_empty:
            seen_non_empty = True
            if is_header_row(word, meaning):
                continue

        key = word.lower()
        if key in index_by_key:
            existing = entries[index_by_key[key]]
            if meaning not in existing.meaning:
                existing.meaning = f"{existing.meaning}；{meaning}"
            continue

        index_by_key[key] = len(entries)
        entries.append(WordEntry(word=word, meaning=meaning))

    return entries, used_sheet


def resolve_vocab_path(user_path: str | None) -> Path:
    if user_path:
        p = Path(user_path)
        if not p.is_file():
            raise FileNotFoundError(f"找不到指定的词表文件: {p}")
        return p

    script_dir = Path(__file__).resolve().parent
    candidates = [
        Path.cwd() / "单词本.xlsx",
        Path.cwd() / "背单词" / "单词本.xlsx",
        script_dir / "单词本.xlsx",
    ]
    for candidate in candidates:
        if candidate.is_file():
            return candidate
    raise FileNotFoundError(
        "未找到 单词本.xlsx，请使用 --file 指定路径（已尝试: "
        + ", ".join(str(c) for c in candidates)
        + ")"
    )


def default_progress_path(vocab_path: Path, user_progress: str | None) -> Path:
    if user_progress:
        return Path(user_progress)
    return vocab_path.resolve().parent / ".progress.json"


def load_progress(progress_path: Path) -> dict[str, ProgressRecord]:
    if not progress_path.is_file():
        return {}
    with progress_path.open("r", encoding="utf-8") as f:
        raw = json.load(f)
    if not isinstance(raw, dict):
        raise ValueError("进度文件顶层结构必须是 JSON 对象")
    progress: dict[str, ProgressRecord] = {}
    for key, val in raw.items():
        if not isinstance(val, dict):
            continue
        norm_key = str(key).lower()
        progress[norm_key] = ProgressRecord(
            word=str(val.get("word", key)),
            correct=int(val.get("correct", 0)),
            wrong=int(val.get("wrong", 0)),
            streak=int(val.get("streak", 0)),
            needs_review=bool(val.get("needs_review", False)),
            last_practiced=str(val.get("last_practiced", "")),
        )
    return progress


def save_progress(progress_path: Path, progress: dict[str, ProgressRecord]) -> None:
    progress_path.parent.mkdir(parents=True, exist_ok=True)
    payload = {k: asdict(v) for k, v in sorted(progress.items())}
    fd, tmp_name = tempfile.mkstemp(
        prefix=".progress.", suffix=".tmp", dir=str(progress_path.parent)
    )
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump(payload, f, ensure_ascii=False, indent=2)
            f.write("\n")
        os.replace(tmp_name, progress_path)
    except Exception:
        if os.path.exists(tmp_name):
            os.unlink(tmp_name)
        raise


def utc_now_iso() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def record_attempt(
    progress: dict[str, ProgressRecord], entry: WordEntry, passed_first_try: bool
) -> None:
    key = entry.word.lower()
    rec = progress.get(key)
    if rec is None:
        rec = ProgressRecord(word=entry.word)
        progress[key] = rec
    else:
        rec.word = entry.word

    if passed_first_try:
        rec.correct += 1
        rec.streak += 1
        rec.needs_review = False
    else:
        rec.wrong += 1
        rec.streak = 0
        rec.needs_review = True
    rec.last_practiced = utc_now_iso()


def mask_hint(word: str) -> str:
    masked: list[str] = []
    for part in word.split():
        n = len(part)
        if n <= 2:
            masked.append("*" * n)
            continue
        middle = "".join("_" if ch.isalnum() else ch for ch in part[1:-1])
        masked.append(f"{part[0]}{middle}{part[-1]}({n})")
    return " ".join(masked)


def match_word(user_input: str, target: str, case_sensitive: bool) -> bool:
    a = normalize_space(user_input)
    b = normalize_space(target)
    return a == b if case_sensitive else a.lower() == b.lower()


def build_choice_options(
    target: WordEntry,
    pool: list[WordEntry],
    rng: random.Random | None = None,
) -> tuple[list[WordEntry], int]:
    """Build up to 4 shuffled options containing target and distinct distractors."""
    chooser = rng if rng is not None else random
    target_word_key = target.word.lower()
    seen_meanings = {target.meaning}
    distractors: list[WordEntry] = []

    candidates = [e for e in pool if e.word.lower() != target_word_key]
    chooser.shuffle(candidates)
    for item in candidates:
        if item.meaning in seen_meanings:
            continue
        seen_meanings.add(item.meaning)
        distractors.append(item)
        if len(distractors) == 3:
            break

    options = [target, *distractors]
    chooser.shuffle(options)
    correct_idx = next(
        idx for idx, opt in enumerate(options) if opt.word.lower() == target_word_key
    )
    return options, correct_idx


def _safe_input(prompt: str) -> str | None:
    try:
        return input(prompt).strip()
    except (EOFError, KeyboardInterrupt):
        print()
        return None


def run_round(
    deck: list[WordEntry],
    mode: str,
    case_sensitive: bool,
    progress: dict[str, ProgressRecord] | None = None,
    pool: list[WordEntry] | None = None,
    on_update=None,
) -> tuple[list[WordEntry], int, int, bool]:
    wrong: list[WordEntry] = []
    correct_count = 0
    answered_count = 0
    option_pool = pool if pool is not None else deck

    for idx, item in enumerate(deck, 1):
        print(f"\n[{idx}/{len(deck)}] ", end="")
        if mode == "zh2en":
            print(f"释义: {item.meaning}")
        elif mode == "copy":
            print(f"{item.word} | {item.meaning}")
        elif mode == "choice":
            print(f"单词: {item.word}")
            options, correct_idx = build_choice_options(item, option_pool)
            for opt_num, opt in enumerate(options, 1):
                print(f"  {opt_num}. {opt.meaning}")
            first_try = True
            while True:
                raw = _safe_input(f"请选择 1-{len(options)}（'0'/'s' 跳过，'q' 退出）: ")
                if raw is None:
                    return wrong, correct_count, answered_count, True
                cleaned = normalize_space(raw)
                lower = cleaned.lower()
                if lower == "q":
                    return wrong, correct_count, answered_count, True
                if lower in {"0", "s"}:
                    print(f"已跳过，正确选项: {correct_idx + 1}. {item.meaning}")
                    answered_count += 1
                    wrong.append(item)
                    if progress is not None:
                        record_attempt(progress, item, False)
                        if on_update is not None:
                            on_update()
                    break
                if cleaned == "" or not cleaned.isdigit() or not (1 <= int(cleaned) <= len(options)):
                    print(f"请输入有效选项 1-{len(options)}（'0' 跳过，'q' 退出）。")
                    continue

                picked = int(cleaned) - 1
                if picked == correct_idx:
                    print("正确!")
                    answered_count += 1
                    if first_try:
                        correct_count += 1
                    else:
                        wrong.append(item)
                    if progress is not None:
                        record_attempt(progress, item, first_try)
                        if on_update is not None:
                            on_update()
                    break

                first_try = False
                print(
                    f"选错了，正确选项是 {correct_idx + 1}. {item.meaning}（已记入错题）。"
                )
                answered_count += 1
                wrong.append(item)
                if progress is not None:
                    record_attempt(progress, item, False)
                    if on_update is not None:
                        on_update()
                break
            continue
        else:
            print(f"单词: {item.word}")
            line = _safe_input("请先回忆释义，按回车查看答案（输入 'q' 退出）: ")
            if line is None or line.lower() == "q":
                return wrong, correct_count, answered_count, True
            print(f"参考释义: {item.meaning}")
            mark = _safe_input("记住了吗？(回车/y 记住，n 未记住，q 退出): ")
            if mark is None or mark.lower() == "q":
                return wrong, correct_count, answered_count, True
            answered_count += 1
            remembered = mark.lower() in {"", "y", "yes", "1"}
            if remembered:
                correct_count += 1
            else:
                wrong.append(item)
            if progress is not None:
                record_attempt(progress, item, remembered)
                if on_update is not None:
                    on_update()
            continue

        first_try = True
        while True:
            prompt = "请抄写英文: " if mode == "copy" else "请输入英文: "
            raw = _safe_input(prompt)
            if raw is None:
                return wrong, correct_count, answered_count, True
            cleaned = normalize_space(raw)
            if cleaned == "":
                print("输入不能为空，请重新输入（输入 '?' 看提示，'0' 跳过，'q' 退出）。")
                continue
            lower = cleaned.lower()

            if lower == "q":
                return wrong, correct_count, answered_count, True
            if lower in {"?", "h"}:
                print(f"提示: {mask_hint(item.word)}")
                continue
            if lower in {"0", "s"}:
                print(f"已跳过，正确答案: {item.word}")
                answered_count += 1
                wrong.append(item)
                if progress is not None:
                    record_attempt(progress, item, False)
                    if on_update is not None:
                        on_update()
                break

            if match_word(cleaned, item.word, case_sensitive):
                print("正确!")
                answered_count += 1
                if first_try:
                    correct_count += 1
                else:
                    wrong.append(item)
                if progress is not None:
                    record_attempt(progress, item, first_try)
                    if on_update is not None:
                        on_update()
                break

            first_try = False
            print("拼写有误，请重试（输入 '?' 看提示，'0' 跳过，'q' 退出）。")

    return wrong, correct_count, answered_count, False


def print_summary(answered: int, correct: int, wrong: list[WordEntry]) -> None:
    print("\n========== 本轮统计 ==========")
    if answered == 0:
        print("本次尚未完成任何单词。")
        return
    acc = correct * 100.0 / answered
    print(f"已完成: {answered} 词 | 一次答对: {correct} 词 | 准确率: {acc:.1f}%")
    if wrong:
        print(f"需巩固词条 ({len(wrong)}):")
        for item in wrong:
            print(f"  - {item.word:<20} {item.meaning}")
    else:
        print("全部掌握，表现很棒!")


def print_global_stats(
    entries: list[WordEntry], progress: dict[str, ProgressRecord], progress_path: Path
) -> None:
    total_words = len(entries)
    by_key = {e.word.lower(): e for e in entries}

    learned = 0
    total_correct = 0
    total_wrong = 0
    review_list: list[tuple[WordEntry, ProgressRecord]] = []

    for key, entry in by_key.items():
        rec = progress.get(key)
        if rec is None:
            continue
        if rec.correct > 0 or rec.wrong > 0:
            learned += 1
        total_correct += rec.correct
        total_wrong += rec.wrong
        if rec.needs_review:
            review_list.append((entry, rec))

    total_attempts = total_correct + total_wrong
    coverage = (learned * 100.0 / total_words) if total_words else 0.0
    acc = (total_correct * 100.0 / total_attempts) if total_attempts else 0.0

    print("========== 全局学习统计 ==========")
    print(f"进度文件: {progress_path}")
    print(f"词表总词数: {total_words}")
    print(f"已学词数: {learned} ({coverage:.1f}%) | 未学新词: {total_words - learned}")
    print(
        f"累计作答: {total_attempts} 次 | 答对: {total_correct} | 答错: {total_wrong} | 历史正确率: {acc:.1f}%"
    )
    print(f"待复习错题: {len(review_list)} 词")
    if review_list:
        review_list.sort(key=lambda pair: pair[0].word.lower())
        for entry, rec in review_list:
            print(
                f"  - {entry.word:<20} (错 {rec.wrong} / 对 {rec.correct}) {entry.meaning}"
            )


def search_vocab(entries: list[WordEntry], keyword: str) -> list[WordEntry]:
    kw = normalize_space(keyword).lower()
    if not kw:
        return []
    return [
        entry
        for entry in entries
        if kw in entry.word.lower() or kw in entry.meaning.lower()
    ]


def _escape_md_cell(text: str) -> str:
    return text.replace("|", "\\|").replace("\r\n", " ").replace("\n", " ")


def render_vocab_markdown(entries: list[WordEntry]) -> str:
    sorted_entries = sorted(entries, key=lambda e: e.word.lower())
    phrases = [e for e in sorted_entries if " " in e.word]

    groups: dict[str, list[WordEntry]] = {}
    for entry in sorted_entries:
        first = entry.word[0].upper()
        letter = first if "A" <= first <= "Z" else "#"
        groups.setdefault(letter, []).append(entry)

    letters = sorted(k for k in groups if k != "#")
    if "#" in groups:
        letters.append("#")

    lines: list[str] = [
        f"# 雅思单词表（共 {len(sorted_entries)} 词）",
        "",
        "> 本文件由 [word.py](word.py)（或 [word.go](word.go)）从 [单词本.xlsx](单词本.xlsx) 自动导出，方便在 GitHub / 编辑器中直接检索与复习。",
        "",
        "## 快速导航",
        "",
    ]
    if phrases:
        lines.append(
            f"- [高频词组速查（{len(phrases)} 条）](#高频词组速查共-{len(phrases)}-条)"
        )
    lines.append(
        "- 按首字母浏览："
        + " · ".join(f"[{letter}](#{letter.lower()})" for letter in letters)
    )
    lines.append("")

    if phrases:
        lines.extend(
            [
                f"## 高频词组速查（共 {len(phrases)} 条）",
                "",
                "| # | 词组 / 表达 | 中文释义 |",
                "| --- | --- | --- |",
            ]
        )
        for idx, entry in enumerate(phrases, 1):
            lines.append(
                f"| {idx} | **{_escape_md_cell(entry.word)}** | {_escape_md_cell(entry.meaning)} |"
            )
        lines.append("")

    lines.extend(["## 完整词表（按字母分组）", ""])
    global_idx = 0
    for letter in letters:
        lines.append(f"### {letter}")
        lines.append("")
        lines.append("| # | 单词 / 词组 | 中文释义 |")
        lines.append("| --- | --- | --- |")
        for entry in groups[letter]:
            global_idx += 1
            lines.append(
                f"| {global_idx} | **{_escape_md_cell(entry.word)}** | {_escape_md_cell(entry.meaning)} |"
            )
        lines.append("")

    return "\n".join(lines).rstrip() + "\n"


def export_vocab_markdown(entries: list[WordEntry], out_path: str | Path) -> Path:
    target = Path(out_path)
    target.parent.mkdir(parents=True, exist_ok=True)
    content = render_vocab_markdown(entries)
    target.write_text(content, encoding="utf-8")
    return target


def filter_deck(
    entries: list[WordEntry],
    progress: dict[str, ProgressRecord],
    only_wrong: bool,
    only_new: bool,
) -> list[WordEntry]:
    if only_wrong:
        return [
            e
            for e in entries
            if (rec := progress.get(e.word.lower())) is not None and rec.needs_review
        ]
    if only_new:
        return [
            e
            for e in entries
            if (rec := progress.get(e.word.lower())) is None
            or (rec.correct == 0 and rec.wrong == 0)
        ]
    return list(entries)


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="IELTS 单词本命令行背诵工具（零第三方依赖）",
    )
    parser.add_argument(
        "--file",
        default=None,
        help="词表 Excel 路径（默认自动查找 单词本.xlsx）",
    )
    parser.add_argument(
        "--sheet",
        default="Sheet1",
        help="工作表名称（若不存在则回退到第一个工作表，默认: Sheet1）",
    )
    parser.add_argument(
        "--mode",
        choices=("zh2en", "en2zh", "choice", "copy"),
        default="zh2en",
        help="练习模式: zh2en（看中文拼英文，默认）、en2zh（看英文回忆释义）、choice（四选一速刷）、copy（抄写巩固）",
    )
    parser.add_argument(
        "--limit",
        type=int,
        default=0,
        help="本次抽查词数（0 表示全部）",
    )
    parser.add_argument(
        "--case",
        action="store_true",
        help="是否区分英文大小写（默认忽略大小写）",
    )
    parser.add_argument(
        "--no-review",
        action="store_true",
        help="结束后跳过错题重练提示",
    )
    parser.add_argument(
        "--progress",
        default=None,
        help="学习进度文件路径（默认与 单词本.xlsx 同目录的 .progress.json）",
    )
    parser.add_argument(
        "--no-save",
        action="store_true",
        help="本次练习不保存学习进度到磁盘",
    )
    parser.add_argument(
        "--wrong",
        action="store_true",
        help="仅练习历史待复习错题",
    )
    parser.add_argument(
        "--new",
        action="store_true",
        help="仅练习尚未学过的新词",
    )
    parser.add_argument(
        "--stats",
        action="store_true",
        help="显示全局学习统计并退出",
    )
    parser.add_argument(
        "--search",
        default=None,
        help="按英文单词或中文释义关键字模糊查询词表并退出",
    )
    parser.add_argument(
        "--reset-progress",
        action="store_true",
        help="清除本地学习进度文件并退出",
    )
    parser.add_argument(
        "--export-md",
        default=None,
        help="将词表导出为 Markdown 文件路径并退出",
    )
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    args = parse_args(argv)
    if args.wrong and args.new:
        print("参数错误: --wrong 与 --new 不能同时使用。", file=sys.stderr)
        return 2
    if args.limit < 0:
        print("参数错误: --limit 不能为负数。", file=sys.stderr)
        return 2
    if args.export_md is not None and not args.export_md.strip():
        print("参数错误: --export-md 路径不能为空。", file=sys.stderr)
        return 2
    if args.search is not None and not normalize_space(args.search):
        print("参数错误: --search 关键字不能为空。", file=sys.stderr)
        return 2

    try:
        xlsx_path = resolve_vocab_path(args.file)
        entries, sheet_used = load_vocab(xlsx_path, args.sheet)
    except Exception as exc:
        print(f"加载词表失败: {exc}", file=sys.stderr)
        return 1

    if not entries:
        print("词表为空，未找到有效单词。", file=sys.stderr)
        return 1

    progress_path = default_progress_path(xlsx_path, args.progress)

    if args.reset_progress:
        if progress_path.is_file():
            progress_path.unlink()
            print(f"已清除学习进度文件: {progress_path}")
        else:
            print(f"未找到进度文件，无需清除: {progress_path}")
        return 0

    if args.export_md is not None:
        out_path = export_vocab_markdown(entries, args.export_md.strip())
        print(f"已导出 {len(entries)} 个词条到 Markdown: {out_path}")
        return 0

    if args.search is not None:
        matches = search_vocab(entries, args.search)
        if not matches:
            print(f"未找到包含 {args.search!r} 的词条。")
            return 0
        print(f"共找到 {len(matches)} 条匹配 {args.search!r} 的词条:")
        for idx, item in enumerate(matches, 1):
            print(f"  {idx:3d}. {item.word:<22} {item.meaning}")
        return 0

    try:
        progress = load_progress(progress_path)
    except (OSError, json.JSONDecodeError, ValueError, TypeError) as exc:
        print(f"读取学习进度失败: {exc}", file=sys.stderr)
        return 1

    if args.stats:
        print_global_stats(entries, progress, progress_path)
        return 0

    deck = filter_deck(entries, progress, args.wrong, args.new)
    if not deck:
        if args.wrong:
            print("当前没有待复习的错题。")
        elif args.new:
            print("全部单词都已练习过，暂无新词。")
        return 0

    random.shuffle(deck)
    if args.limit > 0:
        deck = deck[: args.limit]

    scope_label = "错题本" if args.wrong else ("新词" if args.new else "全量")
    print(
        f"词表: {xlsx_path} (Sheet: {sheet_used}) | 范围: {scope_label} ({len(deck)}/{len(entries)} 词) | 模式: {args.mode}"
    )
    if args.mode == "choice":
        print("操作提示: 输入选项编号 1-4 作答 | '0' 或 's' 跳过并记入错题 | 'q' 提前结束")
    else:
        print("操作提示: 输入 '?' 或 'h' 查看提示 | '0' 或 's' 跳过并记入错题 | 'q' 提前结束")

    active_progress = None if args.no_save else progress
    on_update = (lambda: save_progress(progress_path, progress)) if not args.no_save else None
    try:
        wrong, correct, answered, quit_early = run_round(
            deck, args.mode, args.case, active_progress, pool=entries, on_update=on_update
        )
        print_summary(answered, correct, wrong)

        while not quit_early and not args.no_review and wrong:
            ans = _safe_input(f"\n是否立即重练这 {len(wrong)} 个错题？(y/n): ")
            if ans is None or ans.lower() not in {"y", "yes"}:
                break
            random.shuffle(wrong)
            wrong, correct, answered, quit_early = run_round(
                wrong, args.mode, args.case, active_progress, pool=entries, on_update=on_update
            )
            print_summary(answered, correct, wrong)
    finally:
        if not args.no_save and progress:
            save_progress(progress_path, progress)

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
