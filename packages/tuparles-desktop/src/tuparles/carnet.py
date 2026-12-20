"""Le Carnet: TuParles' durable notepad — the bubble's permanent sibling.

Three layers, kept apart on purpose:

- `NotebookStore`: pure filesystem, no Qt. One plain `<stem>.md` per carnet in
  a notebook folder (`notebook_dir` setting, else XDG data home), with a
  default « Bloc » that always exists.
- `MarkdownHighlighter`: inline live styling over the plain-text editor. The
  source markers stay visible but dimmed; the text they wrap is already
  styled. Underscore emphasis is deliberately NOT styled — technical
  dictation is full of `snake_case` identifiers.
- `Carnet`: the frameless glass window itself, plus the dictation sink API
  (`is_active_target`, `begin_take`, `commit_from_worker`, `insert_take`). A
  take started while the Carnet is focused inserts directly into the editor
  buffer at the live `QTextCursor` anchor captured at take-start, in one undo
  step — never through the OS clipboard or a paste keystroke.

Everything public assumes the GUI thread except `commit_from_worker`, which
is safe from the decode worker: it only emits `take_ready`, and the queued
connection lands on `insert_take` in the GUI thread.
"""

from __future__ import annotations

import math
import os
import re
import tempfile
from pathlib import Path

from PySide6.QtCore import (
    QEvent,
    QPoint,
    QRectF,
    Qt,
    QTimer,
    Signal,
)
from PySide6.QtGui import (
    QColor,
    QFont,
    QFontDatabase,
    QMouseEvent,
    QPainter,
    QPen,
    QSyntaxHighlighter,
    QTextCharFormat,
    QTextCursor,
    QTextDocument,
    QTextOption,
)
from PySide6.QtWidgets import (
    QApplication,
    QFrame,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QPlainTextDocumentLayout,
    QPlainTextEdit,
    QPushButton,
    QScrollArea,
    QSizeGrip,
    QStackedWidget,
    QTextBrowser,
    QVBoxLayout,
    QWidget,
)

from tuparles import settings
from tuparles.config import IS_MACOS

# ── notebook store ──────────────────────────────────────────────────────────

DEFAULT_DOC = "bloc"
_DEFAULT_LABEL = "Bloc"
_FALLBACK_TITLE = "sans-titre"
_MAX_TITLE_LEN = 80

# Characters illegal in filenames on at least one OS this runs on. Path
# separators are in the set too, so a title can never escape the notebook dir.
_ILLEGAL_CHARS = re.compile(r'[/\\:*?"<>|]')
_CONTROL_CHARS = re.compile(r"[\x00-\x1f\x7f]")


def default_notebook_dir() -> Path:
    """The shipped notebook folder: `$XDG_DATA_HOME/tuparles/carnet`, else
    `~/.local/share/tuparles/carnet`."""
    base = os.environ.get("XDG_DATA_HOME")
    root = Path(base) if base else Path.home() / ".local" / "share"
    return root / "tuparles" / "carnet"


def notebook_dir() -> Path:
    """The active notebook folder: the `notebook_dir` setting when non-empty,
    else `default_notebook_dir()`. A leading `~` is expanded; the folder itself
    is created on demand by the store."""
    raw = settings.get("notebook_dir")
    if isinstance(raw, str) and raw.strip():
        return Path(raw.strip()).expanduser()
    return default_notebook_dir()


def sanitize_title(name: str) -> str:
    """Turn a human title into a safe file stem.

    Keeps accents, spaces and French punctuation (filenames are UTF-8); strips
    control chars, replaces path separators and filename-illegal characters
    with `-`, trims leading/trailing dots and spaces, caps the length, and
    falls back to `sans-titre` when nothing usable is left."""
    text = _CONTROL_CHARS.sub("", name or "")
    text = _ILLEGAL_CHARS.sub("-", text)
    text = text.strip(" .")
    if len(text) > _MAX_TITLE_LEN:
        text = text[:_MAX_TITLE_LEN].rstrip(" .")
    if not text.strip(" .-"):
        return _FALLBACK_TITLE
    return text


def display_name(stem: str) -> str:
    """What the UI shows for a document stem: « Bloc » for the default, the
    stem itself for every named carnet."""
    return _DEFAULT_LABEL if stem == DEFAULT_DOC else stem


class NotebookStore:
    """One folder of `<stem>.md` files. Pure filesystem, no Qt."""

    def __init__(self, directory: str | os.PathLike[str] | None = None) -> None:
        self.directory = Path(directory) if directory is not None else notebook_dir()

    def ensure_dir(self) -> None:
        self.directory.mkdir(parents=True, exist_ok=True)

    def ensure_default(self) -> None:
        """Create an empty `bloc.md` when the default document is missing."""
        self.ensure_dir()
        path = self.directory / f"{DEFAULT_DOC}.md"
        if not path.exists():
            try:
                with open(path, "x", encoding="utf-8"):
                    pass
            except FileExistsError:
                pass

    def list_docs(self) -> list[str]:
        """Document stems present in the folder: `bloc` first, then the rest
        alphabetically (case-insensitive). `ensure_default()` materialises the
        default document; until then a fresh folder lists nothing."""
        stems: set[str] = set()
        try:
            for entry in self.directory.iterdir():
                if entry.is_file() and entry.suffix == ".md":
                    stems.add(entry.stem)
        except OSError:
            pass
        if DEFAULT_DOC in stems:
            stems.remove(DEFAULT_DOC)
            ordered = sorted(stems, key=lambda s: (s.casefold(), s))
            return [DEFAULT_DOC, *ordered]
        return sorted(stems, key=lambda s: (s.casefold(), s))

    def load(self, stem: str) -> str:
        """Read a document; missing/unreadable reads as empty."""
        try:
            return (self.directory / f"{stem}.md").read_text(
                encoding="utf-8", errors="replace"
            )
        except OSError:
            return ""

    def save(self, stem: str, text: str) -> None:
        """Atomic write: temp file in the same folder, then `os.replace`."""
        self.ensure_dir()
        target = self.directory / f"{stem}.md"
        fd, tmp_name = tempfile.mkstemp(
            prefix=f".{stem}.", suffix=".tmp", dir=self.directory
        )
        try:
            with os.fdopen(fd, "w", encoding="utf-8", newline="") as handle:
                handle.write(text)
                handle.flush()
                os.fsync(handle.fileno())
            os.replace(tmp_name, target)
        except BaseException:
            try:
                os.unlink(tmp_name)
            except OSError:
                pass
            raise

    def _unique(self, base: str, *, exclude: str | None = None) -> str:
        taken = {stem.casefold() for stem in self.list_docs()}
        if exclude is not None:
            taken.discard(exclude.casefold())
        candidate = base
        n = 1
        while candidate.casefold() in taken:
            n += 1
            suffix = f"-{n}"
            candidate = base[: _MAX_TITLE_LEN - len(suffix)].rstrip(" .") + suffix
        return candidate

    def create(self, name: str | None = None) -> str:
        """Create a new empty document; returns its unique stem. Dedupes on
        collision with `-2`, `-3`, … (`sans-titre` when no name is given)."""
        base = sanitize_title(name) if name is not None else _FALLBACK_TITLE
        stem = self._unique(base)
        self.save(stem, "")
        return stem

    def rename(self, old: str, new: str) -> str:
        """Rename a document, sanitizing `new` and deduping on collision.
        Renaming onto itself is a no-op; the default « Bloc » stays `bloc`."""
        if old == DEFAULT_DOC:
            return DEFAULT_DOC
        wanted = sanitize_title(new)
        if wanted == old:
            return old
        stem = self._unique(wanted, exclude=old)
        src = self.directory / f"{old}.md"
        dst = self.directory / f"{stem}.md"
        os.rename(src, dst)
        return stem


# ── palette (the bubble's own, ui.py) ───────────────────────────────────────

_BG = QColor(17, 19, 27)  # #11131B, opaque base; paintEvent applies opacity
_TEXT_LIVE = QColor(205, 214, 244)  # #CDD6F4
_TEXT_DIM = QColor(127, 132, 156)  # #7F849C
_CPU = QColor(122, 162, 247)  # #7AA2F7 — accent (CPU/qwen blue)
_GPU = QColor(122, 199, 130)  # #7AC782 — engine green
_ACCENT = _CPU
_CODE_BG = QColor(255, 255, 255, 14)
_FENCE_TEXT = QColor(190, 202, 232)

_HEADING_SCALE = {1: 1.6, 2: 1.35, 3: 1.2, 4: 1.08, 5: 1.08, 6: 1.08}

# Inline rules, scanned left-to-right. Code comes first so its content is
# never parsed for emphasis; bold+italic before bold before italic. There is
# deliberately no `_underscore_` rule (snake_case is dictation currency).
_INLINE_RE = re.compile(
    r"(?P<code>`[^`\n]+`)"
    r"|(?P<link>\[(?P<link_text>[^\]\n]*)\]\((?P<link_url>[^)\n]*)\))"
    r"|(?P<bi>\*\*\*(?P<bi_body>.+?)\*\*\*)"
    r"|(?P<b>\*\*(?P<b_body>.+?)\*\*)"
    r"|(?P<i>\*(?P<i_body>[^*\n]+)\*)"
    r"|(?P<s>~~(?P<s_body>.+?)~~)"
)


class MarkdownHighlighter(QSyntaxHighlighter):
    """Inline live styling for the Écrire surface: markers stay visible but
    dim, the text they wrap is styled in place."""

    _HEADING_RE = re.compile(r"^(#{1,6})(\s+)(.*)$")
    _QUOTE_RE = re.compile(r"^(\s*(?:>\s?)+)(.*)$")
    _RULE_RE = re.compile(r"^\s{0,3}([-*_])(?:\s*\1){2,}\s*$")
    _LIST_RE = re.compile(r"^(\s*)([-*+]|\d+\.)(\s+)(.*)$")
    _FENCE_OPEN_RE = re.compile(r"^\s*(`{3,})")
    _FENCE_CLOSE_RE = re.compile(r"^\s*(`{3,})\s*$")

    def __init__(self, document: QTextDocument, base_point_size: float = 11.5):
        super().__init__(document)
        # Lifetime belongs to the caller: the editor swaps documents per
        # carnet, and a document-parented highlighter would die with the first.
        self.setParent(None)
        self._base_pt = float(base_point_size)
        self._utf16_prefix: list[int] | None = None
        fixed = QFontDatabase.systemFont(QFontDatabase.FixedFont)
        self._mono_family = fixed.family() or "monospace"
        self._dim_fmt = self._fmt(_TEXT_DIM)
        self._accent_fmt = self._fmt(_ACCENT)
        self._bold_fmt = self._fmt(_TEXT_LIVE, bold=True)
        self._italic_fmt = self._fmt(_TEXT_LIVE, italic=True)
        self._bi_fmt = self._fmt(_TEXT_LIVE, bold=True, italic=True)
        self._strike_fmt = self._fmt(_TEXT_LIVE, strike=True)
        self._link_fmt = self._fmt(_ACCENT, underline=True)
        self._quote_fmt = self._fmt(_TEXT_DIM, italic=True)
        self._code_fmt = self._fmt(_TEXT_LIVE, mono=True, background=_CODE_BG)
        self._code_line_fmt = self._fmt(_FENCE_TEXT, mono=True)
        self._fence_fmt = self._fmt(_TEXT_DIM, mono=True)
        self._heading_fmts = {
            level: self._fmt(_TEXT_LIVE, bold=True, size=self._base_pt * scale)
            for level, scale in _HEADING_SCALE.items()
        }
        self._inline_fmts = {
            "marker": self._dim_fmt,
            "bold": self._bold_fmt,
            "italic": self._italic_fmt,
            "bi": self._bi_fmt,
            "strike": self._strike_fmt,
            "code": self._code_fmt,
            "link": self._link_fmt,
            "url": self._dim_fmt,
        }

    def _fmt(
        self,
        color: QColor,
        *,
        bold: bool = False,
        italic: bool = False,
        underline: bool = False,
        strike: bool = False,
        mono: bool = False,
        size: float | None = None,
        background: QColor | None = None,
    ) -> QTextCharFormat:
        fmt = QTextCharFormat()
        fmt.setForeground(color)
        if bold:
            fmt.setFontWeight(QFont.Bold)
        if italic:
            fmt.setFontItalic(True)
        if underline:
            fmt.setFontUnderline(True)
        if strike:
            fmt.setFontStrikeOut(True)
        if mono:
            fmt.setFontFamilies([self._mono_family])
        if size is not None:
            fmt.setFontPointSize(size)
        if background is not None:
            fmt.setBackground(background)
        return fmt

    def _merge_fmt(
        self,
        base: QTextCharFormat,
        *,
        color: QColor | None = None,
        bold: bool = False,
        italic: bool = False,
        underline: bool = False,
        strike: bool = False,
        mono: bool = False,
        background: QColor | None = None,
    ) -> QTextCharFormat:
        """Copy `base` (heading size/weight, quote italic…) and layer one
        inline emphasis on top, instead of overwriting the base format."""
        fmt = QTextCharFormat(base)
        if color is not None:
            fmt.setForeground(color)
        if bold:
            fmt.setFontWeight(QFont.Bold)
        if italic:
            fmt.setFontItalic(True)
        if underline:
            fmt.setFontUnderline(True)
        if strike:
            fmt.setFontStrikeOut(True)
        if mono:
            fmt.setFontFamilies([self._mono_family])
        if background is not None:
            fmt.setBackground(background)
        return fmt

    def _make_inline_fmts(self, base: QTextCharFormat) -> dict[str, QTextCharFormat]:
        return {
            "marker": self._merge_fmt(base, color=_TEXT_DIM),
            "bold": self._merge_fmt(base, bold=True),
            "italic": self._merge_fmt(base, italic=True),
            "bi": self._merge_fmt(base, bold=True, italic=True),
            "strike": self._merge_fmt(base, strike=True),
            "code": self._merge_fmt(base, mono=True, background=_CODE_BG),
            "link": self._merge_fmt(base, color=_ACCENT, underline=True),
            "url": self._merge_fmt(base, color=_TEXT_DIM),
        }

    def _apply(self, start: int, length: int, fmt: QTextCharFormat) -> None:
        if length <= 0:
            return
        prefix = self._utf16_prefix
        if prefix is None:
            self.setFormat(start, length, fmt)
            return
        end = start + length
        if start < 0 or end > len(prefix) - 1:
            return
        # setFormat works in UTF-16 code units (QChar offsets), while Python
        # regex indices count code points: translate so non-BMP chars (emoji)
        # before inline markup never shift the ranges.
        self.setFormat(prefix[start], prefix[end] - prefix[start], fmt)

    def highlightBlock(self, text: str) -> None:
        self._utf16_prefix = None
        if len(text.encode("utf-16-le")) != 2 * len(text):
            prefix = [0] * (len(text) + 1)
            units = 0
            for index, char in enumerate(text):
                prefix[index] = units
                units += 2 if ord(char) > 0xFFFF else 1
            prefix[len(text)] = units
            self._utf16_prefix = prefix
        previous = self.previousBlockState()
        if previous > 0:
            # The block state carries the opener fence length: only a fence of
            # at least that many backticks, with no info string, closes it.
            closing = self._FENCE_CLOSE_RE.match(text)
            if closing is not None and len(closing.group(1)) >= previous:
                self._apply(0, len(text), self._fence_fmt)
                self.setCurrentBlockState(0)
            else:
                # Blank lines inside a fence keep the fence open.
                self._apply(0, len(text), self._code_line_fmt)
                self.setCurrentBlockState(previous)
            return
        if not text:
            self.setCurrentBlockState(0)
            return
        opening = self._FENCE_OPEN_RE.match(text)
        if opening is not None:
            # Fence line, info string included: dim + mono. The fence length
            # stays in the block state through EOF when it never closes.
            self._apply(0, len(text), self._fence_fmt)
            self.setCurrentBlockState(len(opening.group(1)))
            return
        self.setCurrentBlockState(0)
        if self._RULE_RE.match(text):
            self._apply(0, len(text), self._dim_fmt)
            return
        match = self._HEADING_RE.match(text)
        if match:
            marker_end = match.end(2)
            self._apply(0, marker_end, self._dim_fmt)
            rest = len(text) - marker_end
            if rest > 0:
                level = len(match.group(1))
                heading = self._heading_fmts[level]
                self._apply(marker_end, rest, heading)
                self._inline(text, marker_end, base=heading)
            return
        match = self._QUOTE_RE.match(text)
        if match and match.group(1):
            marker_end = match.end(1)
            self._apply(0, marker_end, self._dim_fmt)
            rest = len(text) - marker_end
            if rest > 0:
                self._apply(marker_end, rest, self._quote_fmt)
                self._inline(text, marker_end, base=self._quote_fmt)
            return
        match = self._LIST_RE.match(text)
        if match:
            self._apply(match.start(2), len(match.group(2)), self._accent_fmt)
            self._inline(text, match.start(4))
            return
        self._inline(text, 0)

    def _inline(
        self, text: str, start: int, base: QTextCharFormat | None = None
    ) -> None:
        fmts = self._inline_fmts if base is None else self._make_inline_fmts(base)
        segments: list[tuple[int, int, QTextCharFormat]] = []
        pos = start
        length = len(text)
        while pos < length:
            match = _INLINE_RE.search(text, pos)
            if match is None:
                break
            if base is not None and match.start() > pos:
                segments.append((pos, match.start(), base))
            if match.group("code") is not None:
                seg_start, seg_end = match.start(), match.end()
                segments.append((seg_start, seg_start + 1, fmts["marker"]))
                segments.append((seg_start + 1, seg_end - 1, fmts["code"]))
                segments.append((seg_end - 1, seg_end, fmts["marker"]))
            elif match.group("link") is not None:
                text_start, text_end = match.start("link_text"), match.end("link_text")
                url_start, url_end = match.start("link_url"), match.end("link_url")
                segments.append((match.start(), text_start, fmts["marker"]))
                segments.append((text_start, text_end, fmts["link"]))
                segments.append((text_end, url_start, fmts["marker"]))
                segments.append((url_start, url_end, fmts["url"]))
                segments.append((url_end, match.end(), fmts["marker"]))
            elif match.group("bi") is not None:
                self._append_marked(
                    segments, match, "bi_body", fmts["bi"], fmts["marker"]
                )
            elif match.group("b") is not None:
                self._append_marked(
                    segments, match, "b_body", fmts["bold"], fmts["marker"]
                )
            elif match.group("i") is not None:
                self._append_marked(
                    segments, match, "i_body", fmts["italic"], fmts["marker"]
                )
            elif match.group("s") is not None:
                self._append_marked(
                    segments, match, "s_body", fmts["strike"], fmts["marker"]
                )
            pos = match.end()
        if base is not None and pos < length:
            segments.append((pos, length, base))
        for seg_start, seg_end, fmt in segments:
            self._apply(seg_start, seg_end - seg_start, fmt)

    @staticmethod
    def _append_marked(
        segments: list[tuple[int, int, QTextCharFormat]],
        match: re.Match[str],
        body: str,
        content_fmt: QTextCharFormat,
        marker_fmt: QTextCharFormat,
    ) -> None:
        body_start, body_end = match.start(body), match.end(body)
        segments.append((match.start(), body_start, marker_fmt))
        segments.append((body_start, body_end, content_fmt))
        segments.append((body_end, match.end(), marker_fmt))


# ── the window ──────────────────────────────────────────────────────────────

_MIN_W, _MIN_H = 420, 320
_DEFAULT_W, _DEFAULT_H = 640, 720
_OPACITY_MIN, _OPACITY_MAX = 0.75, 1.0
_DEFAULT_OPACITY = 0.93
_AUTOSAVE_MS = 500
_GEOMETRY_MS = 400
_RADIUS = 16
_BODY_PT = 11.5

_STYLE = """
QWidget#carnetRoot, QWidget#carnetHeader { background: transparent; }
QLineEdit#carnetTitle {
    background: transparent; border: none;
    color: #cdd6f4; padding: 2px 4px; border-radius: 6px;
    selection-background-color: rgba(122, 162, 247, 110);
}
QLineEdit#carnetTitle:focus { background: rgba(255, 255, 255, 10); }
QScrollArea#carnetStrip { background: transparent; border: none; }
QWidget#carnetStripBody { background: transparent; }
QPushButton#carnetChip {
    background: transparent; border: none; border-radius: 9px;
    color: #7f849c; padding: 3px 10px;
}
QPushButton#carnetChip:hover { background: rgba(255, 255, 255, 10); color: #cdd6f4; }
QPushButton#carnetChip[active="true"] {
    background: rgba(122, 162, 247, 45); color: #cdd6f4;
}
QPushButton#carnetNew, QPushButton#carnetMode {
    background: rgba(255, 255, 255, 8);
    border: 1px solid rgba(255, 255, 255, 18);
    border-radius: 9px; color: #cdd6f4; padding: 4px 10px;
}
QPushButton#carnetNew:hover, QPushButton#carnetMode:hover {
    background: rgba(122, 162, 247, 45);
}
QLabel#carnetWords { color: #7f849c; }
QLabel#carnetWords[error="true"] { color: #f7768e; }
QPlainTextEdit#carnetEditor, QTextBrowser#carnetReader {
    background: transparent; border: none; color: #cdd6f4;
    selection-background-color: rgba(122, 162, 247, 110);
    selection-color: #ffffff;
}
QScrollBar:horizontal { height: 6px; background: transparent; margin: 0; }
QScrollBar::handle:horizontal {
    background: rgba(205, 214, 244, 60); border-radius: 3px; min-width: 24px;
}
QScrollBar::add-line:horizontal, QScrollBar::sub-line:horizontal { width: 0px; }
QScrollBar::add-page:horizontal, QScrollBar::sub-page:horizontal {
    background: transparent;
}
"""

_READ_CSS = """
h1 { color: #cdd6f4; font-size: 26px; margin-top: 14px; margin-bottom: 8px; }
h2 { color: #cdd6f4; font-size: 21px; margin-top: 12px; margin-bottom: 6px; }
h3 { color: #cdd6f4; font-size: 18px; margin-top: 10px; margin-bottom: 5px; }
h4, h5, h6 { color: #cdd6f4; font-size: 16px; margin-top: 8px; margin-bottom: 4px; }
p, li, td, th { color: #cdd6f4; }
a { color: #7aa2f7; }
code { font-family: monospace; color: #cdd6f4;
       background-color: rgba(255, 255, 255, 0.07); }
pre { font-family: monospace; color: #cdd6f4;
      background-color: rgba(255, 255, 255, 0.07); }
blockquote { color: #7f849c; margin-left: 10px; }
hr { color: #2f3446; }
"""


def _always_on_top_setting() -> bool:
    raw = settings.get("carnet_always_on_top")
    return True if raw is None else bool(raw)


def _clamp_opacity(value: object) -> float:
    try:
        number = float(value)  # type: ignore[arg-type]
    except (TypeError, ValueError):
        return _DEFAULT_OPACITY
    if not math.isfinite(number):
        return _DEFAULT_OPACITY
    return max(_OPACITY_MIN, min(_OPACITY_MAX, number))


class _Grip(QSizeGrip):
    """A subtle corner grip drawn in the glass palette (the stock one is a
    light-theme triangle that vanishes on dark glass)."""

    def paintEvent(self, event) -> None:
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing)
        painter.setPen(QPen(QColor(205, 214, 244, 70), 1.4))
        w, h = self.width(), self.height()
        for i in range(3):
            off = 4 + i * 4
            painter.drawLine(w - off, h - 3, w - 3, h - off)


class Carnet(QWidget):
    """Le Carnet window: frameless dark glass, one document at a time, and a
    direct dictation sink for the focused editor."""

    take_ready = Signal(str, object)

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setWindowTitle("TuParles · Carnet")
        self.setAttribute(Qt.WA_TranslucentBackground, True)
        self.setMinimumSize(_MIN_W, _MIN_H)
        self.resize(_DEFAULT_W, _DEFAULT_H)

        self._opacity = _clamp_opacity(settings.get("carnet_opacity"))
        self._always_on_top = _always_on_top_setting()
        self._apply_window_flags()

        self._store = NotebookStore()
        try:
            self._store.ensure_default()
        except OSError:
            pass
        self._stem = DEFAULT_DOC
        self._read_mode = False
        self._saved_text = ""
        self._save_failed = False
        self._drag_offset: QPoint | None = None
        self._syncing_title = False
        self._retired_docs: list[QTextDocument] = []

        self._build_ui()
        self._build_timers()
        self._load_doc(DEFAULT_DOC)
        self._restore_geometry()
        self.take_ready.connect(self.insert_take)

    # ---- construction -----------------------------------------------------

    def _apply_window_flags(self) -> None:
        flags = Qt.FramelessWindowHint | Qt.Window
        if self._always_on_top:
            flags |= Qt.WindowStaysOnTopHint
        self.setWindowFlags(flags)

    def _build_ui(self) -> None:
        self.setObjectName("carnetRoot")
        self.setStyleSheet(_STYLE)

        root = QVBoxLayout(self)
        root.setContentsMargins(16, 12, 16, 12)
        root.setSpacing(8)

        self._header = QWidget(self)
        self._header.setObjectName("carnetHeader")
        self._header.installEventFilter(self)
        header = QHBoxLayout(self._header)
        header.setContentsMargins(2, 2, 2, 2)
        header.setSpacing(6)

        self._title = QLineEdit(self._header)
        self._title.setObjectName("carnetTitle")
        self._title.setFrame(False)
        self._title.setFixedWidth(110)
        self._title.setToolTip("Titre du carnet — Entrée pour renommer le fichier")
        title_font = self._title.font()
        title_font.setBold(True)
        title_font.setPointSizeF(13.0)
        self._title.setFont(title_font)
        self._title.editingFinished.connect(self._commit_title)
        self._title.installEventFilter(self)
        header.addWidget(self._title)

        self._strip = QScrollArea(self._header)
        self._strip.setObjectName("carnetStrip")
        self._strip.setWidgetResizable(True)
        self._strip.setFrameShape(QFrame.NoFrame)
        self._strip.setVerticalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self._strip.setHorizontalScrollBarPolicy(Qt.ScrollBarAsNeeded)
        self._strip.setFixedHeight(38)
        self._strip.setMinimumWidth(36)
        self._strip.viewport().setAutoFillBackground(False)
        self._strip_body = QWidget()
        self._strip_body.setObjectName("carnetStripBody")
        self._strip_layout = QHBoxLayout(self._strip_body)
        self._strip_layout.setContentsMargins(0, 0, 0, 0)
        self._strip_layout.setSpacing(4)
        self._strip_layout.addStretch(1)
        self._strip.setWidget(self._strip_body)
        self._chips: dict[str, QPushButton] = {}
        header.addWidget(self._strip, 1)

        self._new_btn = QPushButton("Nouveau", self._header)
        self._new_btn.setObjectName("carnetNew")
        self._new_btn.setCursor(Qt.PointingHandCursor)
        self._new_btn.setToolTip("Nouveau carnet (sans-titre)")
        self._new_btn.clicked.connect(lambda _checked=False: self.new_document())
        header.addWidget(self._new_btn)

        self._mode_btn = QPushButton("Lire", self._header)
        self._mode_btn.setObjectName("carnetMode")
        self._mode_btn.setCursor(Qt.PointingHandCursor)
        self._mode_btn.setToolTip("Basculer entre Écrire et Lire")
        self._mode_btn.clicked.connect(self._toggle_read_mode)
        header.addWidget(self._mode_btn)

        self._words = QLabel("0 mots", self._header)
        self._words.setObjectName("carnetWords")
        words_font = self._words.font()
        words_font.setPointSizeF(9.5)
        self._words.setFont(words_font)
        header.addWidget(self._words)

        root.addWidget(self._header)

        self._stack = QStackedWidget(self)
        root.addWidget(self._stack, 1)

        self._editor = QPlainTextEdit(self._stack)
        self._editor.setObjectName("carnetEditor")
        self._editor.setFrameShape(QFrame.NoFrame)
        self._editor.setWordWrapMode(QTextOption.WrapAtWordBoundaryOrAnywhere)
        self._editor.viewport().setAutoFillBackground(False)
        chord = "Right Option + Right Command" if IS_MACOS else "Right Ctrl + Right Alt"
        self._editor.setPlaceholderText(f"Commence à dicter… ({chord})")
        self._editor.installEventFilter(self)
        body_font = self._editor.font()
        body_font.setPointSizeF(_BODY_PT)
        self._editor.setFont(body_font)
        self._editor.document().setDefaultFont(body_font)
        editor_palette = self._editor.palette()
        editor_palette.setColor(editor_palette.ColorRole.Text, _TEXT_LIVE)
        editor_palette.setColor(editor_palette.ColorRole.PlaceholderText, _TEXT_DIM)
        self._editor.setPalette(editor_palette)
        self._highlighter = MarkdownHighlighter(self._editor.document(), _BODY_PT)
        self._editor.textChanged.connect(self._on_text_changed)
        self._stack.addWidget(self._editor)

        self._viewer = QTextBrowser(self._stack)
        self._viewer.setObjectName("carnetReader")
        self._viewer.setFrameShape(QFrame.NoFrame)
        self._viewer.setOpenExternalLinks(True)
        self._viewer.setOpenLinks(True)
        self._viewer.viewport().setAutoFillBackground(False)
        self._viewer.installEventFilter(self)
        viewer_font = self._viewer.font()
        viewer_font.setPointSizeF(_BODY_PT)
        self._viewer.setFont(viewer_font)
        self._viewer.document().setDefaultFont(viewer_font)
        self._viewer.document().setDefaultStyleSheet(_READ_CSS)
        viewer_palette = self._viewer.palette()
        viewer_palette.setColor(viewer_palette.ColorRole.Text, _TEXT_LIVE)
        viewer_palette.setColor(viewer_palette.ColorRole.Base, Qt.transparent)
        self._viewer.setPalette(viewer_palette)
        self._stack.addWidget(self._viewer)
        self._stack.setCurrentWidget(self._editor)

        self._grip = _Grip(self)
        self._grip.setFixedSize(16, 16)
        self._grip.raise_()

    def _build_timers(self) -> None:
        self._save_timer = QTimer(self)
        self._save_timer.setSingleShot(True)
        self._save_timer.setInterval(_AUTOSAVE_MS)
        self._save_timer.timeout.connect(self.save_now)

        self._geo_timer = QTimer(self)
        self._geo_timer.setSingleShot(True)
        self._geo_timer.setInterval(_GEOMETRY_MS)
        self._geo_timer.timeout.connect(self._save_geometry_now)

    # ---- public accessors -------------------------------------------------

    @property
    def stem(self) -> str:
        return self._stem

    @property
    def current_doc(self) -> str:
        return self._stem

    @property
    def word_count(self) -> int:
        return len(self._editor.toPlainText().split())

    @property
    def read_mode(self) -> bool:
        return self._read_mode

    def text(self) -> str:
        return self._editor.toPlainText()

    def current_text(self) -> str:
        return self.text()

    # ---- document lifecycle ----------------------------------------------

    def _load_doc(self, stem: str) -> None:
        """Load `stem` into a fresh document (so cursors from the previous
        document can never mutate the new one), refresh title, strip and
        word count."""
        self._stem = stem
        text = self._store.load(stem)
        self._saved_text = text
        self._save_timer.stop()
        old_doc = self._editor.document()
        document = QTextDocument(self._editor)
        document.setDocumentLayout(QPlainTextDocumentLayout(document))
        document.setDefaultFont(self._editor.font())
        document.setUndoRedoEnabled(True)
        self._highlighter.setDocument(document)
        self._editor.setDocument(document)
        if old_doc is not None and old_doc is not document:
            self._retired_docs.append(old_doc)
        self._editor.blockSignals(True)
        self._editor.setPlainText(text)
        self._editor.blockSignals(False)
        self._set_title_text(display_name(stem))
        self._update_word_count()
        self._rebuild_strip()
        if self._read_mode:
            self._render_read()

    def _set_title_text(self, text: str) -> None:
        self._syncing_title = True
        try:
            self._title.setText(text)
            self._title.setCursorPosition(0)
        finally:
            self._syncing_title = False

    def _rebuild_strip(self) -> None:
        while self._strip_layout.count():
            item = self._strip_layout.takeAt(0)
            widget = item.widget() if item is not None else None
            if widget is not None:
                widget.deleteLater()
        self._chips = {}
        for stem in self._store.list_docs():
            chip = QPushButton(display_name(stem), self._strip_body)
            chip.setObjectName("carnetChip")
            chip.setFlat(True)
            chip.setCursor(Qt.PointingHandCursor)
            chip.setProperty("active", stem == self._stem)
            chip.clicked.connect(lambda _c=False, s=stem: self.set_document(s))
            self._strip_layout.addWidget(chip)
            self._chips[stem] = chip
        self._strip_layout.addStretch(1)

    def _refresh_chip_states(self) -> None:
        for stem, chip in self._chips.items():
            chip.setProperty("active", stem == self._stem)
            chip.style().unpolish(chip)
            chip.style().polish(chip)
            chip.update()

    def set_document(self, stem: str) -> None:
        """Switch to `stem`, saving the current document first. A failed save
        aborts the switch: the current buffer and stem stay put."""
        if not stem or stem == self._stem:
            return
        if not self.save_now():
            return
        self._load_doc(stem)
        if not self._read_mode:
            self._editor.setFocus()

    def new_document(self) -> str:
        """Create a fresh uniquely-named document and switch to it. A failed
        save aborts before creating anything."""
        if not self.save_now():
            return self._stem
        try:
            stem = self._store.create()
        except OSError:
            self._set_save_error(True)
            return self._stem
        self._load_doc(stem)
        if self._read_mode:
            self.set_read_mode(False)
        self._editor.setFocus()
        return stem

    def _commit_title(self) -> None:
        if self._syncing_title:
            return
        if self._stem == DEFAULT_DOC:
            self._set_title_text(display_name(DEFAULT_DOC))
            return
        # Flush to the current file BEFORE moving it: a failed save aborts the
        # rename (current stem, buffer and title intact) and shows the failure.
        if not self.save_now():
            self._set_title_text(display_name(self._stem))
            return
        try:
            new_stem = self._store.rename(self._stem, self._title.text())
        except OSError:
            self._set_title_text(display_name(self._stem))
            return
        if new_stem == self._stem:
            self._set_title_text(display_name(self._stem))
            return
        self._stem = new_stem
        self._set_title_text(display_name(new_stem))
        self._rebuild_strip()

    # ---- writing / reading ------------------------------------------------

    def _on_text_changed(self) -> None:
        self._update_word_count()
        self._save_timer.start()

    def _update_word_count(self) -> None:
        if self._save_failed:
            return  # keep the failure visible until a save succeeds
        count = self.word_count
        self._words.setText("1 mot" if count == 1 else f"{count} mots")

    def _set_save_error(self, failed: bool) -> None:
        """Surface a save failure in the word-count label (error palette)
        until the next successful save; the buffer itself is never touched."""
        self._save_failed = bool(failed)
        self._words.setProperty("error", bool(failed))
        if failed:
            self._words.setText("Échec de l'enregistrement")
            self._words.setToolTip(
                "La sauvegarde a échoué — vérifie l'espace disque ou les droits "
                "du dossier des carnets."
            )
        else:
            self._words.setToolTip("")
            self._update_word_count()
        self._words.style().unpolish(self._words)
        self._words.style().polish(self._words)
        self._words.update()

    def save_now(self) -> bool:
        """Flush the current document to disk immediately. Returns False (and
        shows the failure in the UI) when the write fails; editing continues."""
        self._save_timer.stop()
        text = self._editor.toPlainText()
        try:
            self._store.save(self._stem, text)
        except OSError:
            self._set_save_error(True)
            return False
        self._saved_text = text
        if self._save_failed:
            self._set_save_error(False)
        return True

    def set_read_mode(self, on: bool) -> None:
        """Toggle between Écrire (source + highlighter) and Lire (rendered)."""
        on = bool(on)
        if on == self._read_mode:
            if not on:
                self._editor.setFocus()
            return
        self._read_mode = on
        if on:
            self._render_read()
            self._stack.setCurrentWidget(self._viewer)
            self._mode_btn.setText("Écrire")
        else:
            self._stack.setCurrentWidget(self._editor)
            self._mode_btn.setText("Lire")
            self._editor.setFocus()

    def _toggle_read_mode(self) -> None:
        self.set_read_mode(not self._read_mode)

    def _render_read(self) -> None:
        self._viewer.setMarkdown(self._editor.toPlainText())
        self._viewer.verticalScrollBar().setValue(0)

    # ---- dictation sink ---------------------------------------------------

    def is_active_target(self) -> bool:
        """True iff the window is visible and holds focus (the window itself
        is active, or the focus widget is this widget or a descendant)."""
        if not self.isVisible():
            return False
        if self.isActiveWindow():
            return True
        focus = QApplication.focusWidget()
        if focus is None:
            return False
        return focus is self or self.isAncestorOf(focus)

    def begin_take(self):
        """Copy of the editor's current cursor — the live anchor for a take
        started now. Preserves any selection (the take replaces it)."""
        return QTextCursor(self._editor.textCursor())

    def commit_from_worker(self, text: str, anchor=None) -> None:
        """Safe from the decode worker: emit; the queued connection delivers
        on the GUI thread."""
        self.take_ready.emit(text, anchor)

    def insert_take(self, text: str, anchor=None) -> None:
        """Insert a decoded take at its anchor, in one undo step.

        Falls back to the editor's current cursor (replacing any selection)
        when the anchor is missing, belongs to another/dead document, or
        fails — the text is never lost. Moves the user's caret to the end of
        the inserted text only when it was still at the anchor.
        """
        if not text:
            return
        editor = self._editor
        document = editor.document()
        user_cursor = editor.textCursor()
        use_anchor = False
        if anchor is not None:
            try:
                # Document identity, not just a per-instance id: two Carnets
                # each have a uid 1, and a cursor from the other one must not
                # match this document.
                anchor_doc = anchor.document()
                if (
                    anchor_doc is not None
                    and anchor_doc is document
                    and not anchor.isNull()
                ):
                    use_anchor = True
            except Exception:
                use_anchor = False

        inserted = False
        if use_anchor:
            try:
                cursor = QTextCursor(anchor)
                # Full state comparison: a selection the user made while the
                # take decoded (even ending at the anchor) must not be cleared.
                caret_at_anchor = (
                    user_cursor.position() == cursor.position()
                    and user_cursor.anchor() == cursor.anchor()
                    and user_cursor.hasSelection() == cursor.hasSelection()
                )
                self._insert_block(cursor, text)
                inserted = True
            except Exception:
                use_anchor = False
        if not inserted:
            cursor = QTextCursor(user_cursor)
            caret_at_anchor = True
            self._insert_block(cursor, text)
        if use_anchor and not caret_at_anchor:
            pass  # the user moved the caret: leave it where they put it
        else:
            editor.setTextCursor(cursor)
        self._update_word_count()
        self._save_timer.start()
        if self._read_mode:
            self._render_read()

    @staticmethod
    def _insert_block(cursor: QTextCursor, text: str) -> None:
        cursor.beginEditBlock()
        try:
            if cursor.hasSelection():
                cursor.removeSelectedText()
            cursor.insertText(text)
        finally:
            cursor.endEditBlock()

    # ---- geometry / visibility -------------------------------------------

    def _place_grip(self) -> None:
        self._grip.move(
            self.width() - self._grip.width(), self.height() - self._grip.height()
        )
        self._grip.raise_()

    def _restore_geometry(self) -> None:
        raw = settings.get("carnet_geometry")
        if not isinstance(raw, dict):
            return
        try:
            if any(isinstance(raw[k], bool) for k in ("x", "y", "w", "h")):
                return
            x, y = int(raw["x"]), int(raw["y"])
            w, h = int(raw["w"]), int(raw["h"])
            w, h = max(_MIN_W, w), max(_MIN_H, h)
            # Corrupted huge coordinates overflow Qt's int32 QPoint/QRect;
            # ignore them and keep the default geometry instead of crashing.
            limit = 1_000_000
            if any(abs(value) > limit for value in (x, y, w, h)):
                return
            screen = (
                QApplication.screenAt(QPoint(x + w // 2, y + h // 2))
                or QApplication.primaryScreen()
            )
            if screen is not None:
                avail = screen.availableGeometry()
                if avail.width() > 0 and avail.height() > 0:
                    w = min(w, avail.width())
                    h = min(h, avail.height())
                    x = max(avail.left(), min(x, avail.right() - w + 1))
                    y = max(avail.top(), min(y, avail.bottom() - h + 1))
            if hasattr(self, "_geo_timer"):
                self._geo_timer.stop()
            self.setGeometry(x, y, w, h)
        except (KeyError, TypeError, ValueError, OverflowError):
            return
        if hasattr(self, "_geo_timer"):
            self._geo_timer.stop()

    def _save_geometry_now(self) -> None:
        if hasattr(self, "_geo_timer"):
            self._geo_timer.stop()
        geo = self.geometry()
        settings.put(
            "carnet_geometry",
            {"x": geo.x(), "y": geo.y(), "w": geo.width(), "h": geo.height()},
        )

    def _schedule_geometry_save(self) -> None:
        if hasattr(self, "_geo_timer"):
            self._geo_timer.start()

    def moveEvent(self, event) -> None:
        super().moveEvent(event)
        self._schedule_geometry_save()

    def resizeEvent(self, event) -> None:
        super().resizeEvent(event)
        self._place_grip()
        self._schedule_geometry_save()

    def showEvent(self, event) -> None:
        super().showEvent(event)
        self._grip.raise_()
        settings.put("carnet_visible", True)

    def hideEvent(self, event) -> None:
        if self.save_now():
            self._save_geometry_now()
            settings.put("carnet_visible", False)
        super().hideEvent(event)

    def closeEvent(self, event) -> None:
        if not self.save_now():
            event.ignore()  # stay open with the failure showing; nothing lost
            return
        self._save_geometry_now()
        settings.put("carnet_visible", False)
        super().closeEvent(event)

    def _bury(self) -> None:
        if not self.save_now():
            return  # stay visible with the failure showing; nothing is lost
        self._save_geometry_now()
        self.hide()

    def toggle_visible(self) -> None:
        """Tray door: show + focus the Carnet, or bury it (autosaved)."""
        if self.isVisible():
            if not self.save_now():
                return
            self.hide()
            return
        self.setAttribute(Qt.WA_ShowWithoutActivating, False)
        self.show()
        self.raise_()
        self.activateWindow()
        if not self._read_mode:
            self._editor.setFocus()

    def show_restored(self) -> None:
        """Show without stealing focus — used at daemon boot when the Carnet
        was open when TuParles quit."""
        self.setAttribute(Qt.WA_ShowWithoutActivating, True)
        self.show()
        self.raise_()
        self.setAttribute(Qt.WA_ShowWithoutActivating, False)

    def apply_settings(self) -> None:
        """Re-read opacity, always-on-top and notebook_dir (Réglages live)."""
        self._opacity = _clamp_opacity(settings.get("carnet_opacity"))
        self.update()
        on_top = _always_on_top_setting()
        if on_top != self._always_on_top:
            self._always_on_top = on_top
            was_visible = self.isVisible()
            pos = self.pos()
            self._apply_window_flags()
            if was_visible:
                self.move(pos)
                self.show()
                self.raise_()
        new_dir = notebook_dir()
        try:
            changed = new_dir.resolve() != self._store.directory.resolve()
        except OSError:
            changed = new_dir != self._store.directory
        if changed:
            if not self.save_now():
                return
            store = NotebookStore(new_dir)
            try:
                store.ensure_default()
            except OSError:
                pass
            self._store = store
            stems = store.list_docs()
            target = self._stem if self._stem in stems else DEFAULT_DOC
            self._load_doc(target)

    # ---- painting / input -------------------------------------------------

    def paintEvent(self, event) -> None:
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing)
        rect = QRectF(self.rect()).adjusted(0.5, 0.5, -0.5, -0.5)
        background = QColor(_BG)
        background.setAlpha(round(255 * self._opacity))
        painter.setPen(QPen(QColor(255, 255, 255, 18), 1))
        painter.setBrush(background)
        painter.drawRoundedRect(rect, _RADIUS, _RADIUS)

    def eventFilter(self, obj, event) -> bool:
        etype = event.type()
        if (
            etype == QEvent.KeyPress
            and event.key() == Qt.Key_Escape
            and obj in (self._editor, self._title, self._viewer, self._header)
        ):
            self._bury()
            return True
        if obj is self._header:
            if etype == QEvent.MouseButtonPress and event.button() == Qt.LeftButton:
                self._start_drag(event.globalPosition().toPoint())
                return True
            if (
                etype == QEvent.MouseMove
                and self._drag_offset is not None
                and event.buttons() & Qt.LeftButton
            ):
                self._drag_move(event.globalPosition().toPoint())
                return True
            if etype == QEvent.MouseButtonRelease and self._drag_offset is not None:
                self._end_drag()
                return True
        return super().eventFilter(obj, event)

    def keyPressEvent(self, event) -> None:
        if event.key() == Qt.Key_Escape:
            self._bury()
            event.accept()
            return
        super().keyPressEvent(event)

    def mousePressEvent(self, event: QMouseEvent) -> None:
        if event.button() == Qt.LeftButton:
            self._start_drag(event.globalPosition().toPoint())
            event.accept()
            return
        super().mousePressEvent(event)

    def mouseMoveEvent(self, event: QMouseEvent) -> None:
        if self._drag_offset is not None and event.buttons() & Qt.LeftButton:
            self._drag_move(event.globalPosition().toPoint())
            event.accept()
            return
        super().mouseMoveEvent(event)

    def mouseReleaseEvent(self, event: QMouseEvent) -> None:
        if self._drag_offset is not None and event.button() == Qt.LeftButton:
            self._end_drag()
            event.accept()
            return
        super().mouseReleaseEvent(event)

    def _start_drag(self, global_pos: QPoint) -> None:
        self._drag_offset = global_pos - self.frameGeometry().topLeft()

    def _drag_move(self, global_pos: QPoint) -> None:
        if self._drag_offset is not None:
            self.move(global_pos - self._drag_offset)

    def _end_drag(self) -> None:
        self._drag_offset = None
