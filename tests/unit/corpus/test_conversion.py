from pathlib import Path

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
