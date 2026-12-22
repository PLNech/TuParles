"""User settings: tiny JSON in XDG config. Hand-editable, restart-proof."""

import json
import os
from pathlib import Path

_DEFAULTS: dict[str, object] = {
    # full = whole wrapped take (grows live) | minimal = one-line discreet pill.
    # Default full: for a dictation tool, seeing your whole take is the point —
    # a long take elided to ~5 words starves you of context. Minimal stays the
    # opt-in "discreet pill".
    "view": "full",
    "languages": ["fr", "en"],  # TuParles standard: French + English
    # macOS hotkey backend: auto = NSEvent monitors (Accessibility-only)
    # falling back to pynput (Input Monitoring) when they can't arm.
    "hotkey_mac_backend": "auto",
    # language_lock (2026-11-13 flip forensics): "" = auto (detect per take,
    # sticky partials, per-segment validation). "fr" / "en" / … forces the
    # decode language for final AND partials on every engine — detection is
    # bypassed entirely, so a noisy room can never flip the take into
    # translator mode. A structural interlock, not a confidence score.
    # Honoured only when it names one of `languages` above.
    "language_lock": "",
    "input_device": None,  # mic name; None/empty = system default
    "telemetry_enabled": True,  # LOCAL usage introspection; opt-out, never leaves the box
    # PII firewall (#102) — minimize before persist / analyze. Block-tier only
    # (checksum-validated IBAN/NIR/card + known secret prefixes): ~100% precision,
    # so auto-redaction destroys ~zero false positives. Alert-tier is never
    # auto-redacted. The denylist editor + operator profiles live in #107.
    "pii_redact_history": True,  # redact block-tier spans before they hit history.db
    "pii_denylist_block": [],  # user terms always redacted from the stored record
    "pii_denylist_alert": [],  # user terms surfaced but never auto-redacted
    "pii_analytics_min_count": 1,  # k-floor for the tag cloud; raise for k-anonymity
    # Update check (#86): opt-IN — a network call to GitHub reveals you run the
    # tool, so default off (local-first). `tuparles update` always works manually.
    "update_check_enabled": False,
    # Dict-seed bias (#68): fold codebase seed terms into Whisper's initial_prompt
    # so it spells your symbols right. Advisory only (never forces a decode), so
    # default on; the conservative post-correct is a separate gated step (#69).
    "dictseed_bias": True,
    # Curated tech lexicon (config-as-code): fold the versioned lexicon of tech
    # terms (data/lexicon/tech_lexicon.json → rendered artifact, reseeded by
    # scripts/reseed_lexicon.py) into Whisper's initial_prompt, after your
    # personal vocab.txt in budget priority. Fixes the recurring proper-noun
    # mishears ('Algolier' → Algolia, 'GORUCK' → Grok). Advisory only — it
    # biases decoding, it never rewrites a landed transcript — so default on,
    # like every bias feed. A missing/empty artifact is a silent no-op.
    "tech_lexicon": True,
    # Spoken slashes (#53): every spoken "slash" → "/" (a path separator), with a
    # command ontology that canonicalises known names ("slash pré compact" →
    # "/pre-compact") and keeps the space before a prefix command mention
    # ("use slash impeccable" → "use /impeccable") instead of gluing it.
    # `slash_commands` extends that ontology with your own (a flat list of names);
    # `slash_discover_commands` (default on) also reads installed Claude Code
    # commands/skills under $CLAUDE_CONFIG_DIR (or ~/.claude) so new skills work
    # without listing them. The family toggles via settings["syntax"].
    "slash_commands": [],
    "slash_discover_commands": True,
    # Quick-chat / voice macros (#89): expand an anchored spoken trigger into a
    # canned text. Safe-on — an empty/absent phrasepack.json is a no-op, so it
    # can't fire until you write a macro. Structural match only (never fuzzy).
    "quickchat_enabled": True,
    # Personalized casing (#119/#120): re-case final text to your natural style.
    # "preserve" (default) = identity, ships dark — a wrong autocorrect is worse
    # than a visible mishear. Other styles: "lower" (lowkey all-lowercase),
    # "sentence" (Capitalize sentence starts only), "upper". The engine protects
    # URLs/identifiers/ALL-CAPS acronyms, but until smart proper-noun detection
    # (#122) lands, "lower" also lowercases names ("paris") and plural acronyms
    # ("apis") — that's the lowkey aesthetic, opt-in, not a bug.
    "casing_style": "preserve",
    # « Comment Tu Parles ? » onboarding (#80): first-launch / post-update perso
    # card. `onboarding_done` flips True once it runs; `onboarding_axes_seen`
    # records which perso axes the user has been offered, so a later release that
    # adds an axis re-surfaces only the new one. `role` (#90) is chosen here and
    # consumed by the quick-chat role packs once they exist.
    "onboarding_done": False,
    "onboarding_axes_seen": [],
    "role": "none",
    # Which screen the bubble appears on (multi-monitor). "primary" pins it to
    # the primary screen (default — deterministic, and identical to before on a
    # single monitor); "cursor" follows the screen under the mouse; "focus"
    # follows the active window's screen (X11; degrades to the cursor's screen on
    # native Wayland, where the focused window's geometry isn't queryable — never
    # a silent no-op); "all" mirrors the bubble on every monitor; any other value
    # is a QScreen.name() to pin to that monitor. Resolved fresh each take (see
    # ui.resolve_screens + BubbleGroup), so every mode — mirror included —
    # applies live, no restart.
    "bubble_screen": "primary",
    # The ribbon (#132): the "full" view grows WIDE first — it widens along the
    # bottom edge before ever adding a second line, so a long take's whole
    # overview stays visible (beginning intact) in ~76 px instead of a 300 px
    # tower planted over the code. « Largeur du bandeau »: the screen fraction
    # the ribbon may fill (0.92 default). 0 pins it to the fixed 460 px pill —
    # the total override for people who liked the small footprint. Read fresh
    # each layout pass, so a Réglages change lands on the next partial.
    "bubble_max_width": 0.92,
    # « Lignes du bandeau ». 0 (default) grows with the take, up to a third of
    # the screen, so a long phrase stays readable. 1 = a single strip, no
    # history. 2 or 3 pin the old short ribbon for people who want it small.
    "bubble_lines": 0,
    # « Taille du texte »: the live tail's point size (the compressed history
    # renders smaller). The missing accessibility knob and the HiDPI escape
    # hatch — 10.5 is the historical default. Applies live, no restart.
    "bubble_font_pt": 10.5,
    # Tray glyph animation WHILE A TAKE IS LIVE: a livelier undulation while
    # recording, a travelling pulse while decoding, at 2 Hz. At rest the glyph is
    # static whatever this says — the old 24/7 10 Hz breath was a D-Bus NewIcon
    # storm that grew gnome-shell's heap and stalled its main loop. Default on
    # (it now costs the shell a few pixmaps per take); off = a static glyph that
    # changes only with state.
    "tray_animation": True,
    # Start cue (SPEC: "feedback que la dictée a démarré"): a soft tick the
    # instant capture goes live, so you know to speak. Opt-IN — a quiet local
    # tool shouldn't beep by default; the visual cue (bubble + livelier bars +
    # engine-coloured tray) is always on.
    "start_cue_sound": False,
    # Live partials on the CPU backend (#127). qwen can't stream, so the preview
    # comes from a separate small whisper on CPU — opt-out for a low-power box,
    # and `cpu_partials_model` picks size/quality ("base" default, "tiny" lighter).
    # GPU partials are unaffected (they ride the main model). If the small model
    # can't load, the CPU bubble degrades to waveform-only.
    "cpu_partials_enabled": True,
    "cpu_partials_model": "base",
    # Opt-in until the latency and quality impact is measured on real takes.
    "incremental_mlx": False,
    # Leave the GPU alone (#137). Not a fallback — a *choice*: when someone else
    # wants the card (training a model, a game, a render), dictation should run
    # on CPU rather than compete for VRAM. Default off, because the GPU is the
    # better decode when it's free. On, the daemon never constructs the CUDA
    # engine at all — no context, no VRAM — instead of allocating and then
    # standing down. Read per take, so toggling it frees or reclaims the card
    # from the next take onward without restarting the daemon. `tuparles
    # transcribe` honours it too on `--device auto`; an explicit `--device cuda`
    # still wins, because a flag you just typed beats a preference you once set.
    "prefer_cpu": False,
    # Power-state aware (on by default): while the machine is DISCHARGING on its
    # battery, behave exactly as if prefer_cpu were ticked — no CUDA engine, CPU
    # decode, blue tray — and go back to the GPU on mains, from the next take,
    # no restart. A laptop on a customer's desk would otherwise burn the dGPU for
    # every take. The battery's own Discharging status decides, even when a weak
    # USB-C charger reports online (power.py); a desktop with no battery,
    # or a probe that can't read sysfs, keeps the GPU. prefer_cpu still wins on
    # mains; untick this to keep the GPU on battery too.
    "battery_aware": True,
    # Which whisper.cpp weight the promptable CPU rung loads for its FINAL decode
    # (#4) — distinct from cpu_partials_model (the small *preview* model). "base"
    # is the interactive default; "small"/"medium-q5" trade latency for accuracy
    # on a capable CPU host (the Pi 5 / domovoy rung). A name fetches a ggml
    # weight; an absolute path to a .bin also works. Only consulted when the
    # whisper.cpp rung is the live CPU engine; faster-whisper on GPU is untouched.
    "whispercpp_model": "small",
    # Which MLX weight the Apple Silicon GPU rung loads (darwin arm64). Same
    # family as the CUDA rung — large-v3-turbo — so a code-switched take hears
    # the same model on both boxes. A HF repo id, or an absolute path to a
    # local conversion. Only consulted when the MLX rung is live.
    "mlx_model": "mlx-community/whisper-large-v3-turbo",
    # CPU partials decode only this tail of the take (#3 follow-up). Shorter than
    # the GPU window (PARTIAL_WINDOW_S=20) on purpose: the small `base` model
    # picks ONE language per window, so a long French-dominant tail Frenchifies
    # the English you just switched into. A short window lets the *current*
    # language dominate, so the preview tracks what you're saying now. Trade-off:
    # less back-context shown + a brief lag flipping at a switch. GPU is untouched
    # (large-v3-turbo handles code-switch). Tune to taste; the captured-take
    # replay (#7) is how we settle the value on real audio.
    "cpu_partials_window_s": 6,
    # Onset context-carryover (#18): the first words of a take are the least
    # reliable (beam search has no left-context at the start — "on vient" →
    # "rien"). When a new take starts soon after the previous one landed, feed
    # that tail into the decode's initial_prompt so Whisper has the missing
    # left-context — exactly what helps a re-dictation after a delete. Advisory
    # only (never forces a decode, like dict-seed bias), so default on; GPU-only
    # in practice (qwen takes no prompt). Tune the recency window + cap.
    "context_carryover": True,
    "context_carryover_window_s": 25,
    "context_carryover_max_chars": 160,
    # How a dictated newline ("à la ligne") reaches the target (#5). A pasted
    # lone LF is SWALLOWED by submit-on-Enter inputs (Claude Code, chat apps) —
    # we said the line break, none appears. "auto" (default) pastes literal LF
    # everywhere except known GUI chat apps (which get Shift+Enter); "lf" forces
    # literal (editors/terminals/shells); "shift-enter" forces a soft newline;
    # "enter" sends Return. We can't tell a chat-TUI-in-a-terminal (Claude Code)
    # from a shell by window class — so dictating into Claude Code, set
    # "shift-enter" here. It's a setting: safe default, total override.
    "newline_mode": "auto",
    # Paste the final transcript into the focused app automatically. On (the
    # default) is the whole point of push-to-talk. Off leaves the transcript on
    # the clipboard instead and sends no keystroke, so you paste it yourself
    # (Cmd+V / Ctrl+V). The clipboard snapshot/restore below never removes the
    # dictation when this is off: the clipboard is the delivery then.
    "auto_paste": True,
    # Where a take pastes once decode runs off the capture thread (#14). With the
    # FIFO queue a take can finish decoding AFTER focus moved on (you spoke into
    # A, switched to B, A's decode lands). "origin" (default) refocuses the
    # window the take was dictated into, pastes, then returns focus to where you
    # were — so each take lands where it was spoken without stranding you.
    # "current" pastes into whatever holds focus at delivery (the pre-queue
    # behaviour). The dance only fires when focus ACTUALLY moved; a take with no
    # overlap pastes in place either way. X11 only — Wayland clients can't be
    # refocused by id. It's a setting: safe default, total override.
    "deliver_to": "origin",
    # How many takes may be decoding/queued before a new take is refused with a
    # toast (#14). The structural backstop: a wedged engine can't pile up audio
    # buffers unbounded. Five is generous for back-to-back dictation; raise it if
    # you routinely out-run the decoder.
    "queue_depth_cap": 5,
    # Show a small row of chips above the bubble, one per take still decoding in
    # the queue (#15) — so when takes overlap (#14) you can see how many are
    # still cooking and watch each flash as it lands. Cosmetic; the queue works
    # the same with them off. It's a setting: on by default, hide if you find the
    # extra motion noisy.
    "queue_chips": True,
    # One-time toast "Passé sur CPU — un peu plus lent" the first time the engine
    # falls back from GPU to CPU mid-session (#27). The bars already go green→blue,
    # but a colour shift alone can read as a bug; this names it so the change reads
    # as honest, not broken. Sticky for the session (the fallback is), shown once.
    # It's a setting: on by default, silence it if you know what blue means.
    "backend_toast": True,
    # When a take comes back empty AND its audio is digital silence (or near it),
    # say so — "Micro muet", with the fix in the journal — instead of the generic
    # "Je n'ai pas bien saisi", which reads as the user's fault. It's a setting:
    # on by default; the signal check is a numpy peak on audio we already hold.
    "mic_watch": True,
    # GPU idle unload: after this many seconds with no GPU decode, drop the CUDA
    # engine (frees VRAM + the context, so a hybrid laptop's dGPU can power down
    # under prime on-demand); the next take rebuilds it in the background while
    # you speak (warm()). 0 = keep it resident. It's a setting: 60 s by default.
    "gpu_idle_unload_s": 60,
    # Trim leading/trailing silence off a take before decode (#131). The win is
    # the CPU rungs: qwen/whisper.cpp decode every silent second (a field case —
    # a 51.2 s take → 20.8 s qwen decode, roughly half of it a forgotten-mic
    # tail), while the GPU's in-decode VAD already skips silence. silero-vad when
    # the optional `trim` group is installed, else a deterministic RMS lead/tail
    # cut, else a no-op — GPU-or-CPU by construction. Conservative: lead/tail
    # ONLY (never interior pauses), keeps 200 ms / 400 ms margins, and bails to
    # the untrimmed buffer at the first doubt (result <0.5 s, or >95% removed).
    # It's a setting: smart default on, total override.
    "trim_silence": True,
    # Quiet-take rescue second pass (2026-07-15 forensics). Failure signature:
    # spoken quietly + a loud in-band transient (the push-to-talk clack) pins
    # the peak-driven normalization gain, and the batched FINAL decode loses
    # chunks the live partials had already shown. When the final lands far
    # below the last partial (<60% of its words), re-decode a speech-compressed
    # copy (lab A/B on 3 consented takes: recall 0.58 → 0.98) and keep the
    # richer result. Fires rarely, costs one extra decode only then, and never
    # makes a take worse. It's a setting: smart default on, total override.
    "quiet_rescue": True,
    # Transient-proof level conditioning at the decode seam (prepare_pcm).
    # Peak normalization is blind to a loud in-band transient — the
    # push-to-talk clack pins the gain and quiet speech stays ~40 dB down
    # (the 2026-07-15 quiet-take collapse). On, the shared seam swaps in the
    # frame-wise compressor (compress_speech's core) for every decode —
    # partials and finals alike. Adopted default ON per the 2026-07-15 A/B:
    # n=61 healthy consented takes non-inferior (keep median 1.000, p10 0.93;
    # word counts unchanged), 6/6 degraded cases equal-or-better (worst case
    # 0.16 → 0.96), code-switch eval 22/72 passed on both sides with one case
    # swapping each way (boundary jitter, no direction). It's a setting:
    # smart default on, total override.
    "speech_leveler": True,
    # Far-field gain stage (#51): one conservative linear lift for quiet room /
    # laptop-array mics (~-48 dBFS RMS), applied first at the decode seam. It
    # measures level and signal-to-noise, it does NOT tell speech from other
    # sustained sound (a drifting fan, typing can be lifted), and it has not
    # been validated on real room recordings (#53). Default OFF, opt in from
    # Réglages; normal near-field audio comes out byte-identical either way.
    "far_field_gain": False,
    # Preserve and restore the user's clipboard around a take (#28). TuParles
    # pastes via the clipboard, which clobbers whatever you had copied. With this
    # on, we snapshot the clipboard before delivery and put it back after the paste
    # settles — your copy buffer survives a dictation. The tradeoff: the dictated
    # text is no longer left on the clipboard for a manual re-paste (and an app
    # that reads the clipboard unusually late could, rarely, paste the restored
    # value). Default OFF — the safe choice keeps the current re-paste behaviour
    # and never risks the core paste. It's a setting: opt in if you copy-paste
    # heavily between takes.
    "clipboard_restore": False,
    # Dev raw-audio capture (#8): write every take's UNREDACTED audio to disk
    # (takes/<id>.wav) so a fix can be replayed across engines/seeds — forensics
    # as infra. This is your literal voice on disk, not the PII-stripped
    # transcript, so it is OFF by default and, while armed, the tray shows a
    # steady red dot so it never runs silently. The TUPARLES_DEV env var
    # overrides this (set = wins). Local-only, self-pruning by byte budget.
    "dev_recording": False,
    # Turn-seam gap for offline `transcribe`. A long silence in a meeting
    # is a turn boundary far more often than an intra-sentence breath: unbroken
    # spoken sentences rarely pause more than ~1 s, while a speaker handing the
    # floor to another leaves a clearly longer beat. So a gap above this many
    # seconds — between two decoded words, or across a segment boundary — splits
    # the fused block and marks the seam with a visible "— " (language-neutral,
    # reads naturally in FR). This is the cheap structural fix for the real harm
    # in a real-meeting QA pass (2026-07-08, local report): three speakers' turns
    # fused into one unlabelled paragraph, and a downstream reader mis-attributed
    # a quote. It is NOT diarization (no speaker identity) — just a boundary a
    # reader can see. 1.2 s is a conservative default (bias toward NOT
    # over-splitting a natural pause); 0 disables entirely. Offline batch path
    # only — the live dictation daemon is untouched. It's a setting: smart
    # default on, total override via `--turn-gap`.
    "turn_gap_s": 1.2,
    # JSON sidecar for offline `transcribe` (#31 cheap-tier QC). Alongside the
    # human `<name>-transcript.txt`, write a machine-readable
    # `<name>-transcript.json` (schema_version 1) carrying what the txt throws
    # away: per-word probabilities, per-segment QC (avg_logprob, no_speech_prob,
    # compression_ratio), a computed words_per_s + a low_confidence flag, and the
    # turn-seam boundaries — at the SAME block granularity as the txt, so the two
    # files tell one story. It invents nothing (null where the decode was
    # silent) and reserves a `speakers` placeholder for future diarization. Cheap
    # to produce (no extra decode — just what the engine already returned) and
    # useful for grep/jq, downstream tooling, or a later QA review, so default
    # on; a reader who only wants the txt turns it off. It's a setting: smart
    # default on, total override via `--no-json`. Offline batch path only — the
    # live dictation daemon is untouched.
    "transcribe_json": True,
    # Silence gate for offline `transcribe` (#54). Whisper fed a near-silent
    # file can invent a language and loop one phrase for 30 s. Before decoding,
    # a file is skipped (empty transcript, « Aucune parole détectée », the
    # reason + levels in the sidecar) only when BOTH say nothing: the decoder's
    # own VAD finds no speech span, AND fewer than 160 ms of frames sit 6 dB
    # over the noise floor. Either clause alone means decode. On the file path
    # the VAD is the one the decoder runs, on the same prepared audio, so a
    # gated file is one the decoder would have returned empty anyway: the gate
    # only makes "nothing here" explicit and skips the model. It can only ever
    # turn a no-speech file into an empty result, so default on; `--no-silence-gate`
    # bypasses it per run. Offline batch path only — the daemon is untouched.
    "silence_gate": True,
    # Loop guard for offline `transcribe` (#54): a phrase repeated verbatim 8+
    # times in a row over 16+ words (so "the" x16, "Thank you." x8, a longer
    # phrase x8) keeps ONE copy, with a visible `[…×N]` at the cut in the txt
    # and `repetition` + top-level `truncated_repetition` in the sidecar.
    # Emphasis repeats stay untouched (a phrase x4, a PIN "one two" x6,
    # "zero" x12); the real hallucination loops run to dozens of copies.
    # Default on; off (or `--no-repetition-guard`) keeps the raw decode.
    # Offline batch path only.
    "repetition_guard": True,
    # Le Carnet: TuParles' durable notepad — framed by the bubble, but it stays.
    # Each carnet is a plain Markdown file in `notebook_dir` ("" = the default
    # under the XDG data home, never a Logseq vault). The glass background is
    # `carnet_opacity` (0.75–1.0; body text stays fully opaque), the window is
    # always-on-top by default, and its last geometry is remembered as
    # {"x","y","w","h"}. `carnet_visible` restores an open Carnet at launch and
    # is what Esc (bury, autosaved) flips back to False.
    "notebook_dir": "",
    "carnet_opacity": 0.93,
    "carnet_always_on_top": True,
    "carnet_geometry": None,
    "carnet_visible": False,
}


def config_dir() -> Path:
    # The injectable seam (core-extraction step 2): a frontend that doesn't live
    # under XDG — Android (Chaquopy surfaces getFilesDir()), a server container,
    # a test — points TUPARLES_CONFIG_DIR straight at its config dir. Unset =
    # the unchanged desktop behaviour ($XDG_CONFIG_HOME/tuparles, else ~/.config).
    # Shared by every per-user file (settings.json, vocab) so they can never land
    # in two different places.
    override = os.environ.get("TUPARLES_CONFIG_DIR")
    if override:
        return Path(override)
    base = Path(os.environ.get("XDG_CONFIG_HOME", Path.home() / ".config"))
    return base / "tuparles"


def _path() -> Path:
    return config_dir() / "settings.json"


def get(key: str):
    try:
        data = json.loads(_path().read_text(encoding="utf-8"))
    except (OSError, ValueError):
        data = {}
    return data.get(key, _DEFAULTS.get(key))


def put(key: str, value) -> None:
    path = _path()
    path.parent.mkdir(parents=True, exist_ok=True)
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        data = {}
    data[key] = value
    path.write_text(json.dumps(data, indent=2) + "\n", encoding="utf-8")
