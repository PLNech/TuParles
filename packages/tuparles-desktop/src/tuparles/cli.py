"""Entry point: `tuparles` runs the daemon, `tuparles history` searches it."""

import argparse
from pathlib import Path


def main() -> None:
    # First breath: a GUI/launchd launch carries no LANG/LC_CTYPE, and children
    # that convert text (pbcopy above all) then fall back to Mac Roman. Install
    # a UTF-8 locale in the process env before anything spawns — see
    # locale_env.py for the mojibake this prevents.
    from tuparles import locale_env

    locale_env.ensure_process_locale()

    parser = argparse.ArgumentParser(
        prog="tuparles",
        description="Local push-to-talk dictation. No subcommand: start the daemon.",
    )
    sub = parser.add_subparsers(dest="cmd")
    doc = sub.add_parser(
        "doctor",
        help="Verify the install: bundle, boot paths, grants, login item, logs, mic",
    )
    doc.add_argument(
        "--listen",
        action="store_true",
        help="also open the mic for 1.5 s and check a real signal arrives",
    )
    hist = sub.add_parser("history", help="List or search past dictations")
    hist.add_argument("query", nargs="?", default="", help="substring to search")
    hist.add_argument("-n", type=int, default=20, help="max results")
    sub.add_parser("stats", help="Local dictation telemetry")
    voc = sub.add_parser(
        "vocab", help="Personal glossary: list, suggest from history, review, add"
    )
    voc.add_argument(
        "action",
        nargs="?",
        default="list",
        choices=["list", "suggest", "review", "add"],
    )
    voc.add_argument("words", nargs="*", help="words to add (action: add)")
    voc.add_argument(
        "--min-count", type=int, default=2, help="suggest words seen ≥ N times"
    )
    cor = sub.add_parser(
        "corpus",
        help="Vocabulary corpus from your own folders — encrypted at rest",
    )
    cor.add_argument(
        "action",
        nargs="?",
        default="stats",
        choices=["scan", "stats", "terms", "search", "exclude", "exclusions", "path"],
    )
    cor.add_argument("args_", nargs="*", help="folders / query / patterns by action")
    cor.add_argument("-n", type=int, default=10, help="max results (terms, search)")
    cor.add_argument(
        "--exclude",
        action="append",
        default=[],
        metavar="PATTERN",
        help="scan: path pattern to keep out (fnmatch; repeatable, persisted)",
    )
    cor.add_argument(
        "--ext",
        default="",
        help="scan: comma-separated extensions (default: txt,md,rst,py,json)",
    )
    rep = sub.add_parser(
        "report", help="Open a prefilled GitHub bug report (no account data sent)"
    )
    rep.add_argument("title", nargs="*", help="short summary of the issue")
    rep.add_argument("--no-open", action="store_true", help="just print the URL")
    sub.add_parser(
        "diag", help="Print this box's capability report (paste into a bug report)"
    )
    svc = sub.add_parser(
        "service",
        help="Background service (systemd user unit): install, uninstall, status, logs",
    )
    svc.add_argument("action", choices=["install", "uninstall", "status", "logs"])
    svc.add_argument(
        "--enable",
        action="store_true",
        help="install: also start it with every graphical session from now on",
    )
    svc.add_argument(
        "--now", action="store_true", help="install: enable and start it right away"
    )
    svc.add_argument(
        "--exec",
        dest="exec_path",
        metavar="PATH",
        help="launcher to run (default: this venv's bin/tuparles)",
    )
    sub.add_parser("update", help="Check GitHub for a newer release (no token)")
    sub.add_parser("whatsnew", help="Show the latest changelog section")
    cs = sub.add_parser(
        "cheatsheet", help="Searchable list of voice commands & syntax phrases"
    )
    cs.add_argument(
        "query", nargs="?", default="", help="filter (accent/case-insensitive)"
    )
    onb = sub.add_parser(
        "onboarding", help="« Comment tu parles ? » — personnaliser (vue texte)"
    )
    onb.add_argument(
        "--replay", action="store_true", help="rejouer même si déjà configuré"
    )
    tr = sub.add_parser(
        "transcribe",
        help="Transcrire des fichiers audio/vidéo → <nom>-transcript.txt",
    )
    tr.add_argument("files", nargs="+", help="fichier(s) audio/vidéo (m4a, wav, mp3…)")
    tr.add_argument(
        "--force", action="store_true", help="écraser un transcript existant"
    )
    tr.add_argument(
        "--device",
        choices=["auto", "cuda", "cpu", "mlx"],
        default="auto",
        help="silicium à utiliser (défaut : auto — GPU si dispo, sinon CPU)",
    )
    tr.add_argument("--model", help="forcer un modèle Whisper (ex. small, medium)")
    tr.add_argument(
        "--turn-gap",
        type=float,
        default=None,
        metavar="SECONDES",
        help="silence (s) marquant un changement de tour « — » "
        "(défaut : réglage turn_gap_s, 1.2 ; 0 = désactivé)",
    )
    tr.add_argument(
        "--no-json",
        action="store_true",
        help="ne pas écrire le sidecar JSON <nom>-transcript.json "
        "(défaut : réglage transcribe_json, activé)",
    )
    tr.add_argument(
        "--no-silence-gate",
        action="store_true",
        help="décoder même un fichier sans parole détectée "
        "(défaut : réglage silence_gate, activé)",
    )
    tr.add_argument(
        "--no-repetition-guard",
        action="store_true",
        help="garder une boucle de répétition telle que décodée "
        "(défaut : réglage repetition_guard, activé)",
    )
    tr.add_argument(
        "--stdout", action="store_true", help="afficher aussi le transcript"
    )
    args = parser.parse_args()

    if args.cmd == "history":
        from tuparles.history import recent, search

        rows = search(args.query, args.n) if args.query else recent(args.n)
        for ts, text in rows:
            print(f"[{ts}] {text}")
    elif args.cmd == "stats":
        _print_stats()
    elif args.cmd == "vocab":
        _vocab(args)
    elif args.cmd == "corpus":
        _corpus(args)
    elif args.cmd == "report":
        _report(args)
    elif args.cmd == "diag":
        _diag()
    elif args.cmd == "doctor":
        from tuparles.doctor import run_doctor

        raise SystemExit(run_doctor(listen=args.listen))
    elif args.cmd == "service":
        raise SystemExit(_service(args))
    elif args.cmd == "update":
        _update()
    elif args.cmd == "whatsnew":
        _whatsnew()
    elif args.cmd == "cheatsheet":
        _cheatsheet(args)
    elif args.cmd == "onboarding":
        _onboarding(args)
    elif args.cmd == "transcribe":
        _transcribe(args)
    else:
        from tuparles.daemon import run

        run()


def _vocab(args) -> None:
    from tuparles import vocab
    from tuparles.config import VOCAB_FILE
    from tuparles.history import recent

    # The desktop tool keeps its historical repo-root vocab.txt: core vocab now
    # defaults to the config dir (portable), so the desktop path is passed in.
    if args.action == "add":
        added = vocab.add(args.words, VOCAB_FILE)
        print(f"Ajouté : {', '.join(added)}" if added else "Rien de nouveau.")
        return
    if args.action == "list":
        words = vocab.load(VOCAB_FILE)
        print(
            "\n".join(words) if words else "Glossaire vide — `tuparles vocab suggest`."
        )
        return

    # suggest / review share the mining pass over the whole local history.
    texts = [text for _ts, text in recent(1000)]
    existing = set(vocab.load(VOCAB_FILE))
    found = vocab.suggest(texts, existing, min_count=args.min_count)
    if not found:
        print("Aucun candidat — dicte encore un peu, le glossaire viendra.")
        return
    if args.action == "suggest":
        for word, n in found:
            print(f"{n:>4}×  {word}")
        print(f"\n{len(found)} candidats — `tuparles vocab review` pour trier.")
        return

    accepted: list[str] = []
    print(f"{len(found)} candidats. [o]ui / [N]on / [q]uitter")
    for word, n in found:
        try:
            answer = input(f"  {word}  (vu {n}×)  ? ").strip().lower()
        except (EOFError, KeyboardInterrupt):
            print()
            break
        if answer == "q":
            break
        if answer in ("o", "y", "oui", "yes"):
            accepted.append(word)
    if accepted:
        vocab.add(accepted, VOCAB_FILE)
        print(f"Ajouté : {', '.join(accepted)} — actif dès la prochaine dictée.")
    else:
        print("Rien ajouté.")


def _corpus(args) -> None:
    """`tuparles corpus` — the encrypted vocabulary store over the user's own
    folders. Local, keychain-keyed, incremental by content hash."""
    from tuparles import corpus
    from tuparles.history import db_path

    store_path = db_path().parent / "corpus.db"
    if args.action == "path":
        print(store_path)
        return

    try:
        with corpus.CorpusStore.open(store_path) as store:
            if args.action == "scan":
                folders = args.args_
                if not folders:
                    raise SystemExit(
                        "usage: tuparles corpus scan DOSSIER… [--exclude MOTIF] [--ext txt,md]"
                    )
                exts = (
                    {e if e.startswith(".") else f".{e}" for e in args.ext.split(",")}
                    if args.ext
                    else None
                )
                stats = store.scan(folders, exclude=args.exclude, extensions=exts)
                print(
                    f"{stats.seen} vus · {stats.updated} indexés · "
                    f"{stats.unchanged} inchangés · {stats.skipped} ignorés · "
                    f"{stats.excluded} exclus"
                )
            elif args.action == "stats":
                s = store.stats()
                enc = "chiffré" if s["encrypted"] else "⚠ EN CLAIR (tests)"
                print(
                    f"{s['documents']} documents · {s['chunks']} chunks · "
                    f"{s['terms']} termes · {s['tokens']} tokens · {enc}"
                )
                raw_folders = s.get("source_folders")
                folders = (
                    [str(f) for f in raw_folders]
                    if isinstance(raw_folders, list)
                    else []
                )
                if folders:
                    print("dossiers : " + ", ".join(folders))
            elif args.action == "terms":
                for term, df, tf in store.terms()[: args.n]:
                    print(f"{tf:>6}×  ({df:>4} docs)  {term}")
                if not store.terms():
                    print("Corpus vide — `tuparles corpus scan DOSSIER` d'abord.")
            elif args.action == "search":
                query = " ".join(args.args_)
                found = store.search(query, top_n=args.n)
                if not found:
                    print(f"Aucun terme pour « {query} ».")
                    return
                for term, score in found:
                    print(f"{score:8.2f}  {term}")
            elif args.action == "exclude":
                if not args.args_:
                    raise SystemExit("usage: tuparles corpus exclude MOTIF…")
                store.add_exclusions(args.args_)
                print(f"Exclusions enregistrées : {', '.join(args.args_)}")
            elif args.action == "exclusions":
                pats = store.exclusions()
                print("\n".join(pats) if pats else "Aucune exclusion.")
    except corpus.CorpusError as e:
        raise SystemExit(str(e)) from e


def _diag() -> None:
    """Print the cross-env capability report + environment block — the exact
    thing a paste/focus bug report needs (#29). Copy-paste it into an issue, or
    use `tuparles report` to open a prefilled one."""
    from tuparles import capability
    from tuparles.bugreport import environment_block

    print(capability.probe().report(verbose=True))
    print()
    print(environment_block())


def _service(args) -> int:
    """The systemd user unit (#48). Install-only unless --enable / --now."""
    from tuparles import service

    if args.action == "install":
        return service.install(
            enable=args.enable, now=args.now, exec_path=args.exec_path
        )
    if args.action == "uninstall":
        return service.uninstall(exec_path=args.exec_path)
    if args.action == "status":
        return service.status()
    return service.logs()


def _report(args) -> None:
    from tuparles.bugreport import issue_url

    title = " ".join(args.title).strip() or "Bug : "
    url = issue_url(title)
    print("Signaler un bug (le rapport s'ouvre dans ton navigateur, pré-rempli) :")
    print(url)
    if not args.no_open:
        import webbrowser

        webbrowser.open(url)


def _cheatsheet(args) -> None:
    from tuparles import cheatsheet

    print(cheatsheet.as_text(args.query))


def _onboarding(args) -> None:
    """The no-Qt view of « Comment tu parles ? » (#80).

    The graceful-degradation half of the onboarding pair: the same core the Qt
    carousel rides, rendered as a numbered terminal walkthrough so it works
    headless / on a minimal install. Each axis lists its choices with the *real*
    live preview beside them (so the terminal can't promise a style the engine
    wouldn't produce). Entrée = leave the setting untouched; q = stop and keep
    the rest as they are.
    """
    from tuparles import onboarding

    axes = onboarding.axes(force=args.replay)
    if not axes:
        print("Déjà configuré — `tuparles onboarding --replay` pour rejouer.")
        return

    print(
        "« Comment tu parles ? » — quelques réglages, modifiables après dans Réglages."
    )
    print("Entrée = ne rien changer · q = garder le reste tel quel.\n")
    chosen: dict[str, str] = {}
    for axis in axes:
        print(f"{axis.title} — {axis.question}")
        for i, choice in enumerate(axis.choices, 1):
            mark = "  (défaut)" if choice.value == axis.default else ""
            sample = onboarding.preview(axis.key, choice.value)
            print(f"  {i}. {choice.label:<14} {sample}{mark}")
        try:
            answer = input(f"  choix [1-{len(axis.choices)}] ? ").strip().lower()
        except (EOFError, KeyboardInterrupt):
            print()
            break
        if answer == "q":
            break
        if not answer:
            continue  # blank = leave this axis untouched
        if answer.isdigit() and 1 <= int(answer) <= len(axis.choices):
            chosen[axis.key] = axis.choices[int(answer) - 1].value
        else:
            print("  (choix ignoré — inchangé)")
        print()

    onboarding.apply_choices(chosen)
    print("C'est noté. `tuparles onboarding --replay` pour recommencer.")


def _transcribe(args) -> None:
    """Offline file transcription (#…): each FILE → a sibling
    `<stem>-transcript.txt` of `[mm:ss] text` lines and (default on, `--no-json`
    to skip) a `<stem>-transcript.json` schema-v1 sidecar carrying the QC/word
    detail the txt drops. Never overwrites an existing sidecar without `--force`,
    and writes to NEW paths (never the input). Progress + model chatter go to
    stderr so `--stdout` stays clean.

    Near-silence (#54): each file first meets the silence gate (setting
    `silence_gate`, `--no-silence-gate` to bypass). A gated file is never
    decoded — the model is only loaded for the first file that needs it — and
    still gets both sidecars, saying « aucune parole détectée » and why. After
    a decode, the loop guard (setting `repetition_guard`, `--no-repetition-guard`
    to bypass) cuts a looped phrase to one copy and says so."""
    import json
    import sys
    from datetime import date

    from tuparles import filetranscribe as ft
    from tuparles import settings
    from tuparles.config import SAMPLE_RATE

    format_ts = ft.format_ts
    want_json = bool(settings.get("transcribe_json")) and not args.no_json
    gate_on = bool(settings.get("silence_gate")) and not args.no_silence_gate
    guard_on = bool(settings.get("repetition_guard")) and not args.no_repetition_guard

    paths = [Path(p) for p in args.files]
    missing = [p for p in paths if not p.exists()]
    for p in missing:
        print(f"Introuvable : {p}", file=sys.stderr)
    if missing:
        return

    # Refuse to clobber a sidecar we didn't just make (implicit destruction is
    # still destruction). --force opts in per run. Each output is gated on its
    # own: if only the .txt exists we still write a missing .json (and vice
    # versa), so a file is decoded whenever any of its sidecars needs writing.
    def _wanted(out: Path) -> bool:
        if out.exists() and not args.force:
            print(f"Existe déjà (--force pour écraser) : {out}", file=sys.stderr)
            return False
        return True

    todo: list[tuple[Path, Path | None, Path | None]] = []
    for p in paths:
        txt_target = p.with_name(f"{p.stem}-transcript.txt")
        json_target = p.with_name(f"{p.stem}-transcript.json")
        do_txt = txt_target if _wanted(txt_target) else None
        do_json = (json_target if _wanted(json_target) else None) if want_json else None
        if do_txt or do_json:
            todo.append((p, do_txt, do_json))
    if not todo:
        return

    tr = None  # loaded on the first file that needs a decode, never for a gated one

    for p, txt_out, json_out in todo:
        print(f"Décodage audio : {p.name}", file=sys.stderr)
        pcm = ft.decode_to_pcm(p)
        total = len(pcm) / SAMPLE_RATE

        verdict = ft.check_silence(pcm) if gate_on else None
        segments: list[ft.Segment] = []
        info: object = None
        no_speech: dict | None = None
        model_name: str | None = None
        device: str | None = None
        if verdict is not None and verdict.gated:
            # Record the miss harder than a success: reason + levels, visibly.
            print(
                f"  porte de silence : {verdict.reason} (détecteur {verdict.detector}, "
                f"plancher {verdict.floor_dbfs} dBFS, niveau {verdict.level_dbfs} dBFS, "
                f"crête {verdict.peak_dbfs} dBFS, {verdict.active_s:.2f} s actives) "
                "— non décodé (--no-silence-gate pour forcer)",
                file=sys.stderr,
            )
            no_speech = {**verdict.as_dict(), "reason": "silence_gate"}
        else:
            if tr is None:
                print("Chargement du modèle…", file=sys.stderr)
                tr = ft.FileTranscriber(device=args.device, model=args.model)
                print(f"Modèle : {tr.model_name} ({tr.device})", file=sys.stderr)

            def progress(
                end_s: float, _total: float = total, _name: str = p.name
            ) -> None:
                pct = min(100, int(100 * end_s / _total)) if _total else 0
                print(f"\r  {_name} : {pct:3d}%", end="", file=sys.stderr, flush=True)

            segments, info = tr.transcribe(pcm, progress=progress)
            print("", file=sys.stderr)
            if guard_on:
                segments = ft.guard_repetition(segments)
            if not segments:
                no_speech = {"reason": "decoder_empty"}
            model_name, device = tr.model_name, tr.device
        loops = [(s.start, s.repetition) for s in segments if s.repetition]
        for start, (phrase, copies) in loops:
            print(
                f"  boucle de répétition coupée à [{format_ts(start)}] : "
                f"« {phrase[:60]} » ×{copies} → une copie gardée "
                "(--no-repetition-guard pour tout garder)",
                file=sys.stderr,
            )
        today = date.today().isoformat()
        written: list[Path] = []
        text = ft.render_transcript(
            segments,
            source=p.name,
            model=model_name or "sans décodage",
            device=device or "porte de silence",
            duration=total,
            date=today,
            turn_gap=args.turn_gap,  # None → the turn_gap_s setting (1.2 default)
            note=ft.NO_SPEECH_NOTE if no_speech else None,
        )
        if txt_out is not None:
            txt_out.write_text(text, encoding="utf-8")
            written.append(txt_out)
        if json_out is not None:
            data = ft.render_json(
                segments,
                source=p.name,
                model=model_name,
                device=device,
                duration=total,
                date=today,
                language=getattr(info, "language", None),
                turn_gap=args.turn_gap,
                language_probability=getattr(info, "language_probability", None),
                no_speech=no_speech,
            )
            json_out.write_text(
                json.dumps(data, ensure_ascii=False, indent=2) + "\n",
                encoding="utf-8",
            )
            written.append(json_out)
        summary = " + ".join(str(w) for w in written)
        if no_speech:
            detail = "Aucune parole détectée"
        else:
            detail = f"{len(segments)} segments"
            if loops:
                detail += f" · {len(loops)} boucle(s) coupée(s)"
        print(f"✓ {summary}  ({detail} · {format_ts(total)})")
        if args.stdout:
            print(text)


def _whatsnew() -> None:
    from tuparles import whatsnew

    text = whatsnew._changelog_text()
    section = whatsnew.latest_section(text) if text else None
    print(section or "Pas de notes de version trouvées.")
    whatsnew.mark_seen()  # seeing it manually counts as seen


def _update() -> None:
    from tuparles.update_check import check

    info = check()
    if info is None:
        print("Impossible de vérifier les mises à jour (hors-ligne ?).")
        return
    if info.available:
        print(f"Nouvelle version : {info.latest} (tu as {info.current})")
        print(info.url)
    else:
        print(f"À jour : {info.current} est la dernière version.")


def _print_stats() -> None:
    from tuparles.history import summarize
    from tuparles.languages import LANGUAGES

    s = summarize()
    if not s["takes"]:
        print("Aucune dictée enregistrée — parle d'abord, compte ensuite.")
        return
    print(f"Dictées      {s['takes']}  (depuis {s['since'][:10]})")
    print(f"Audio        {s['audio_min']:.1f} min")
    print(f"Mots         {s['words']}  ({s['chars']} caractères)")
    if s["avg_wpm"]:
        print(f"Débit        {s['avg_wpm']:.0f} mots/min en moyenne")
    if s["decode_x_realtime"]:
        print(f"Décodage     {s['decode_x_realtime']:.0f}x temps réel")
    if s["langs"]:
        mix = ", ".join(f"{LANGUAGES.get(code, code)} ×{n}" for code, n in s["langs"])
        print(f"Langues      {mix}")


if __name__ == "__main__":
    main()
