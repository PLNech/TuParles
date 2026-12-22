"""Spoken slashes — "slash" is a path separator (#53 family).

You dictate INTO Claude Code, a shell, a URL bar, a code comment. All of them
spell `/` the same way you say it: "slash". So the rule is simple and total —
**every spoken "slash" becomes "/"**, glued on the right like a prefix and,
depending on its role, glued or separated on the left:

    "slash help"                  → "/help"          (a command)
    "let's use slash impeccable"  → "let's use /impeccable" (prefix mention)
    "endpoint slash habits"       → "endpoint/habits" (a REST path)
    "code slash slash comment"    → "code//comment"   (a // comment)
    "et slash ou"                 → "et/ou"          (an infix separator)

`/` is always right-attached; the only question is **left-attachment**. It is a
binary decision, taken from the token on the RIGHT (a registered command/skill
name → prefix, keep the space before) and the position (line head / after
punctuation → prefix). The left word is never inspected, so the rule is
language-neutral: "utilise slash impeccable", "day slash night", "qualité slash
prix" all fall out of the same lookup. Unregistered right tokens default to the
old infix glue — the one accepted cost is a path segment that happens to be a
command name ("endpoint slash memory" → "endpoint /memory").

This fires ANYWHERE, not just at a line head (the product owner's call: when you
say "slash" you mean the glyph, near enough always — 2026-06-28 take forensics).
Three refinements on top of the bare substitution:

  Ontology canonicalisation — a curated set of Claude Code commands fixes the
    spelling the decoder splits: "slash pré compact" → "/pre-compact",
    "slash code review" → "/code-review". This is the ONE place the slash isn't a
    dumb separator: it joins/hyphenates a known multi-word command name.

  Sentence breaks survive — "/" glues to adjacent word characters, but a "/"
    that lands after sentence punctuation keeps its space ("Bonjour. /help", not
    "Bonjour./help"). The glue is between *words*, where a path lives.

  Prefix mentions keep their space — a known command right of the slash starts
    a new token ("use /impeccable"), so the left glue is skipped. The command
    registry is built-ins + installed Claude Code commands/skills discovered
    under `$CLAUDE_CONFIG_DIR` (or `~/.claude`) + `settings["slash_commands"]`.

DOCTRINE NOTE. This deliberately relaxes the house "when in doubt, it's text"
asymmetry: a prose "rapport qualité slash prix" becomes "qualité/prix", and that
is accepted because in this user's dictation "slash" is virtually always the
glyph. It stays a setting — `settings["syntax"]["slashes"]` turns the whole
family off — and the decode-time half (so Whisper hears "slash" at all) lives in
`seed_prompt.COMMAND_SEED`, validated to rescue "slash precompact" from decoding
as "c'est l'âge prix compact".

STILL HARD (the roadmap): full URLs spoken fast ("https deux-points slash slash
…") mangle *acoustically* into "https2…/slashnek" before any text rule sees them,
and code constructs (function_names(), :: , -> ) want their own grammar. Those
need the spoken spell/dictation mode ([[url-dictation-mode-followup]]); this
family is the separator, not that mode.

`settings["slash_commands"]` (a flat list) extends the command ontology with your
own — smart default, total override.
"""

from __future__ import annotations

import os
import re
import time
import unicodedata
from functools import lru_cache
from pathlib import Path

from tuparles import settings, syntax

# The command ontology: Claude Code built-ins plus the skills a user of THIS repo
# dictates. Canonical (hyphenated) form on the left is what we emit; matching
# ignores spaces/hyphens/case, so "code review" / "code-review" / "codereview"
# all land on "/code-review". Extend per project via settings["slash_commands"].
KNOWN_COMMANDS: tuple[str, ...] = (
    # Claude Code built-ins
    "help",
    "clear",
    "compact",
    "config",
    "cost",
    "init",
    "memory",
    "model",
    "review",
    "status",
    "vim",
    "agents",
    "context",
    "resume",
    "export",
    "login",
    "logout",
    "doctor",
    "bug",
    "mcp",
    "hooks",
    "permissions",
    "ide",
    "add-dir",
    "pr-comments",
    "release-notes",
    "terminal-setup",
    # Skills this repo leans on (the names the user says out loud)
    "pre-compact",
    "session-planning",
    "code-review",
    "security-review",
    "verify",
    "simplify",
    "loop",
    "run",
    "fewer-permission-prompts",
    "keybindings-help",
    "claude-api",
    "deep-research",
    "update-config",
)

# Up to this many spoken words may form one command name ("terminal setup",
# "fewer permission prompts"). Bounds the join search; commands are short.
_MAX_WORDS = 3

# How long a filesystem discovery of installed commands/skills stays fresh
# before a new take rescans (a skill installed mid-session is picked up then).
_DISCOVERY_TTL_S = 60


def _strip_accents(s: str) -> str:
    """Fold diacritics to ASCII: "pré" → "pre", "dépôt" → "depot". Commands and
    path segments are ASCII; the decoder writes the accent, we trim it."""
    folded = unicodedata.normalize("NFKD", s)
    return "".join(c for c in folded if not unicodedata.combining(c))


def _key(s: str) -> str:
    """Collapse a spoken fragment to its match key: accent-folded, lowercase,
    alphanumerics only. "Pré-Compact.", "pre compact" and "precompact" all →
    "precompact"."""
    return re.sub(r"[^a-z0-9]", "", _strip_accents(s.lower()))


def discover_commands(claude_dir: Path) -> set[str]:
    """Names of installed Claude Code commands and skills under one config dir.

    `commands/*.md` gives the command stems; `skills/*/SKILL.md` gives the skill
    directory names. Missing/unreadable dirs are simply empty — discovery is a
    convenience, never a reason a take fails."""
    found: set[str] = set()
    try:
        for path in (claude_dir / "commands").glob("*.md"):
            if path.is_file() and path.stem:
                found.add(path.stem)
    except OSError:
        pass
    try:
        for entry in (claude_dir / "skills").iterdir():
            if entry.is_dir() and (entry / "SKILL.md").is_file():
                found.add(entry.name)
    except OSError:
        pass
    return found


@lru_cache(maxsize=8)
def _discovered_cached(claude_dir: str, _bucket: int) -> frozenset[str]:
    return frozenset(discover_commands(Path(claude_dir)))


def _installed_commands() -> set[str]:
    """Discovered commands/skills, cached in 60 s buckets. Off via
    `settings["slash_discover_commands"] = False` for a hermetic install."""
    if settings.get("slash_discover_commands") is False:
        return set()
    try:
        base = Path(os.environ.get("CLAUDE_CONFIG_DIR") or Path.home() / ".claude")
    except (OSError, RuntimeError):
        return set()
    bucket = int(time.time() // _DISCOVERY_TTL_S)
    return set(_discovered_cached(str(base), bucket))


def _ontology() -> dict[str, str]:
    """Match-key → canonical command: built-ins, discovered commands/skills,
    then user extras (which win). Built per call so a live settings edit takes
    effect without restart; discovery itself is cached in 60 s buckets."""
    table = {_key(c): c for c in KNOWN_COMMANDS}
    for c in sorted(_installed_commands()):
        if k := _key(c):
            table.setdefault(k, c)
    extra = settings.get("slash_commands")
    if isinstance(extra, list):
        for c in extra:
            if isinstance(c, str) and (k := _key(c)):
                table[k] = c.strip().lstrip("/")
    return table


# "slash" + up to three following word-tokens — the canonicalisation candidate.
_CMD_RE = re.compile(r"\bslash\b[ \t]+((?:[\w'’-]+[ \t]+){0,2}[\w'’-]+)", re.IGNORECASE)
# The bare spoken word, anywhere. \b keeps "backslash"/"slashdot" out of it.
_WORD_RE = re.compile(r"\bslash\b", re.IGNORECASE)


def apply(text: str, ctx: syntax.SyntaxContext) -> str:
    known = _ontology()
    # A per-call sentinel marks command slashes so the left-glue step can tell a
    # prefix mention ("use /impeccable") from an infix separator ("day/night").
    # Grown only if the text already contains it, keeping the transform total.
    prefix_mark = "\ue000"
    while prefix_mark in text:
        prefix_mark += "\ue000"

    def _cmd_repl(m: re.Match[str]) -> str:
        words = m.group(1).split()
        for k in range(min(len(words), _MAX_WORDS), 0, -1):
            canonical = known.get(_key("".join(words[:k])))
            if canonical:
                rest = " ".join(words[k:])
                cmd = f"{prefix_mark}/{canonical}"
                return cmd + (f" {rest}" if rest else "")
        return m.group(0)  # not a command → fall through to the bare substitution

    # 1. Canonicalise known commands (the only spelling-aware step).
    text = _CMD_RE.sub(_cmd_repl, text)
    # 2. Every remaining spoken "slash" → "/".
    text = _WORD_RE.sub("/", text)
    # 3. Collapse "/ /" → "//" (comments, URLs). Then glue:
    #    - right always attaches to a word ("/ x" → "/x");
    #    - left attaches only to plain separators, between words. Command
    #      slashes (marked) are prefixes and keep their leading space; a "/"
    #      after sentence punctuation already keeps its space because the char
    #      before the gap is not a word character.
    text = re.sub(r"/[ \t]+/", "//", text)
    text = re.sub(r"(\w)[ \t]+/", r"\1/", text)
    text = re.sub(r"/[ \t]+(?=\w)", "/", text)
    text = text.replace(prefix_mark, "")
    # 4. Whatever follows a "/" is a command or path segment → ASCII. The decoder
    #    writes "pré-compact"; the command is "pre-compact". Trim the accents.
    text = re.sub(
        r"(/)([\w'’-]+)", lambda m: m.group(1) + _strip_accents(m.group(2)), text
    )
    return text


syntax.register(
    syntax.SyntaxFeature(
        name="slashes",
        apply=apply,
        order=20,  # before quotes/caps; runs after spoken punctuation (the stage)
        summary="« slash » devient « / » partout — commandes (« slash compact » → "
        "« /compact »), chemins (« endpoint slash habits » → « endpoint/habits »), "
        "commentaires (« slash slash »). Une mention de commande garde son espace "
        "(« use slash impeccable » → « use /impeccable »). Les commandes connues "
        "sont corrigées (« slash pré compact » → « /pre-compact »).",
        triggers=(
            "slash help → /help",
            "use slash impeccable → use /impeccable",
            "endpoint slash habits → endpoint/habits",
            "slash code review → /code-review",
            "slash slash → //",
        ),
    )
)
