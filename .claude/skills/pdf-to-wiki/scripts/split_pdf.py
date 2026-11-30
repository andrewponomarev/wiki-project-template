#!/usr/bin/env python3
"""Разбить PDF на текстовые части для приёма в вики.

Части берутся из оглавления PDF (закладок верхнего уровня). Короткие соседние
разделы объединяются, длинные делятся, чтобы часть занимала не больше
--max-pages страниц. Если оглавления нет, PDF режется на куски по --max-pages.

Каждая часть сохраняется как Markdown с метками страниц, рядом пишется
_progress.md со списком частей для отметки о приёме.

Зависимость: pypdf (pip install pypdf).
Коды выхода: 0 — готово, 2 — ошибка аргументов или файла,
3 — в PDF почти нет текста (скан, нужно распознавание).
"""

from __future__ import annotations

import argparse
import json
import re
import sys
from dataclasses import dataclass
from pathlib import Path

DEFAULT_MAX_PAGES = 15
MIN_CHARS_PER_PAGE = 100
NON_WORD_CHARS = re.compile(r"[^\w]+")
PROGRESS_FILE = "_progress.md"


@dataclass(frozen=True)
class Part:
    title: str
    start: int  # номер первой страницы, с единицы
    end: int  # номер последней страницы включительно


def load_reader(pdf_path: Path):
    try:
        import pypdf
    except ImportError:
        sys.exit("Нужна библиотека pypdf: pip install pypdf")
    if not pdf_path.is_file():
        print(f"Файл не найден: {pdf_path}", file=sys.stderr)
        sys.exit(2)
    try:
        return pypdf.PdfReader(str(pdf_path))
    except Exception as exc:  # pypdf бросает разные типы ошибок
        print(f"Не удалось открыть PDF: {exc}", file=sys.stderr)
        sys.exit(2)


def outline_sections(reader) -> list[tuple[str, int]]:
    """Закладки верхнего уровня: (название, страница с нуля), по порядку."""
    sections = []
    for item in reader.outline or []:
        if isinstance(item, list):
            continue  # вложенные закладки — подразделы, их не берём
        try:
            page = reader.get_destination_page_number(item)
        except Exception:
            continue
        title = (getattr(item, "title", "") or "").strip()
        if title and page >= 0:
            sections.append((title, page))
    sections.sort(key=lambda s: s[1])
    deduped = []
    for title, page in sections:
        if deduped and deduped[-1][1] == page:
            continue  # несколько закладок на одной странице — берём первую
        deduped.append((title, page))
    return deduped


def sections_to_ranges(sections, page_count: int) -> list[Part]:
    """Превратить начала разделов в диапазоны страниц, включая вступление."""
    parts = []
    if not sections or sections[0][1] > 0:
        first = sections[0][1] if sections else page_count
        parts.append(Part("Начало", 1, first))
    for index, (title, start) in enumerate(sections):
        end = sections[index + 1][1] if index + 1 < len(sections) else page_count
        if end > start:
            parts.append(Part(title, start + 1, end))
    return [p for p in parts if p.end >= p.start]


def split_long(part: Part, max_pages: int) -> list[Part]:
    length = part.end - part.start + 1
    if length <= max_pages:
        return [part]
    chunks = []
    total = -(-length // max_pages)
    for number, start in enumerate(range(part.start, part.end + 1, max_pages), 1):
        end = min(start + max_pages - 1, part.end)
        chunks.append(Part(f"{part.title} ({number} из {total})", start, end))
    return chunks


def merge_short(parts: list[Part], max_pages: int) -> list[Part]:
    merged: list[Part] = []
    group: list[Part] = []
    for part in parts:
        size = part.end - part.start + 1
        group_size = sum(p.end - p.start + 1 for p in group)
        if group and group_size + size > max_pages:
            merged.append(_join(group))
            group = []
        group.append(part)
    if group:
        merged.append(_join(group))
    return merged


def _join(group: list[Part]) -> Part:
    if len(group) == 1:
        return group[0]
    title = f"{group[0].title} — {group[-1].title}"
    return Part(title, group[0].start, group[-1].end)


def plan_parts(reader, max_pages: int) -> tuple[list[Part], str]:
    page_count = len(reader.pages)
    sections = outline_sections(reader)
    if sections:
        ranges = sections_to_ranges(sections, page_count)
        method = "outline"
    else:
        ranges = [Part("Часть", 1, page_count)]
        method = "pages"
    split = [chunk for part in ranges for chunk in split_long(part, max_pages)]
    if method == "pages":
        return split, method
    return merge_short(split, max_pages), method


def page_texts(reader) -> list[str]:
    texts = []
    for page in reader.pages:
        try:
            texts.append((page.extract_text() or "").strip())
        except Exception:
            texts.append("")
    return texts


def safe_name(title: str, limit: int = 40) -> str:
    """Короткое имя файла: только буквы, цифры и дефисы."""
    name = NON_WORD_CHARS.sub("-", title.lower()).replace("_", "-").strip("-")
    name = re.sub(r"-{2,}", "-", name)
    return name[:limit].rstrip("-") or "часть"


def render_part(part: Part, number: int, total: int, pdf_name: str, texts) -> str:
    lines = [
        "---",
        f"source_pdf: {json.dumps(pdf_name, ensure_ascii=False)}",
        f"title: {json.dumps(part.title, ensure_ascii=False)}",
        f"pages: {part.start}-{part.end}",
        f"part: {number}/{total}",
        "---",
        "",
        f"# {part.title}",
        "",
    ]
    for page in range(part.start, part.end + 1):
        lines += [f"<!-- стр. {page} -->", "", texts[page - 1], ""]
    return "\n".join(lines).rstrip() + "\n"


def render_progress(pdf_name: str, rows) -> str:
    lines = [
        f"# Приём в вики: {pdf_name}",
        "",
        "Часть отмечается крестиком в квадратных скобках после приёма в вики.",
        "",
    ]
    for filename, part in rows:
        lines.append(f"- [ ] {filename} — {part.title} (стр. {part.start}–{part.end})")
    return "\n".join(lines) + "\n"


def write_parts(out_dir: Path, pdf_name: str, parts, texts) -> list[str]:
    out_dir.mkdir(parents=True, exist_ok=False)
    width = max(2, len(str(len(parts))))
    rows = []
    for number, part in enumerate(parts, 1):
        filename = f"{number:0{width}d}-{safe_name(part.title)}.md"
        body = render_part(part, number, len(parts), pdf_name, texts)
        (out_dir / filename).write_text(body, encoding="utf-8")
        rows.append((filename, part))
    (out_dir / PROGRESS_FILE).write_text(render_progress(pdf_name, rows), encoding="utf-8")
    return [name for name, _ in rows]


def parse_args(argv):
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("pdf", type=Path, help="путь к PDF")
    parser.add_argument("--out", type=Path, help="папка для частей; по умолчанию рядом с PDF, по имени файла")
    parser.add_argument("--max-pages", type=int, default=DEFAULT_MAX_PAGES, help="страниц в одной части, не больше")
    parser.add_argument("--dry-run", action="store_true", help="показать план, ничего не записывая")
    args = parser.parse_args(argv)
    if args.max_pages < 1:
        parser.error("--max-pages должен быть не меньше 1")
    return args


def main(argv=None) -> int:
    args = parse_args(argv)
    reader = load_reader(args.pdf)
    texts = page_texts(reader)
    page_count = len(texts)
    chars = sum(len(t) for t in texts)
    out_dir = args.out or args.pdf.with_suffix("")
    parts, method = plan_parts(reader, args.max_pages) if page_count else ([], "empty")
    report = {
        "pdf": str(args.pdf),
        "pages": page_count,
        "chars_per_page": chars // page_count if page_count else 0,
        "method": method,
        "out": str(out_dir),
        "parts": [{"title": p.title, "pages": f"{p.start}-{p.end}"} for p in parts],
    }
    if not page_count or chars / page_count < MIN_CHARS_PER_PAGE:
        report["error"] = "В PDF почти нет текста: похоже на скан. Нужно распознавание текста (OCR)."
        print(json.dumps(report, ensure_ascii=False, indent=2))
        return 3
    if not args.dry_run:
        if out_dir.exists():
            print(f"Папка уже существует, не перезаписываю: {out_dir}", file=sys.stderr)
            return 2
        report["files"] = write_parts(out_dir, args.pdf.name, parts, texts)
    print(json.dumps(report, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())
