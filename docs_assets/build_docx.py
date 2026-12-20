# -*- coding: utf-8 -*-
"""Build TUTORIAL.docx (with embedded screenshots) from TUTORIAL.md."""
import re
from pathlib import Path

from docx import Document
from docx.shared import Pt, Inches, RGBColor
from docx.enum.text import WD_ALIGN_PARAGRAPH

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
MD = ROOT / "TUTORIAL.md"
DOCX = ROOT / "TUTORIAL.docx"


def add_md(paragraph, text: str) -> None:
    """Render inline markdown (**bold**, `code`, [link](target)) into a paragraph."""
    for part in re.split(r"(\*\*.+?\*\*|`[^`]+`|\[[^\]]+\]\([^)]+\))", text):
        if not part:
            continue
        if part.startswith("**") and part.endswith("**"):
            run = paragraph.add_run(part[2:-2])
            run.bold = True
        elif part.startswith("`") and part.endswith("`") and len(part) > 2:
            run = paragraph.add_run(part[1:-1])
            run.font.name = "Consolas"
            run.font.color.rgb = RGBColor(0xC0, 0x39, 0x2B)
        elif re.fullmatch(r"\[[^\]]+\]\([^)]+\)", part):
            label = re.match(r"\[([^\]]+)\]", part).group(1)
            paragraph.add_run(label)
        else:
            paragraph.add_run(part)


def main() -> None:
    doc = Document()
    style = doc.styles["Normal"]
    style.font.name = "Microsoft YaHei"
    style.font.size = Pt(10.5)

    lines = MD.read_text(encoding="utf-8").splitlines()
    i = 0
    in_table = False
    in_code = False
    code_buf: list[str] = []

    def flush_code() -> None:
        nonlocal code_buf, in_code
        if code_buf:
            p = doc.add_paragraph()
            run = p.add_run("\n".join(code_buf))
            run.font.name = "Consolas"
            run.font.size = Pt(9)
            run.font.color.rgb = RGBColor(0x1F, 0x4E, 0x79)
            code_buf = []
        in_code = False

    table_rows: list[list[str]] = []

    def flush_table() -> None:
        nonlocal table_rows, in_table
        if table_rows:
            rows = [r for r in table_rows if not re.fullmatch(r"\|[\s:|-]+\|", r)]
            if rows:
                cells = [[c.strip() for c in r.strip().strip("|").split("|")] for r in rows]
                width = max(len(c) for c in cells)
                table = doc.add_table(rows=len(cells), cols=width)
                table.style = "Table Grid"
                for ri, row in enumerate(cells):
                    for ci, cell in enumerate(row):
                        table.rows[ri].cells[ci].text = ""
                        add_md(table.rows[ri].cells[ci].paragraphs[0], cell)
                        if ri == 0:
                            for r in table.rows[ri].cells[ci].paragraphs[0].runs:
                                r.bold = True
                doc.add_paragraph()
        table_rows = []
        in_table = False

    while i < len(lines):
        line = lines[i]

        if in_code:
            if line.startswith("```"):
                flush_code()
            else:
                code_buf.append(line)
            i += 1
            continue
        if line.startswith("```"):
            flush_table()
            in_code = True
            i += 1
            continue
        if line.startswith("|"):
            if not in_table:
                in_table = True
            table_rows.append(line)
            i += 1
            continue
        if in_table:
            flush_table()

        img = re.fullmatch(r"!\[([^\]]*)\]\(([^)]+)\)", line.strip())
        if img:
            path = (ROOT / img.group(2)).resolve()
            if path.exists():
                doc.add_picture(str(path), width=Inches(5.6))
                doc.paragraphs[-1].alignment = WD_ALIGN_PARAGRAPH.CENTER
                cap = doc.add_paragraph(img.group(1))
                cap.alignment = WD_ALIGN_PARAGRAPH.CENTER
                for r in cap.runs:
                    r.italic = True
                    r.font.size = Pt(9)
                    r.font.color.rgb = RGBColor(0x70, 0x70, 0x70)
            i += 1
            continue

        heading = re.match(r"^(#{1,6}) (.*)$", line)
        if heading:
            level = min(len(heading.group(1)), 4)
            h = doc.add_heading(level=level)
            add_md(h, heading.group(2))
            i += 1
            continue
        if line.strip() in ("---", "***", "“", "--- "):
            i += 1
            continue
        if re.fullmatch(r"[-*] .+", line):
            p = doc.add_paragraph(style="List Bullet")
            add_md(p, line[2:])
            i += 1
            continue
        if re.match(r"^\d+\. ", line):
            p = doc.add_paragraph(style="List Number")
            add_md(p, re.sub(r"^\d+\. ", "", line))
            i += 1
            continue
        if line.strip().startswith(">"):
            p = doc.add_paragraph()
            add_md(p, line.strip().lstrip(">").strip())
            for r in p.runs:
                r.italic = True
            i += 1
            continue
        if line.strip():
            p = doc.add_paragraph()
            add_md(p, line.strip())
        i += 1

    flush_code()
    flush_table()
    doc.save(str(DOCX))
    print(f"[ok] {DOCX}  ({DOCX.stat().st_size} bytes)")


if __name__ == "__main__":
    main()
