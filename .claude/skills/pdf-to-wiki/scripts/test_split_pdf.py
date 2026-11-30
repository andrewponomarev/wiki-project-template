"""Тесты split_pdf.py. Запуск: python3 -m unittest discover -s .claude/skills/pdf-to-wiki/scripts

Нужны pypdf и reportlab (pip install pypdf reportlab); без reportlab тесты пропускаются.
"""

import io
import json
import sys
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))
import split_pdf  # noqa: E402

try:
    from reportlab.pdfgen import canvas
except ImportError:  # pragma: no cover
    canvas = None

FILLER = "Text of the page with enough characters to count as real text. " * 4


def make_pdf(path: Path, pages: int, chapters=None, text=FILLER):
    """chapters: список (название, номер страницы с единицы) для закладок."""
    pdf = canvas.Canvas(str(path))
    starts = dict((page, title) for title, page in (chapters or []))
    for page in range(1, pages + 1):
        if page in starts:
            key = f"ch{page}"
            pdf.bookmarkPage(key)
            pdf.addOutlineEntry(starts[page], key, level=0)
        pdf.drawString(50, 800, f"Page {page}. {text}"[:110])
        pdf.drawString(50, 780, text[:110])
        pdf.showPage()
    pdf.save()


def run(*argv):
    out = io.StringIO()
    with redirect_stdout(out):
        code = split_pdf.main([str(a) for a in argv])
    return code, json.loads(out.getvalue()) if out.getvalue().strip() else {}


@unittest.skipIf(canvas is None, "нужен reportlab")
class SplitPdfTest(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.pdf = self.tmp / "book.pdf"

    def test_outline_chapters_become_parts(self):
        make_pdf(self.pdf, 30, [("Intro", 1), ("Chapter One", 3), ("Chapter Two", 18)])
        code, report = run(self.pdf, "--max-pages", "20")
        self.assertEqual(code, 0)
        self.assertEqual(report["method"], "outline")
        pages = [p["pages"] for p in report["parts"]]
        self.assertEqual(pages, ["1-17", "18-30"])  # Intro и Chapter One объединены

    def test_long_chapter_is_split(self):
        make_pdf(self.pdf, 25, [("Only", 1)])
        code, report = run(self.pdf, "--max-pages", "10")
        self.assertEqual([p["pages"] for p in report["parts"]], ["1-10", "11-20", "21-25"])
        self.assertIn("(1 из 3)", report["parts"][0]["title"])

    def test_no_outline_falls_back_to_pages(self):
        make_pdf(self.pdf, 12)
        code, report = run(self.pdf, "--max-pages", "5")
        self.assertEqual(report["method"], "pages")
        self.assertEqual(len(report["parts"]), 3)

    def test_pages_before_first_chapter_kept(self):
        make_pdf(self.pdf, 10, [("Chapter", 4)])
        code, report = run(self.pdf, "--max-pages", "3")
        self.assertEqual(report["parts"][0]["pages"], "1-3")

    def test_writes_parts_with_page_markers_and_progress(self):
        make_pdf(self.pdf, 6, [("A", 1), ("B", 4)])
        out = self.tmp / "parts"
        code, report = run(self.pdf, "--out", out, "--max-pages", "3")
        self.assertEqual(code, 0)
        first = (out / report["files"][0]).read_text(encoding="utf-8")
        self.assertIn("pages: 1-3", first)
        self.assertIn("<!-- стр. 2 -->", first)
        progress = (out / split_pdf.PROGRESS_FILE).read_text(encoding="utf-8")
        self.assertEqual(progress.count("- [ ]"), 2)

    def test_dry_run_writes_nothing(self):
        make_pdf(self.pdf, 4)
        out = self.tmp / "parts"
        code, _ = run(self.pdf, "--out", out, "--dry-run")
        self.assertEqual(code, 0)
        self.assertFalse(out.exists())

    def test_existing_out_dir_is_not_overwritten(self):
        make_pdf(self.pdf, 4)
        out = self.tmp / "parts"
        out.mkdir()
        code, _ = run(self.pdf, "--out", out)
        self.assertEqual(code, 2)

    def test_scanned_pdf_detected(self):
        make_pdf(self.pdf, 3, text="")
        pdf = canvas.Canvas(str(self.pdf))  # страницы без текста
        for _ in range(3):
            pdf.showPage()
        pdf.save()
        code, report = run(self.pdf)
        self.assertEqual(code, 3)
        self.assertIn("error", report)

    def test_missing_file(self):
        with self.assertRaises(SystemExit) as ctx:
            split_pdf.main([str(self.tmp / "nope.pdf")])
        self.assertEqual(ctx.exception.code, 2)

    def test_safe_name_keeps_only_letters_digits_hyphens(self):
        self.assertEqual(split_pdf.safe_name('Глава 1: "Начало"?'), "глава-1-начало")
        self.assertEqual(split_pdf.safe_name("4. Голос — 9. Codex, CLI"), "4-голос-9-codex-cli")

    def test_safe_name_is_short_and_never_empty(self):
        self.assertLessEqual(len(split_pdf.safe_name("слово " * 30)), 40)
        self.assertEqual(split_pdf.safe_name("—?!"), "часть")


if __name__ == "__main__":
    unittest.main()
