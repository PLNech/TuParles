"""MarkdownHighlighter: inline live styling for Le Carnet's Écrire surface."""

import itertools

import pytest

pytest.importorskip("PySide6")

_BASE_PT = 12.0


@pytest.fixture(scope="module")
def app():
    import os

    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    from PySide6.QtWidgets import QApplication

    return QApplication.instance() or QApplication([])


def _highlight(app, text, base_pt=_BASE_PT):
    from PySide6.QtGui import QTextDocument
    from PySide6.QtWidgets import QPlainTextDocumentLayout

    from tuparles.carnet import MarkdownHighlighter

    doc = QTextDocument()
    doc.setDocumentLayout(QPlainTextDocumentLayout(doc))
    highlighter = MarkdownHighlighter(doc, base_pt)
    doc.setPlainText(text)
    highlighter.rehighlight()
    app.processEvents()
    return doc, highlighter


def _ranges(doc, line=0):
    from PySide6.QtGui import QTextCharFormat

    block = doc.findBlockByNumber(line)
    # Copy each format: FormatRange.format is a borrowed view into Qt's list.
    return [
        (r.start, r.length, QTextCharFormat(r.format)) for r in block.layout().formats()
    ]


def _at(ranges, pos):
    for start, length, fmt in ranges:
        if start <= pos < start + length:
            return fmt
    return None


def _rgb(color):
    return (color.red(), color.green(), color.blue())


def test_bold_content_bold_markers_dim(app):
    from PySide6.QtGui import QFont

    from tuparles.carnet import _TEXT_DIM, _TEXT_LIVE

    doc, _ = _highlight(app, "a **gras** b")
    ranges = _ranges(doc)
    body = _at(ranges, 4)  # 'g' in gras
    assert body is not None and body.fontWeight() == QFont.Bold
    assert _rgb(body.foreground().color()) == _rgb(_TEXT_LIVE)
    for marker_pos in (2, 3, 8, 9):
        marker = _at(ranges, marker_pos)
        assert marker is not None
        assert marker.fontWeight() != QFont.Bold
        assert _rgb(marker.foreground().color()) == _rgb(_TEXT_DIM)
    # Text outside the pair is untouched.
    assert _at(ranges, 0) is None
    assert _at(ranges, 10) is None


def test_italic_bold_italic_strike_and_underscores(app):
    from PySide6.QtGui import QFont

    from tuparles.carnet import _TEXT_DIM

    doc, _ = _highlight(
        app, "*penché* et ***fort*** et ~~loin~~ et _souligné_ et client_id_name"
    )
    ranges = _ranges(doc)
    italic = _at(ranges, 1)
    assert italic is not None and italic.fontItalic()
    assert _at(ranges, 0).fontItalic() is False
    assert _rgb(_at(ranges, 0).foreground().color()) == _rgb(_TEXT_DIM)

    both = "*penché* et ***fort*** et ~~loin~~ et _souligné_ et client_id_name"
    start = both.index("***fort***")
    body = _at(ranges, start + 3)
    assert body.fontItalic() and body.fontWeight() == QFont.Bold
    for marker_pos in (start, start + 1, start + 2, start + 7, start + 8, start + 9):
        assert _at(ranges, marker_pos).fontWeight() != QFont.Bold
        assert _rgb(_at(ranges, marker_pos).foreground().color()) == _rgb(_TEXT_DIM)

    strike_start = both.index("~~loin~~")
    strike = _at(ranges, strike_start + 2)
    assert strike.fontStrikeOut()
    assert _rgb(_at(ranges, strike_start).foreground().color()) == _rgb(_TEXT_DIM)

    # Underscore emphasis is deliberately NOT styled: snake_case is dictation.
    for token in ("_souligné_", "client_id_name"):
        pos = both.index(token)
        for i in range(len(token)):
            assert _at(ranges, pos + i) is None, (token, i)


def test_inline_code_is_mono_with_background_and_dim_markers(app):
    from tuparles.carnet import _TEXT_DIM

    doc, highlighter = _highlight(app, "`client_id` reste")
    ranges = _ranges(doc)
    code = _at(ranges, 2)
    assert code is not None
    assert highlighter._mono_family in code.fontFamilies()
    assert code.background().color().alpha() == 14
    for marker_pos in (0, 10):
        marker = _at(ranges, marker_pos)
        assert _rgb(marker.foreground().color()) == _rgb(_TEXT_DIM)
    assert _at(ranges, 12) is None  # 'r' of reste


def test_headings_scale_and_weight(app):
    from PySide6.QtGui import QFont

    from tuparles.carnet import _TEXT_DIM

    doc, _ = _highlight(app, "# H1\n## H2\n### H3\n#### H4\n##### H5")
    for line, (level, scale) in enumerate(
        [(1, 1.6), (2, 1.35), (3, 1.2), (4, 1.08), (5, 1.08)]
    ):
        ranges = _ranges(doc, line)
        marker = _at(ranges, 0)
        assert _rgb(marker.foreground().color()) == _rgb(_TEXT_DIM)
        assert marker.fontWeight() != QFont.Bold
        heading = _at(ranges, level + 1)
        assert heading is not None, f"line {line}"
        assert heading.fontWeight() == QFont.Bold
        assert heading.fontPointSize() == pytest.approx(_BASE_PT * scale)


def test_fenced_code_block_multi_line_and_info_string(app):
    from tuparles.carnet import _FENCE_TEXT, _TEXT_DIM

    text = "```python\nx = **1**\n```\n**après**"
    doc, highlighter = _highlight(app, text)
    fence = _ranges(doc, 0)
    assert _rgb(_at(fence, 0).foreground().color()) == _rgb(_TEXT_DIM)
    assert highlighter._mono_family in _at(fence, 6).fontFamilies()  # info string
    assert (
        _at(fence, 3).fontFamilies() == [highlighter._mono_family]
        or highlighter._mono_family in _at(fence, 3).fontFamilies()
    )

    inside = _ranges(doc, 1)
    assert highlighter._mono_family in _at(inside, 0).fontFamilies()
    assert _at(inside, 0).fontWeight() != 700  # ** inside a fence is plain text
    assert _rgb(_at(inside, 0).foreground().color()) == _rgb(_FENCE_TEXT)

    closing = _ranges(doc, 2)
    assert _rgb(_at(closing, 0).foreground().color()) == _rgb(_TEXT_DIM)
    assert highlighter._mono_family in _at(closing, 0).fontFamilies()

    after = _ranges(doc, 3)
    assert _at(after, 2).fontWeight() == 700  # normal markdown resumes


def test_blank_line_inside_fence_keeps_it_open(app):
    doc, highlighter = _highlight(app, "```\nline1\n\nline2\n```\n**après**")
    for line in (1, 3):
        fmt = _at(_ranges(doc, line), 0)
        assert fmt is not None and highlighter._mono_family in fmt.fontFamilies()
    closing = _at(_ranges(doc, 4), 0)
    assert closing is not None and highlighter._mono_family in closing.fontFamilies()
    after = _at(_ranges(doc, 5), 2)
    assert after is not None and after.fontWeight() == 700


def test_unclosed_fence_styles_until_eof(app):
    doc, highlighter = _highlight(app, "```\nline1\nline2")
    for line in (1, 2):
        ranges = _ranges(doc, line)
        fmt = _at(ranges, 0)
        assert fmt is not None
        assert highlighter._mono_family in fmt.fontFamilies()
        assert fmt.fontWeight() != 700


def test_link_styles_text_accent_and_markers_dim(app):
    from tuparles.carnet import _CPU, _TEXT_DIM

    doc, _ = _highlight(app, "[site](https://x.fr)")
    ranges = _ranges(doc)
    bracket = _at(ranges, 0)
    assert _rgb(bracket.foreground().color()) == _rgb(_TEXT_DIM)
    text = _at(ranges, 1)
    assert _rgb(text.foreground().color()) == _rgb(_CPU)
    assert text.fontUnderline()
    for pos in (5, 6, 7, 18, 19):
        marker = _at(ranges, pos)
        assert marker is not None
        assert _rgb(marker.foreground().color()) == _rgb(_TEXT_DIM)
        assert not marker.fontUnderline()


def test_list_markers_are_accent_and_item_text_normal(app):
    from tuparles.carnet import _CPU

    doc, _ = _highlight(app, "- item\n12. item\n  * **gras**")
    first = _ranges(doc, 0)
    assert _rgb(_at(first, 0).foreground().color()) == _rgb(_CPU)
    assert _at(first, 2) is None
    second = _ranges(doc, 1)
    assert _rgb(_at(second, 0).foreground().color()) == _rgb(_CPU)
    assert _rgb(_at(second, 2).foreground().color()) == _rgb(_CPU)
    assert _at(second, 4) is None
    third = _ranges(doc, 2)
    assert _rgb(_at(third, 2).foreground().color()) == _rgb(_CPU)
    assert _at(third, 3) is None
    assert _at(third, 6).fontWeight() == 700


def test_blockquote_and_horizontal_rule(app):
    from tuparles.carnet import _TEXT_DIM

    doc, _ = _highlight(app, "> citation\n---\n***\n- - -")
    quote = _ranges(doc, 0)
    assert _rgb(_at(quote, 0).foreground().color()) == _rgb(_TEXT_DIM)
    content = _at(quote, 2)
    assert content.fontItalic()
    assert _rgb(content.foreground().color()) == _rgb(_TEXT_DIM)
    for line in (1, 2, 3):
        rule = _ranges(doc, line)
        assert rule
        assert all(
            _rgb(fmt.foreground().color()) == _rgb(_TEXT_DIM) for _, _, fmt in rule
        )


def test_ranges_are_disjoint_per_line(app):
    doc, _ = _highlight(app, "**a** *b* `c` ~~d~~ [e](f) et client_id")
    ranges = sorted(_ranges(doc), key=lambda item: item[0])
    for (start_a, len_a, _), (start_b, _, _) in itertools.pairwise(ranges):
        assert start_b >= start_a + len_a, ranges


@pytest.mark.parametrize(
    "text",
    [
        "",
        "**",
        "*",
        "***",
        "`",
        "```",
        "~~",
        "[",
        "[x](",
        "[x](y",
        "#",
        "# ",
        "-",
        "- ",
        ">",
        "> ",
        "> > ",
        "___",
        "**a** and *",
        "``",
        "```\n",
        "```\nunclosed",
    ],
)
def test_empty_and_partial_markdown_never_crashes(app, text):
    doc, highlighter = _highlight(app, text)
    assert doc.blockCount() >= 1
    highlighter.rehighlight()


def _u16(text: str) -> int:
    return len(text.encode("utf-16-le")) // 2


def test_non_bmp_emoji_offsets_are_utf16(app):
    from PySide6.QtGui import QFont

    text = "😀 **gras** et *penché* et `code` fin"
    doc, highlighter = _highlight(app, text)
    ranges = _ranges(doc)
    shapes = {(start, length) for start, length, _ in ranges}
    # Emoji occupies two UTF-16 code units: the markers and content sit after it.
    assert (_u16("😀 "), 2) in shapes  # opening **
    assert (_u16("😀 **"), 4) in shapes  # gras
    assert (_u16("😀 **gras"), 2) in shapes  # closing **
    body = _at(ranges, _u16("😀 **"))
    assert body.fontWeight() == QFont.Bold
    italic_start = _u16(text[: text.index("*penché*") + 1])
    italic = _at(ranges, italic_start)
    assert italic is not None and italic.fontItalic()
    code_start = _u16(text[: text.index("`code`") + 1])
    code = _at(ranges, code_start)
    assert code is not None and highlighter._mono_family in code.fontFamilies()
    assert code.background().color().alpha() == 14

    heading_doc, _ = _highlight(app, "# 😀 titre")
    heading_ranges = _ranges(heading_doc)
    assert [(s, n) for s, n, _ in heading_ranges] == [(0, 2), (2, 8)]
    heading_text = _at(heading_ranges, 2)
    assert heading_text.fontWeight() == QFont.Bold
    assert heading_text.fontPointSize() == pytest.approx(_BASE_PT * 1.6)

    fence_doc, fence_highlighter = _highlight(app, "```😀\n😀 x\n```")
    assert [(s, n) for s, n, _ in _ranges(fence_doc, 0)] == [(0, 5)]
    assert [(s, n) for s, n, _ in _ranges(fence_doc, 1)] == [(0, 4)]
    inside = _at(_ranges(fence_doc, 1), 0)
    assert fence_highlighter._mono_family in inside.fontFamilies()


def test_inline_markup_inside_headings_and_quotes(app):
    from PySide6.QtGui import QFont

    from tuparles.carnet import _TEXT_DIM

    heading_doc, _ = _highlight(app, "# **gras** et *penché*")
    heading = _ranges(heading_doc, 0)
    assert _rgb(_at(heading, 0).foreground().color()) == _rgb(_TEXT_DIM)  # '# '
    heading_size = _BASE_PT * 1.6
    bold_content = _at(heading, _u16("# **"))
    assert bold_content.fontWeight() == QFont.Bold
    assert bold_content.fontPointSize() == pytest.approx(heading_size)
    markers = _at(heading, 2)
    assert _rgb(markers.foreground().color()) == _rgb(_TEXT_DIM)
    assert markers.fontPointSize() == pytest.approx(heading_size)
    italic_content = _at(heading, _u16("# **gras** et *"))
    assert italic_content.fontItalic() and italic_content.fontWeight() == QFont.Bold
    assert italic_content.fontPointSize() == pytest.approx(heading_size)
    starts = sorted((s, n) for s, n, _ in heading)
    for (sa, la), (sb, _) in itertools.pairwise(starts):
        assert sb >= sa + la

    quote_doc, quote_highlighter = _highlight(app, "> `code` fin\n> **gras**")
    quote_code = _ranges(quote_doc, 0)
    code = _at(quote_code, _u16("> `"))
    assert quote_highlighter._mono_family in code.fontFamilies()
    assert code.background().color().alpha() == 14
    assert code.fontItalic()  # quote base survives
    assert _rgb(_at(quote_code, _u16("> ")).foreground().color()) == _rgb(_TEXT_DIM)
    assert _rgb(_at(quote_code, _u16("> `code`")).foreground().color()) == _rgb(
        _TEXT_DIM
    )
    quote_bold = _ranges(quote_doc, 1)
    bold = _at(quote_bold, _u16("> **"))
    assert bold.fontWeight() == QFont.Bold and bold.fontItalic()


def test_fence_only_closes_on_matching_or_longer_bare_backticks(app):
    from tuparles.carnet import _FENCE_TEXT, _TEXT_DIM

    text = "````\n```python\n```\n````\n**après**"
    doc, highlighter = _highlight(app, text)
    for line in (1, 2):
        fmt = _at(_ranges(doc, line), 0)
        assert fmt is not None and highlighter._mono_family in fmt.fontFamilies()
        assert _rgb(fmt.foreground().color()) == _rgb(_FENCE_TEXT)
    closing = _at(_ranges(doc, 3), 0)
    assert _rgb(closing.foreground().color()) == _rgb(_TEXT_DIM)
    assert highlighter._mono_family in closing.fontFamilies()
    after = _at(_ranges(doc, 4), 2)
    assert after is not None and after.fontWeight() == 700

    text2 = "```python\n```python\nx = 1\n```\nafter"
    doc2, highlighter2 = _highlight(app, text2)
    inside = _at(_ranges(doc2, 1), 0)
    assert _rgb(inside.foreground().color()) == _rgb(_FENCE_TEXT)
    assert highlighter2._mono_family in inside.fontFamilies()
    assert _rgb(_at(_ranges(doc2, 3), 0).foreground().color()) == _rgb(_TEXT_DIM)
    assert _ranges(doc2, 4) == []
