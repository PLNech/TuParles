"""Spoken slashes (#53). "slash" is a path separator — it becomes "/" anywhere,
gluing to its neighbours. The command ontology canonicalises known names; a "/"
after sentence punctuation keeps its space so breaks survive."""

import pytest

from tuparles import settings, syntax
from tuparles.syntax_features import slashes

_CTX = syntax.SyntaxContext()


@pytest.fixture(autouse=True)
def _isolated_discovery(tmp_path, monkeypatch):
    """Keep every test hermetic: point discovery at an empty config dir, so a
    skill installed on the developer's machine can't change an expected output.
    The discovery test overrides CLAUDE_CONFIG_DIR with its own fixture."""
    monkeypatch.setenv("CLAUDE_CONFIG_DIR", str(tmp_path / "no-claude"))


class TestCommands:
    def test_plain_command(self):
        assert slashes.apply("slash help", _CTX) == "/help"

    def test_capitalised_with_trailing_period(self):
        # Punctuation stage capitalises a line head and leaves the ASR period;
        # we still match (case-insensitive) and the period is glued, not eaten.
        assert slashes.apply("Slash help.", _CTX) == "/help."

    def test_rejoins_split_command(self):
        # The user's own example: "precompact" decoded one word or two.
        assert slashes.apply("slash pre compact", _CTX) == "/pre-compact"
        assert slashes.apply("slash precompact", _CTX) == "/pre-compact"

    def test_accented_command_folds(self):
        # The decoder writes the accent ("pré-compact"); the ontology shouldn't
        # care — fold it to the canonical "/pre-compact".
        assert slashes.apply("slash pré-compact", _CTX) == "/pre-compact"
        assert slashes.apply("slash pré compact", _CTX) == "/pre-compact"

    def test_unknown_command_accent_trimmed(self):
        # Even off-ontology, what follows a "/" is ASCII — trim the accents.
        assert slashes.apply("slash café", _CTX) == "/cafe"
        assert slashes.apply("endpoint slash dépôt", _CTX) == "endpoint/depot"

    def test_spoken_hyphen_canonicalises(self):
        # "tiret"/hyphen comes through as "-" from the punctuation stage; the
        # command join then sees "pré - compact" and lands on "/pre-compact".
        assert slashes.apply("slash pré - compact", _CTX) == "/pre-compact"
        assert slashes.apply("slash code - review", _CTX) == "/code-review"

    def test_multiword_canonical_hyphen(self):
        assert slashes.apply("slash code review", _CTX) == "/code-review"
        assert slashes.apply("slash security review", _CTX) == "/security-review"

    def test_command_keeps_its_arguments(self):
        assert slashes.apply("slash model opus", _CTX) == "/model opus"
        assert slashes.apply("slash review the diff", _CTX) == "/review the diff"

    def test_lowercases_known_command(self):
        assert slashes.apply("slash Help", _CTX) == "/help"


class TestSeparatorEverywhere:
    def test_inline_path(self):
        # The directive: fire anywhere, not just at a line head.
        assert slashes.apply("endpoint slash habits", _CTX) == "endpoint/habits"

    def test_inline_command_mention_keeps_space(self):
        # Right token is a registered command → prefix, not separator.
        assert slashes.apply("la slash memory", _CTX) == "la /memory"

    def test_double_slash_is_comment_or_scheme(self):
        assert slashes.apply("code slash slash comment", _CTX) == "code//comment"

    def test_url_path_segments(self):
        assert slashes.apply("slash slash nech.pl slash api", _CTX) == "//nech.pl/api"

    def test_prose_separator_glues(self):
        # Accepted cost of "slash means / always": this is usually what's wanted.
        assert slashes.apply("le rapport qualité slash prix", _CTX) == (
            "le rapport qualité/prix"
        )

    def test_per_line_in_a_take(self):
        assert slashes.apply("slash compact\nmerci", _CTX) == "/compact\nmerci"

    def test_preserves_indent_at_line_head(self):
        assert slashes.apply("  slash help", _CTX) == "  /help"


class TestSentenceBreaksSurvive:
    def test_slash_after_period_keeps_its_space(self):
        # The one place we DON'T glue: across a sentence break.
        assert slashes.apply("Bonjour. Slash help", _CTX) == "Bonjour. /help"

    def test_bare_trailing_slash(self):
        assert slashes.apply("il faut un slash", _CTX) == "il faut un/"


class TestSettingsOntologyExtension:
    def test_user_can_add_a_command(self, monkeypatch):
        # "It's a setting": extend the ontology without touching the source.
        monkeypatch.setattr(
            settings,
            "get",
            lambda k: ["deploy-prod"] if k == "slash_commands" else None,
        )
        assert slashes.apply("slash deploy prod", _CTX) == "/deploy-prod"


class TestPrefixSpace:
    """`/` is always right-attached; left-attachment is the role decision.

    Infix separator (`day/night`, `et/ou`) glues left. Prefix command mention
    (`let's use /impeccable`) keeps the space before it — decided from the
    right-hand token being a registered command, never from the left word.
    """

    def test_command_after_word_keeps_space(self, monkeypatch):
        monkeypatch.setattr(
            settings,
            "get",
            lambda k: ["impeccable"] if k == "slash_commands" else False,
        )
        assert (
            slashes.apply("let's use slash impeccable", _CTX) == "let's use /impeccable"
        )

    def test_multilingual_prefix_keeps_space(self, monkeypatch):
        monkeypatch.setattr(
            settings,
            "get",
            lambda k: ["impeccable"] if k == "slash_commands" else False,
        )
        assert slashes.apply("utilise slash impeccable", _CTX) == "utilise /impeccable"
        assert slashes.apply("lance slash impeccable", _CTX) == "lance /impeccable"

    def test_builtin_command_after_word_keeps_space(self):
        assert slashes.apply("use slash review", _CTX) == "use /review"
        assert (
            slashes.apply("let's use slash model opus", _CTX) == "let's use /model opus"
        )

    def test_infix_prose_still_glues(self):
        # The separator role is unchanged: right token not a command → glue.
        assert slashes.apply("day slash night", _CTX) == "day/night"
        assert slashes.apply("le rapport qualité slash prix", _CTX) == (
            "le rapport qualité/prix"
        )

    def test_unknown_after_word_defaults_to_infix(self):
        # Documented fallback: only a registered right token earns the space.
        assert slashes.apply("day slash night", _CTX) == "day/night"

    def test_space_kept_after_punctuation_too(self):
        assert slashes.apply("use, slash review", _CTX) == "use, /review"

    def test_line_head_command_unchanged(self):
        assert slashes.apply("slash help", _CTX) == "/help"


class TestDiscovery:
    def test_discovers_commands_and_skills(self, tmp_path):
        commands = tmp_path / "commands"
        commands.mkdir()
        (commands / "deploy.md").write_text("# deploy\n")
        skill = tmp_path / "skills" / "impeccable"
        skill.mkdir(parents=True)
        (skill / "SKILL.md").write_text("# impeccable\n")
        assert slashes.discover_commands(tmp_path) == {"deploy", "impeccable"}

    def test_missing_dirs_are_empty(self, tmp_path):
        assert slashes.discover_commands(tmp_path) == set()

    def test_discovered_skill_makes_prefix_aware(self, tmp_path, monkeypatch):
        skill = tmp_path / "skills" / "impeccable"
        skill.mkdir(parents=True)
        (skill / "SKILL.md").write_text("# impeccable\n")
        monkeypatch.setenv("CLAUDE_CONFIG_DIR", str(tmp_path))
        monkeypatch.setattr(
            settings,
            "get",
            lambda k: {"slash_commands": [], "slash_discover_commands": True}.get(k),
        )
        assert (
            slashes.apply("let's use slash impeccable", _CTX) == "let's use /impeccable"
        )
