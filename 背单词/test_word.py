#!/usr/bin/env python3
"""Unit tests for 背单词/word.py using only the Python standard library."""

from __future__ import annotations

import contextlib
import io
import json
import subprocess
import sys
import tempfile
import unittest
import zipfile
from pathlib import Path

MODULE_DIR = Path(__file__).resolve().parent
if str(MODULE_DIR) not in sys.path:
    sys.path.insert(0, str(MODULE_DIR))

import word  # noqa: E402

REAL_XLSX = MODULE_DIR / "单词本.xlsx"
WORD_SCRIPT = MODULE_DIR / "word.py"


def _build_minimal_xlsx(
    path: Path, sheet_name: str = "Vocab", leading_blank_row: bool = False
) -> None:
    content_types = """<?xml version="1.0" encoding="UTF-8"?>
<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">
  <Default Extension="rels" ContentType="application/vnd.openxmlformats-officedocument.relationships+xml"/>
  <Default Extension="xml" ContentType="application/xml"/>
  <Override PartName="/xl/workbook.xml" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet.main+xml"/>
  <Override PartName="/xl/worksheets/sheet1.xml" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.worksheet+xml"/>
</Types>"""

    rels = """<?xml version="1.0" encoding="UTF-8"?>
<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">
  <Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/officeDocument" Target="xl/workbook.xml"/>
</Relationships>"""

    workbook = f"""<?xml version="1.0" encoding="UTF-8"?>
<workbook xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main"
          xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships">
  <sheets>
    <sheet name="{sheet_name}" sheetId="1" r:id="rId1"/>
  </sheets>
</workbook>"""

    wb_rels = """<?xml version="1.0" encoding="UTF-8"?>
<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">
  <Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/worksheet" Target="worksheets/sheet1.xml"/>
</Relationships>"""

    blank_prefix = (
        '<row r="1"><c r="A1" t="inlineStr"><is><t>  </t></is></c></row>\n    '
        if leading_blank_row
        else ""
    )
    offset = 1 if leading_blank_row else 0
    sheet1 = f"""<?xml version="1.0" encoding="UTF-8"?>
<worksheet xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main">
  <sheetData>
    {blank_prefix}<row r="{1 + offset}">
      <c r="A{1 + offset}" t="inlineStr"><is><t>word</t></is></c>
      <c r="B{1 + offset}" t="inlineStr"><is><t>meaning</t></is></c>
    </row>
    <row r="{2 + offset}">
      <c r="A{2 + offset}" t="inlineStr"><is><t>alpha</t></is></c>
      <c r="B{2 + offset}" t="inlineStr"><is><t>第一个字母</t></is></c>
    </row>
    <row r="{3 + offset}">
      <c r="A{3 + offset}" t="inlineStr"><is><t>onlyone</t></is></c>
    </row>
    <row r="{4 + offset}">
      <c r="A{4 + offset}" t="inlineStr"><is><t>  </t></is></c>
      <c r="B{4 + offset}" t="inlineStr"><is><t>blank</t></is></c>
    </row>
    <row r="{5 + offset}">
      <c r="A{5 + offset}" t="inlineStr"><is><t>beta  test</t></is></c>
      <c r="B{5 + offset}" t="inlineStr"><is><t>测试|词条</t></is></c>
    </row>
  </sheetData>
</worksheet>"""

    with zipfile.ZipFile(path, "w") as z:
        z.writestr("[Content_Types].xml", content_types)
        z.writestr("_rels/.rels", rels)
        z.writestr("xl/workbook.xml", workbook)
        z.writestr("xl/_rels/workbook.xml.rels", wb_rels)
        z.writestr("xl/worksheets/sheet1.xml", sheet1)


class WordCliTests(unittest.TestCase):
    def test_load_real_workbook(self) -> None:
        entries, sheet = word.load_vocab(REAL_XLSX)
        self.assertEqual(sheet, "Sheet1")
        self.assertEqual(len(entries), 224)
        by_word = {e.word.lower(): e for e in entries}
        self.assertNotIn("基础", by_word)
        self.assertIn("wipe out", by_word)
        self.assertIn("let off steam", by_word)
        self.assertNotIn("\n", by_word["matter"].meaning)
        for dup in ("prey", "respective"):
            self.assertIn("；", by_word[dup].meaning)
        self.assertIn("迁徙", by_word["migrate"].meaning)

    def test_load_inline_str_and_sheet_fallback(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            xlsx = Path(tmp) / "sample.xlsx"
            _build_minimal_xlsx(xlsx, sheet_name="CustomSheet")
            entries, used = word.load_vocab(xlsx, sheet_name="NonExistent")
            self.assertEqual(used, "CustomSheet")
            self.assertEqual([e.word for e in entries], ["alpha", "beta test"])
            self.assertEqual(entries[1].meaning, "测试|词条")

    def test_match_word_and_mask_hint(self) -> None:
        self.assertTrue(word.match_word("  WIPE   out ", "wipe out", False))
        self.assertFalse(word.match_word("Wipe out", "wipe out", True))
        self.assertEqual(word.mask_hint("to"), "**")
        self.assertEqual(word.mask_hint("otter"), "o___r(5)")
        self.assertEqual(word.mask_hint("well-known"), "w___-____n(10)")
        self.assertEqual(word.mask_hint("wipe out"), "w__e(4) o_t(3)")

    def test_progress_persistence_wrong_new_stats_reset(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tmp_dir = Path(tmp)
            xlsx = tmp_dir / "mini.xlsx"
            prog = tmp_dir / "progress.json"
            _build_minimal_xlsx(xlsx)

            # 1. Initial stats: 0 learned
            buf = io.StringIO()
            with contextlib.redirect_stdout(buf):
                rc = word.main(["--file", str(xlsx), "--progress", str(prog), "--stats"])
            self.assertEqual(rc, 0)
            self.assertIn("已学词数: 0 (0.0%) | 未学新词: 2", buf.getvalue())

            # 2. Practice with --no-save: should not create progress file
            old_stdin = sys.stdin
            try:
                sys.stdin = io.StringIO("alpha\nbeta test\n")
                with contextlib.redirect_stdout(io.StringIO()):
                    rc = word.main(
                        [
                            "--file",
                            str(xlsx),
                            "--progress",
                            str(prog),
                            "--mode",
                            "zh2en",
                            "--no-save",
                            "--no-review",
                        ]
                    )
                self.assertEqual(rc, 0)
                self.assertFalse(prog.exists())

                # 3. Skip 1st word and quit 2nd: creates progress with 1 needs_review
                sys.stdin = io.StringIO("0\nq\n")
                with contextlib.redirect_stdout(io.StringIO()):
                    rc = word.main(
                        [
                            "--file",
                            str(xlsx),
                            "--progress",
                            str(prog),
                            "--mode",
                            "zh2en",
                            "--no-review",
                        ]
                    )
                self.assertEqual(rc, 0)
                self.assertTrue(prog.is_file())
                data = json.loads(prog.read_text(encoding="utf-8"))
                self.assertEqual(len(data), 1)
                wrong_word = next(iter(data.values()))["word"]
                self.assertTrue(next(iter(data.values()))["needs_review"])

                # 4. --new should now run only the remaining unlearned word (1/2)
                sys.stdin = io.StringIO("q\n")
                buf_new = io.StringIO()
                with contextlib.redirect_stdout(buf_new):
                    rc = word.main(
                        ["--file", str(xlsx), "--progress", str(prog), "--new"]
                    )
                self.assertEqual(rc, 0)
                self.assertIn("范围: 新词 (1/2 词)", buf_new.getvalue())

                # 5. --wrong should run only the missed word and clear needs_review on pass
                sys.stdin = io.StringIO(f"{wrong_word}\n")
                buf_wrong = io.StringIO()
                with contextlib.redirect_stdout(buf_wrong):
                    rc = word.main(
                        [
                            "--file",
                            str(xlsx),
                            "--progress",
                            str(prog),
                            "--wrong",
                            "--no-review",
                        ]
                    )
                self.assertEqual(rc, 0)
                self.assertIn("范围: 错题本 (1/2 词)", buf_wrong.getvalue())
                self.assertIn("正确!", buf_wrong.getvalue())
            finally:
                sys.stdin = old_stdin

            # 6. --wrong again should report no pending mistakes
            buf_empty_wrong = io.StringIO()
            with contextlib.redirect_stdout(buf_empty_wrong):
                rc = word.main(["--file", str(xlsx), "--progress", str(prog), "--wrong"])
            self.assertEqual(rc, 0)
            self.assertIn("当前没有待复习的错题", buf_empty_wrong.getvalue())

            # 7. --reset-progress deletes progress file
            buf_reset = io.StringIO()
            with contextlib.redirect_stdout(buf_reset):
                rc = word.main(
                    ["--file", str(xlsx), "--progress", str(prog), "--reset-progress"]
                )
            self.assertEqual(rc, 0)
            self.assertFalse(prog.exists())

    def test_search_and_export_md(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            out_md = Path(tmp) / "vocab.md"
            buf_export = io.StringIO()
            with contextlib.redirect_stdout(buf_export):
                rc = word.main(
                    ["--file", str(REAL_XLSX), "--export-md", str(out_md)]
                )
            self.assertEqual(rc, 0)
            content = out_md.read_text(encoding="utf-8")
            self.assertIn("# 雅思单词表（共 224 词）", content)
            self.assertIn("| 14 | **wipe out** | (词组)消灭 |", content)
            for line in content.splitlines():
                if line.startswith("|"):
                    self.assertTrue(line.endswith("|"), f"Malformed table row: {line}")

        buf_search = io.StringIO()
        with contextlib.redirect_stdout(buf_search):
            rc = word.main(["--file", str(REAL_XLSX), "--search", "消灭"])
        self.assertEqual(rc, 0)
        self.assertIn("wipe out", buf_search.getvalue())

        buf_none = io.StringIO()
        with contextlib.redirect_stdout(buf_none):
            rc = word.main(["--file", str(REAL_XLSX), "--search", "zzzz_not_found"])
        self.assertEqual(rc, 0)
        self.assertIn("未找到包含", buf_none.getvalue())

    def test_cli_modes_end_to_end(self) -> None:
        help_res = subprocess.run(
            [sys.executable, str(WORD_SCRIPT), "--help"],
            text=True,
            capture_output=True,
            check=False,
        )
        self.assertEqual(help_res.returncode, 0)
        self.assertIn("--wrong", help_res.stdout)

        conflict_res = subprocess.run(
            [sys.executable, str(WORD_SCRIPT), "--wrong", "--new"],
            text=True,
            capture_output=True,
            check=False,
        )
        self.assertEqual(conflict_res.returncode, 2)

        with tempfile.TemporaryDirectory() as tmp:
            prog = Path(tmp) / "cli_prog.json"
            for mode, stdin_data, expected in (
                ("zh2en", "?\n0\nq\n", "提示:"),
                ("en2zh", "\ny\nq\n", "参考释义:"),
                ("choice", "\n0\nq\n", "正确选项:"),
                ("copy", "bad_input\n0\nq\n", "拼写有误"),
            ):
                res = subprocess.run(
                    [
                        sys.executable,
                        str(WORD_SCRIPT),
                        "--file",
                        str(REAL_XLSX),
                        "--progress",
                        str(prog),
                        "--mode",
                        mode,
                        "--limit",
                        "2",
                        "--no-review",
                    ],
                    input=stdin_data,
                    text=True,
                    capture_output=True,
                    check=False,
                )
                self.assertEqual(res.returncode, 0, res.stderr)
                self.assertIn(expected, res.stdout)

    def test_empty_input_does_not_penalize(self) -> None:
        deck = [word.WordEntry(word="alpha", meaning="甲")]
        old_stdin = sys.stdin
        try:
            for mode in ("zh2en", "copy"):
                sys.stdin = io.StringIO("\n   \nalpha\n")
                buf = io.StringIO()
                with contextlib.redirect_stdout(buf):
                    wrong, correct, answered, quit_early = word.run_round(
                        deck, mode, False
                    )
                self.assertFalse(quit_early)
                self.assertEqual(answered, 1)
                self.assertEqual(correct, 1)
                self.assertEqual(wrong, [])
                self.assertIn("输入不能为空", buf.getvalue())
        finally:
            sys.stdin = old_stdin

    def test_leading_blank_row_header_skipped(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            xlsx = Path(tmp) / "blank_top.xlsx"
            _build_minimal_xlsx(xlsx, leading_blank_row=True)
            entries, _ = word.load_vocab(xlsx)
            self.assertEqual([e.word for e in entries], ["alpha", "beta test"])

    def test_validation_and_corrupted_progress(self) -> None:
        for bad_args in (
            ["--limit", "-1"],
            ["--export-md", ""],
            ["--search", "   "],
        ):
            res = subprocess.run(
                [sys.executable, str(WORD_SCRIPT), *bad_args],
                text=True,
                capture_output=True,
                check=False,
            )
            self.assertEqual(res.returncode, 2, f"Expected rc=2 for {bad_args}")

        with tempfile.TemporaryDirectory() as tmp:
            bad_prog = Path(tmp) / "bad.json"
            bad_prog.write_text("{not valid json", encoding="utf-8")
            res = subprocess.run(
                [
                    sys.executable,
                    str(WORD_SCRIPT),
                    "--file",
                    str(REAL_XLSX),
                    "--progress",
                    str(bad_prog),
                    "--stats",
                ],
                text=True,
                capture_output=True,
                check=False,
            )
            self.assertEqual(res.returncode, 1)
            self.assertIn("读取学习进度失败", res.stderr)

    def test_export_without_phrases_and_non_ascii_word(self) -> None:
        entries = [
            word.WordEntry(word="éclair", meaning="闪电泡芙"),
            word.WordEntry(word="otter", meaning="水獭"),
        ]
        md = word.render_vocab_markdown(entries)
        self.assertNotIn("## 高频词组速查", md)
        self.assertIn("### #", md)
        self.assertIn("**éclair**", md)

    def test_choice_options_and_progress_callback(self) -> None:
        import random

        pool = [
            word.WordEntry(word="alpha", meaning="甲"),
            word.WordEntry(word="beta", meaning="乙"),
            word.WordEntry(word="gamma", meaning="丙"),
            word.WordEntry(word="delta", meaning="丁"),
            word.WordEntry(word="epsilon", meaning="戊"),
        ]
        rng = random.Random(7)
        options, correct_idx = word.build_choice_options(pool[0], pool, rng)
        self.assertEqual(len(options), 4)
        self.assertEqual(options[correct_idx].word, "alpha")
        self.assertEqual(len({o.meaning for o in options}), 4)

        updates = 0

        def on_update() -> None:
            nonlocal updates
            updates += 1

        old_stdin = sys.stdin
        progress: dict[str, word.ProgressRecord] = {}
        try:
            # Verify answering wrong records mistake and invokes on_update immediately
            sys.stdin = io.StringIO("0\n")
            with contextlib.redirect_stdout(io.StringIO()):
                wrong, correct, answered, quit_early = word.run_round(
                    [pool[0]], "choice", False, progress, pool=pool, on_update=on_update
                )
            self.assertFalse(quit_early)
            self.assertEqual((answered, correct, len(wrong)), (1, 0, 1))
            self.assertEqual(updates, 1)
            self.assertTrue(progress["alpha"].needs_review)
        finally:
            sys.stdin = old_stdin


if __name__ == "__main__":
    unittest.main()
