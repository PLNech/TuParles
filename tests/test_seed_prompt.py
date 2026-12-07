"""Dict-seed feed (#68) — the initial_prompt builder. Pure: glossary/seeds/
lexicon/gates are all injectable, so no vocab.txt, EDA cache or artifact read
is touched.

The bias is advisory (Whisper context), so these tests pin the *merge contract*:
manual wins on dedup and rides at the tail (truncation-safe), seeds fill ahead
of it, the curated lexicon rides between seeds and the protected tail, and each
feed is gated by its own setting.
"""

from tuparles import seed_prompt


def test_none_when_empty():
    out = seed_prompt.initial_prompt(
        manual=[], seeds=[], commands=[], lexicon=[], bias_enabled=True
    )
    assert out is None  # nothing to bias toward at all → no prompt


def test_manual_only_when_bias_off():
    out = seed_prompt.initial_prompt(
        manual=["RequestOptions"], seeds=["RecordTypeA"], lexicon=[], bias_enabled=False
    )
    assert out == "Glossaire : RequestOptions."


def test_seeds_precede_manual_at_tail():
    # manual at the tail survives Whisper's 224-token tail-keep
    out = seed_prompt.initial_prompt(
        manual=["mancurated"],
        seeds=["seedA", "seedB"],
        commands=[],
        lexicon=[],
        bias_enabled=True,
    )
    assert out == "Glossaire : seedA, seedB, mancurated."


def test_manual_wins_dedup_case_insensitive():
    out = seed_prompt.initial_prompt(
        manual=["RecordTypeA"],
        seeds=["recordtypea", "Facet"],
        commands=[],
        lexicon=[],
        bias_enabled=True,
    )
    # the seed dup of RecordTypeA is dropped; manual's casing is kept, at the tail
    assert out == "Glossaire : Facet, RecordTypeA."


def test_seeds_ignored_when_bias_off_even_if_passed():
    out = seed_prompt.initial_prompt(
        manual=["a"],
        seeds=["b", "c"],
        commands=["slash"],
        lexicon=[],
        bias_enabled=False,
    )
    assert out == "Glossaire : a."  # bias off drops seeds AND the command seed


def test_command_seed_rides_between_auto_seeds_and_manual():
    # The validated command seed sits just ahead of manual (both protected),
    # after the trimmable auto-seeds. 2026-06-28 take replay rescued take 16.
    out = seed_prompt.initial_prompt(
        manual=["MyName"],
        seeds=["seedA"],
        commands=["slash", "slash help"],
        lexicon=[],
        bias_enabled=True,
    )
    assert out == "Glossaire : seedA, slash, slash help, MyName."


def test_command_seed_default_is_the_builtin():
    # Production passes commands=None → the built-in COMMAND_SEED is used.
    out = seed_prompt.initial_prompt(manual=[], seeds=[], lexicon=[], bias_enabled=True)
    assert out is not None
    assert "slash precompact" in out  # the case that rescued take 16


def test_command_seed_keeps_the_spoken_word_form():
    # Measured 2026-12-08: literal "/pre-compact" entries lost the acoustic
    # rescue on a French voice ("Sash compact", "Slash-Prepact", and prose
    # "qualité slash prix" → "qualité-prix"). The spoken phrase + the
    # post-decode rewrite is the pair that works, so this pins the decision.
    assert seed_prompt.COMMAND_SEED
    assert all(c.startswith("slash") for c in seed_prompt.COMMAND_SEED)
    assert "slash precompact" in seed_prompt.COMMAND_SEED


def test_gate_reads_setting(monkeypatch):
    monkeypatch.setattr(seed_prompt.settings, "get", lambda key: True)
    out = seed_prompt.initial_prompt(manual=["m"], seeds=["s"], commands=[], lexicon=[])
    assert out == "Glossaire : s, m."
    monkeypatch.setattr(seed_prompt.settings, "get", lambda key: False)
    assert seed_prompt.initial_prompt(manual=["m"], seeds=["s"]) == "Glossaire : m."


def test_budget_trims_auto_seeds_least_important_first():
    # ranked seeds: seed00 most important. With a small budget, the tail of the
    # seed list is dropped first; manual is always kept (2026-06-25 over-seeding
    # ablation — a stuffed prompt hallucinates).
    seeds = [f"seed{i:02d}" for i in range(80)]  # 80 * ~8 chars >> budget
    out = seed_prompt.initial_prompt(
        manual=["MyName"], seeds=seeds, commands=[], lexicon=[], bias_enabled=True
    )
    assert out is not None
    assert len(out) <= seed_prompt._PROMPT_CHAR_BUDGET
    assert out.endswith("MyName.")  # manual survived, at the tail
    assert "seed00" in out  # most-important seed kept
    assert "seed79" not in out  # least-important seed trimmed


def test_command_seed_survives_budget_trim():
    # The command seed is protected like manual: a flood of auto-seeds trims
    # away but the command words and manual stay.
    seeds = [f"seed{i:02d}" for i in range(80)]
    out = seed_prompt.initial_prompt(
        manual=["MyName"],
        seeds=seeds,
        commands=["slash"],
        lexicon=[],
        bias_enabled=True,
    )
    assert out is not None
    assert len(out) <= seed_prompt._PROMPT_CHAR_BUDGET
    assert "slash, MyName." in out  # command seed + manual both at the tail
    assert "seed79" not in out


def test_budget_never_drops_manual_even_when_oversized():
    # a manual glossary alone larger than the budget is kept in full; only
    # auto-seeds are ever trimmed.
    big_manual = [f"Term{i:02d}" for i in range(80)]
    out = seed_prompt.initial_prompt(
        manual=big_manual,
        seeds=["dropme"],
        commands=[],
        lexicon=[],
        bias_enabled=True,
    )
    assert out is not None
    assert "dropme" not in out  # the auto-seed yields first
    assert "Term00" in out and "Term79" in out  # every manual term survives


# --- curated tech lexicon (config-as-code) layering -------------------------


def test_lexicon_rides_between_seeds_and_protected_tail():
    out = seed_prompt.initial_prompt(
        manual=["MyName"],
        seeds=["seedA"],
        commands=["slash"],
        lexicon=["Algolia", "Kubernetes"],
        bias_enabled=True,
    )
    assert out == "Glossaire : seedA, Algolia, Kubernetes, slash, MyName."


def test_lexicon_gate_reads_setting(monkeypatch):
    # The artifact rides only when `tech_lexicon` is on; the terms themselves
    # come from the rendered artifact (stubbed here).
    monkeypatch.setattr(
        seed_prompt.curated_lexicon_data, "TERMS", ["Algolia", "Kubernetes"]
    )
    gates = {"dictseed_bias": True, "tech_lexicon": True}
    monkeypatch.setattr(seed_prompt.settings, "get", gates.get)
    out = seed_prompt.initial_prompt(manual=[], seeds=[], commands=[])
    assert out == "Glossaire : Algolia, Kubernetes."
    gates["tech_lexicon"] = False
    assert seed_prompt.initial_prompt(manual=[], seeds=[], commands=[]) is None


def test_lexicon_independent_of_dictseed_bias():
    # Static curated intent rides like the manual glossary: the dynamic-feed
    # gate governs the machine-mined seeds, not the vetted lexicon.
    out = seed_prompt.initial_prompt(
        manual=[], seeds=["s"], commands=[], lexicon=["Algolia"], bias_enabled=False
    )
    assert out == "Glossaire : Algolia."


def test_manual_wins_dedup_over_lexicon():
    out = seed_prompt.initial_prompt(
        manual=["Algolia"],
        seeds=[],
        commands=[],
        lexicon=["algolia", "Kubernetes"],
        bias_enabled=True,
    )
    # the lexicon dup of the manual term is dropped; manual's casing wins at tail
    assert out == "Glossaire : Kubernetes, Algolia."


def test_seeds_dedup_against_lexicon():
    # the vetted lexicon outranks the machine-mined seeds: a seed dup is dropped
    out = seed_prompt.initial_prompt(
        manual=[],
        seeds=["algolia", "seedB"],
        commands=[],
        lexicon=["Algolia"],
        bias_enabled=True,
    )
    assert out == "Glossaire : seedB, Algolia."


def test_budget_trims_seeds_before_lexicon():
    # machine-mined seeds yield first: a plentiful seed list is trimmed from its
    # tail while the vetted lexicon stays whole.
    seeds = [f"seed{i:02d}" for i in range(80)]
    out = seed_prompt.initial_prompt(
        manual=["MyName"],
        seeds=seeds,
        commands=[],
        lexicon=["Algolia"],
        bias_enabled=True,
    )
    assert out is not None
    assert len(out) <= seed_prompt._PROMPT_CHAR_BUDGET
    assert "seed79" not in out  # seed tail trimmed…
    assert "seed00" in out  # …but only as far as the budget demands
    assert "Algolia" in out  # the lexicon yielded nothing


def test_exhausted_seeds_yield_before_lexicon_tail():
    # when the seeds alone can't free enough budget, the lexicon trims from its
    # tail (lowest priority last) — and the seeds yield FIRST, even then.
    seeds = ["seedA"]
    lexicon = [f"lex{i:02d}" for i in range(80)]
    out = seed_prompt.initial_prompt(
        manual=["MyName"], seeds=seeds, commands=[], lexicon=lexicon, bias_enabled=True
    )
    assert out is not None
    assert len(out) <= seed_prompt._PROMPT_CHAR_BUDGET
    assert "seedA" not in out  # the lone seed yields before any lexicon term
    assert "lex00" in out and "lex79" not in out  # lexicon trimmed from the tail
    assert out.endswith("MyName.")


def test_lexicon_never_drops_commands_or_manual():
    # even a lexicon alone larger than the budget yields everything: the
    # protected tail (command seed + manual) is never touched.
    big_lexicon = [f"Term{i:02d}" for i in range(80)]
    out = seed_prompt.initial_prompt(
        manual=["MyName"], seeds=[], commands=["slash"], lexicon=big_lexicon
    )
    assert out is not None
    assert "slash, MyName." in out
    assert "Term79" not in out  # the lexicon tail yielded


def test_empty_lexicon_is_byte_identical():
    # a missing/empty artifact must leave the pre-lexicon contract untouched:
    # exactly the prompt the builder produced before the lexicon existed.
    out = seed_prompt.initial_prompt(
        manual=["MyName"],
        seeds=["s1", "s2"],
        commands=["slash"],
        lexicon=[],
        bias_enabled=True,
    )
    assert out == "Glossaire : s1, s2, slash, MyName."
