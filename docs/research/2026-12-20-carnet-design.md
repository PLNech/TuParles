# Le Carnet: the durable half of TuParles

*2026-12-20. Design note for the TuParles notepad. Decided with PLN in one
dictated brief: multi-document notebook, inline-rendered Markdown (source
markers stay visible, the text they wrap is already styled), spoken notation
deferred. This note records the why; the code is `tuparles.carnet`.*

## Why a second surface

La Bulle is transient by design: it never takes focus, previews the take,
flashes, dissolves. That is right when dictation targets someone else's text
field — an IDE, a terminal, Slack. It is wrong for long-form work: a blog
paragraph or a meeting note you cannot look back at, correct, or keep
dictating into once the bubble has let go. A wrong autocorrect is worse than
a visible mishear; a *vanishing* take is worse than both.

So the Carnet is not a bigger bubble. It is the bubble's permanent sibling in
the same visual family (same glass palette, same engine accents, same
shortcut), with a different lifetime: it stays.

## The one thesis: the caret is the destination

You click in the Carnet, it takes focus like any editor, you hit the dictation
shortcut, and the text lands at your caret. This needed no new routing rule —
the take already carries a `DeliveryTarget` snapshotted at take-**start**
(`2026-06-27-ux-reflection-flow.md`). The Carnet adds a third sink to that
target (`sink == "carnet"`):

- **Direct insertion into the document buffer**, no OS paste and no clipboard
  clobber; one undo step per take (`QTextCursor.beginEditBlock`).
- **The anchor is a live `QTextCursor`**, not an offset: if you keep typing or
  fixing words while a slow take decodes, the landing point follows your edits
  and the selection you had at take-start is replaced — like typing.
- **Clicking away while it decodes cannot misroute it**: the destination was
  captured when you started speaking, the same guarantee #14 gives origin
  windows.
- Landed takes still go through `history.record`, so the standard history and
  stats see them unchanged.

Everything upstream (code-switching, lexicon, punctuation, spoken syntax,
incremental decode, commands) applies untouched because the Carnet only
replaces the last step of the pipeline.

## The writing surface

**Multi-document notebook.** Every carnet is one plain `.md` file in a
notebook folder (default under TuParles' XDG data home, overridable in
Réglages; never auto-writing into a Logseq vault). A default « Bloc » always
exists; named documents are created, renamed (title edited in place), and
autosaved (debounced, atomic write, flushed on switch/hide/quit).

**Inline-rendered Markdown.** The source stays on screen — you still see
`**bold**` — but the renderer styles the content live: bold text is bold,
headings are bigger, inline code is monospaced with a subtle ground, list
markers and link targets take the accent, protected markers are dimmed.
A `QSyntaxHighlighter` over the plain-text editor delivers this without a
webview or a WYSIWYG round-trip problem. Underscore emphasis is deliberately
not styled: technical dictation is full of `snake_case` identifiers.
A « Lire » toggle shows the fully rendered document via Qt's native
`QTextDocument.setMarkdown`.

**Window.** Frameless, rounded, draggable by the header, resizable, geometry
remembered, `Esc` buries it (autosaved), always-on-top by default with a
Réglages toggle. Translucency lives in the glass: the default background is
the bubble's `#11131B` at 93 % opacity, adjustable 75–100 % in Réglages;
body text stays at full opacity so long-form reading stays legible. The
Carnet appears from the tray (`Carnet`) and restores on launch if it was
open when TuParles quit.

## Deliberately not in V1

- **A second global shortcut to summon the Carnet.** The hotkey layer is
  three backends (`pynput`, `NSEvent`, `evdev`) built around one chord; a
  second configurable chord is its own task. The tray entry is the V1 door.
- **Spoken notation** (« titre », « puce », « à faire »). Learn which markers
  are actually said before freezing a grammar into `syntax_features`; when
  it lands it belongs to the spoken-syntax family (same home as « slash »),
  never to `commands.py`: it produces text.
- **Model cleanup.** Any future « Nettoyer la sélection » is explicit,
  selection-scoped, shows its diff and is undoable — the doctrine against
  silent rewriting is untouched.
- **Meeting structure** (speaker labels, timestamps, diarization). The
  document is plain Markdown, so the turn seams / speaker blocks the batch
  transcriber already emits can be pasted in today; diarization (#32/#108)
  lands later without a format migration.

## Verification

Tests pin the behaviours that would silently rot: notebook store
(create/rename/collision/atomic save/default Bloc), highlighter ranges
(markers dim, content styled, snake_case untouched), widget flows (autosave,
anchor tracking under edits, selection replacement, single-step undo,
document switch), and the daemon integration (a take started in the Carnet
lands in the buffer and never touches OS paste; a take started elsewhere
still pastes normally).
