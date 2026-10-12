from pathlib import Path
import xml.etree.ElementTree as ET
from zipfile import ZIP_DEFLATED, ZipFile

import pytest

from persona_atlas.corpus.conversion import CorpusConversionError, convert_source


@pytest.mark.parametrize("suffix", [".md", ".txt"])
def test_text_sources_keep_headings_paragraphs_and_notes(
    tmp_path: Path,
    suffix: str,
) -> None:
    source = tmp_path / f"source{suffix}"
    source.write_text(
        "# 第一章\n\n第一段。\n\n注释：这里保留一条注释。\n",
        encoding="utf-8",
    )

    converted = convert_source(source)

    assert converted == "# 第一章\n\n第一段。\n\n注释：这里保留一条注释。\n"


def test_html_source_keeps_readable_structure_and_removes_scripts(
    tmp_path: Path,
) -> None:
    source = tmp_path / "source.html"
    source.write_text(
        """
        <html><head><title>测试作品</title><script>do_not_keep()</script></head>
        <body><h1>第一章</h1><p>第一段。</p>
        <aside>注释：需要保留。</aside></body></html>
        """,
        encoding="utf-8",
    )

    converted = convert_source(source)

    assert converted == "# 第一章\n\n第一段。\n\n注释：需要保留。\n"
    assert "do_not_keep" not in converted


def test_html_source_uses_declared_legacy_chinese_encoding(tmp_path: Path) -> None:
    source = tmp_path / "legacy.html"
    source.write_bytes(
        (
            "<html><head><meta charset='gb2312'></head>"
            "<body><h1>政治经济学批判</h1><p>物质生活的生产方式。</p></body></html>"
        ).encode("gb2312")
    )

    converted = convert_source(source)

    assert converted == "# 政治经济学批判\n\n物质生活的生产方式。\n"


def test_html_source_keeps_common_body_containers_in_document_order(
    tmp_path: Path,
) -> None:
    source = tmp_path / "containers.html"
    source.write_text(
        """
        <body>
          <h1>第一章</h1>
          <div>第一段。</div>
          <div><p>第二段。</p></div>
          <aside><p>注释一。</p><p>注释二。</p></aside>
          <table><tr><td>甲</td><td>乙</td></tr></table>
          <span>末尾文字。</span>
        </body>
        """,
        encoding="utf-8",
    )

    converted = convert_source(source)

    assert converted == (
        "# 第一章\n\n第一段。\n\n第二段。\n\n"
        "注释一。\n\n注释二。\n\n甲 | 乙\n\n末尾文字。\n"
    )


def test_html_source_preserves_visible_inline_boundaries_and_ignores_comments(
    tmp_path: Path,
) -> None:
    source = tmp_path / "inline.html"
    source.write_text(
        """<body>
        <div><span>first</span> <span>second</span></div>
        <div>first<br>second</div>
        <div>Visible<!-- hidden comment -->Text</div>
        </body>""",
        encoding="utf-8",
    )

    converted = convert_source(source)

    assert converted == "first second\n\nfirst\nsecond\n\nVisibleText\n"


def test_fb2_source_keeps_section_titles_and_paragraphs(tmp_path: Path) -> None:
    source = tmp_path / "source.fb2"
    source.write_text(
        """<?xml version="1.0" encoding="utf-8"?>
        <FictionBook xmlns="http://www.gribuser.ru/xml/fictionbook/2.0">
          <body>
            <section>
              <title><p>第一章</p></title>
              <p>第一段。</p>
              <p>注释：需要保留。</p>
            </section>
          </body>
        </FictionBook>
        """,
        encoding="utf-8",
    )

    converted = convert_source(source)

    assert converted == "# 第一章\n\n第一段。\n\n注释：需要保留。\n"


def test_empty_source_is_rejected(tmp_path: Path) -> None:
    source = tmp_path / "empty.txt"
    source.write_text(" \n\n", encoding="utf-8")

    with pytest.raises(CorpusConversionError, match="empty"):
        convert_source(source)


def test_epub_source_follows_spine_order(tmp_path: Path) -> None:
    from ebooklib import epub

    source = tmp_path / "source.epub"
    book = epub.EpubBook()
    book.set_identifier("sample")
    book.set_title("测试作品")
    book.set_language("zh")
    first = epub.EpubHtml(title="第一章", file_name="first.xhtml", lang="zh")
    first.content = "<h1>第一章</h1><p>第一段。</p>"
    second = epub.EpubHtml(title="第二章", file_name="second.xhtml", lang="zh")
    second.content = "<h1>第二章</h1><p>第二段。</p>"
    book.add_item(first)
    book.add_item(second)
    book.add_item(epub.EpubNcx())
    book.add_item(epub.EpubNav())
    book.spine = ["nav", first, second]
    epub.write_epub(source, book)

    converted = convert_source(source)

    assert converted == (
        "# 第一章\n\n第一段。\n\n# 第二章\n\n第二段。\n"
    )


def test_docx_source_keeps_headings_and_paragraphs(tmp_path: Path) -> None:
    from docx import Document

    source = tmp_path / "source.docx"
    document = Document()
    document.add_heading("第一章", level=1)
    document.add_paragraph("第一段。")
    document.add_paragraph("注释：需要保留。")
    document.save(source)

    converted = convert_source(source)

    assert converted == "# 第一章\n\n第一段。\n\n注释：需要保留。\n"


def test_docx_source_keeps_tables_in_body_order(tmp_path: Path) -> None:
    from docx import Document

    source = tmp_path / "table.docx"
    document = Document()
    document.add_paragraph("表格之前。")
    table = document.add_table(rows=1, cols=2)
    table.cell(0, 0).text = "甲"
    table.cell(0, 1).text = "乙"
    document.add_paragraph("表格之后。")
    document.save(source)

    converted = convert_source(source)

    assert converted == "表格之前。\n\n甲 | 乙\n\n表格之后。\n"


def add_docx_note(source: Path, kind: str, note_text: str) -> None:
    word_namespace = "http://schemas.openxmlformats.org/wordprocessingml/2006/main"
    relationship_namespace = (
        "http://schemas.openxmlformats.org/package/2006/relationships"
    )
    content_type_namespace = (
        "http://schemas.openxmlformats.org/package/2006/content-types"
    )
    with ZipFile(source) as archive:
        entries = {name: archive.read(name) for name in archive.namelist()}

    document_root = ET.fromstring(entries["word/document.xml"])
    paragraph = document_root.find(f".//{{{word_namespace}}}p")
    reference_run = ET.SubElement(paragraph, f"{{{word_namespace}}}r")
    reference = ET.SubElement(
        reference_run,
        f"{{{word_namespace}}}{kind}Reference",
    )
    reference.set(f"{{{word_namespace}}}id", "1")
    entries["word/document.xml"] = ET.tostring(
        document_root,
        encoding="utf-8",
        xml_declaration=True,
    )

    entries[f"word/{kind}s.xml"] = f"""<?xml version="1.0" encoding="UTF-8"?>
    <w:{kind}s xmlns:w="{word_namespace}">
      <w:{kind} w:id="1"><w:p><w:r><w:t>{note_text}</w:t></w:r></w:p></w:{kind}>
    </w:{kind}s>
    """.encode()

    relationships = ET.fromstring(entries["word/_rels/document.xml.rels"])
    ET.SubElement(
        relationships,
        f"{{{relationship_namespace}}}Relationship",
        {
            "Id": f"rId{kind.title()}s",
            "Type": (
                "http://schemas.openxmlformats.org/officeDocument/2006/"
                f"relationships/{kind}s"
            ),
            "Target": f"{kind}s.xml",
        },
    )
    entries["word/_rels/document.xml.rels"] = ET.tostring(
        relationships,
        encoding="utf-8",
        xml_declaration=True,
    )

    content_types = ET.fromstring(entries["[Content_Types].xml"])
    ET.SubElement(
        content_types,
        f"{{{content_type_namespace}}}Override",
        {
            "PartName": f"/word/{kind}s.xml",
            "ContentType": (
                "application/vnd.openxmlformats-officedocument."
                f"wordprocessingml.{kind}s+xml"
            ),
        },
    )
    entries["[Content_Types].xml"] = ET.tostring(
        content_types,
        encoding="utf-8",
        xml_declaration=True,
    )

    rebuilt = source.with_suffix(".rebuilt.docx")
    with ZipFile(rebuilt, "w", ZIP_DEFLATED) as archive:
        for name, content in entries.items():
            archive.writestr(name, content)
    rebuilt.replace(source)


@pytest.mark.parametrize(
    ("kind", "label", "note_text"),
    [
        ("footnote", "脚注", "脚注内容。"),
        ("endnote", "尾注", "尾注内容。"),
    ],
)
def test_docx_source_keeps_note_reference_and_text(
    tmp_path: Path,
    kind: str,
    label: str,
    note_text: str,
) -> None:
    from docx import Document

    source = tmp_path / f"{kind}.docx"
    document = Document()
    document.add_paragraph("正文。")
    document.save(source)
    add_docx_note(source, kind, note_text)

    converted = convert_source(source)

    assert converted == f"正文。[{label} 1]\n\n[{label} 1] {note_text}\n"


def test_text_pdf_keeps_page_markers_and_page_order(tmp_path: Path) -> None:
    from reportlab.pdfgen import canvas

    source = tmp_path / "source.pdf"
    document = canvas.Canvas(str(source))
    document.drawString(72, 720, "First page.")
    document.showPage()
    document.drawString(72, 720, "Second page.")
    document.save()

    converted = convert_source(source)

    assert converted == (
        "<!-- page: 1 -->\n\nFirst page.\n\n"
        "<!-- page: 2 -->\n\nSecond page.\n"
    )


def test_unreadable_text_and_broken_epub_are_rejected(tmp_path: Path) -> None:
    unreadable_text = tmp_path / "unreadable.txt"
    unreadable_text.write_bytes(b"\xff\xfe\xfa")
    broken_epub = tmp_path / "broken.epub"
    broken_epub.write_bytes(b"PK\x03\x04truncated")

    with pytest.raises(CorpusConversionError, match="cannot read"):
        convert_source(unreadable_text)
    with pytest.raises(CorpusConversionError, match="could not be parsed"):
        convert_source(broken_epub)


def test_pdf_without_a_text_layer_is_rejected(tmp_path: Path) -> None:
    from reportlab.pdfgen import canvas

    source = tmp_path / "image-only.pdf"
    document = canvas.Canvas(str(source))
    document.showPage()
    document.save()

    with pytest.raises(CorpusConversionError, match="no extractable text"):
        convert_source(source)
