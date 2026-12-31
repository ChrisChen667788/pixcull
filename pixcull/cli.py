import os
import sqlite3
import sys
from pathlib import Path
from typing import Optional

import typer
from rich.console import Console
from rich.markup import escape
from rich.table import Table

app = typer.Typer(help="PixCull — AI photo culling & scoring", no_args_is_help=True)


# v3.55 — `pixcull --version`.
#
# The package has carried a version since v0.1 and there was no way to
# ask it for one. That went unnoticed for as long as it did because the
# number itself had stopped moving: v3.54 found pyproject frozen at
# 2.75.0 while seventy-eight iterations shipped. Bumping it and leaving
# no way to read it back would have been half a fix — the first thing
# anyone does with a bug report is ask which version produced it.
def _version_callback(value: bool) -> None:
    if value:
        from pixcull import __version__
        typer.echo(f"pixcull {__version__}")
        raise typer.Exit()


@app.callback()
def _main(
    version: bool = typer.Option(
        False, "--version", "-V", callback=_version_callback,
        is_eager=True, help="Print the version and exit."),
) -> None:
    """PixCull — AI photo culling & scoring."""
console = Console()


@app.command()
def scan(
    folder: Path = typer.Argument(..., exists=True, file_okay=False, help="Folder to scan recursively"),
) -> None:
    """List all supported images in a folder (dry run, no analysis)."""
    from pixcull.io.loader import list_images

    paths = list_images(folder)
    table = Table(title=f"Found {len(paths)} images under {folder}")
    table.add_column("#", justify="right", style="dim")
    table.add_column("Path")
    for i, p in enumerate(paths[:50], start=1):
        table.add_row(str(i), str(p.relative_to(folder)))
    if len(paths) > 50:
        table.caption = f"… and {len(paths) - 50} more"
    console.print(table)


@app.command()
def run(
    folder: Path = typer.Argument(..., exists=True, file_okay=False, help="Input folder"),
    output: Path = typer.Option(Path("./output"), "--output", "-o", help="Output folder"),
    scene: Optional[str] = typer.Option(
        None, "--scene", help="Force scene (portrait/wildlife/event/stilllife/landscape/street)"
    ),
    strictness: str = typer.Option("standard", "--strictness", help="strict | standard | lenient"),
    keep_n: Optional[int] = typer.Option(
        None, "--keep-n",
        help="v3.19 — deliver exactly N selects. Ranks the shoot and keeps "
             "the top N regardless of where the threshold fell; frames tied "
             "at the boundary are all kept, so the result can exceed N. "
             "score_final is never rewritten, and the two "
             "target_count_* columns record every decision this changed. "
             "A target-count keep is not the same claim as a threshold keep.",
    ),
    rescorer_mode: Optional[str] = typer.Option(
        None, "--rescorer-mode",
        help="V1.2 learned-head mode: off | shadow | adjudicate. "
             "Overrides config.rescorer.mode. Default (unset) uses the YAML "
             "config value, which ships as 'off'. 'shadow' scores every row "
             "and records the prediction without changing decisions — safe to "
             "leave on. 'adjudicate' lets the rescorer flip rule-maybe rows "
             "to keep (or cull) when confident; only flip this on when "
             "scripts/check_v1_2_trigger.py reports STATUS: READY."
    ),
    rescorer_path: Optional[str] = typer.Option(
        None, "--rescorer-path",
        help="Path to a rescorer joblib. Overrides config.rescorer.model_path. "
             "Default (unset) uses models/rescorer_v1.joblib."
    ),
    vlm_mode: Optional[str] = typer.Option(
        # v3.69 — reachable from the environment as well as the command
        # line. It was a flag only, while PIXCULL_VLM_MODEL,
        # PIXCULL_VLM_API_KEY and PIXCULL_VLM_WORKERS all existed, so
        # PIXCULL_VLM_MODE was both the obvious guess and one character
        # from a real name — and setting it did nothing, silently, on
        # the one setting that decides whether photographs are uploaded.
        None, "--vlm-mode", envvar="PIXCULL_VLM_MODE",
        help="Vision judge that actually looks at the pixels. "
             "'minimax' (MiniMax M3, cloud — needs MINIMAX_API_KEY) | "
             "'local' (Qwen3-VL via MLX, on-device) | 'off'. "
             "Default (unset): 'minimax' when a MiniMax key is present, "
             "else 'off'. Photos ARE uploaded in cloud modes. "
             "Also read from PIXCULL_VLM_MODE."
    ),
    vlm_authority: str = typer.Option(
        "primary", "--vlm-authority",
        help="How much the vision judge may change. 'primary' (default) — "
             "it may overrule either way | 'rescue' — only a hard cull | "
             "'off' — it scores and explains, decisions stay with the rule "
             "stack. On 394 blind frames the rule stack destroys 126 of 366 "
             "keepers; primary destroys 15, finds one fewer cull, and asks "
             "for 195 second looks."),
    meta_mode: Optional[str] = typer.Option(
        None, "--meta-mode",
        help="Text LLM that consolidates every signal into one calibrated "
             "verdict: 'deepseek' | 'off'. Sends metrics, never images."
    ),
) -> None:
    """Run full culling + scoring pipeline on a folder."""
    from pixcull.pipeline.orchestrator import NoAnalyzableImages, run_pipeline

    # v3.69 — before anything is decided, say which PIXCULL_* names in
    # this environment PixCull does not read. A misspelt setting used to
    # be indistinguishable from a setting that had been applied.
    from pixcull.env_registry import warn_about_unknown_variables
    warn_about_unknown_variables()

    # v2.48 — the run command had no --vlm-mode at all, so the vision
    # judge was unreachable for anyone using the CLI: run_pipeline
    # defaults vlm_mode="off" and nothing here ever overrode it. The
    # backend could be perfectly configured and still never run.
    if vlm_mode is None:
        from pixcull.scoring.m3 import api_key_from_env
        vlm_mode = "minimax" if api_key_from_env() else "off"

    # v2.50 — the consent gate. Auto-enabling an upload because a key
    # happens to be present would be exactly the trick this is here to
    # prevent, so ask once, record it, and make declining a first-class
    # outcome rather than an error.
    if vlm_mode not in ("off", "local") and not vlm_mode.startswith("local"):
        from pixcull.scoring.m3 import (CONSENT_NOTICE, consent_answered,
                                        decline_consent, grant_consent,
                                        has_consent)
        if not consent_answered():
            console.print(CONSENT_NOTICE)
            if not sys.stdin.isatty():
                console.print(
                    "[yellow]No consent on file and nothing to ask.[/yellow] "
                    "Run `pixcull m3 consent --grant` once, or pass "
                    "`--vlm-mode off`. Continuing on-device.")
                vlm_mode = "off"
            elif typer.confirm("Upload photos to MiniMax for judging?",
                               default=False):
                grant_consent()
                console.print("[dim]Recorded. "
                              "`pixcull m3 consent --revoke` undoes it.[/dim]")
            else:
                # v3.75 — write it down. This sentence promises the answer
                # persists, and until now nothing recorded it.
                decline_consent()
                console.print("[green]Staying on-device[/green] for this and "
                              "every future run until you say otherwise. "
                              "[dim]`pixcull m3 consent --grant` changes "
                              "it.[/dim]")
                vlm_mode = "off"
        if not has_consent():
            # Answered, and the answer was no.
            vlm_mode = "off"
        if vlm_mode != "off":
            console.print("[dim]Judging with MiniMax M3 — photos are "
                          "uploaded. `--vlm-mode off` keeps a run local.[/dim]")
    # v2.58 — a judge that runs with no authority is a paid no-op unless
    # you know that is what you asked for. It still earns its keep (the
    # verdict and its reasoning show up in the report), but "I turned the
    # model on and nothing changed" must not be something a user has to
    # work out for themselves.
    if vlm_mode != "off" and vlm_authority == "off":
        console.print(
            "[yellow]Advisory only[/yellow] — the judge will score and "
            "explain, but decisions stay with the rule stack. "
            "`--vlm-authority rescue` lets it overturn a hard cull.")

    try:
        run_pipeline(
            folder, output,
            vlm_authority=vlm_authority,
            scene_override=scene,
            strictness=strictness,
            rescorer_mode=rescorer_mode,
            rescorer_path=rescorer_path,
            keep_n=keep_n,
            vlm_mode=vlm_mode,
            meta_mode=meta_mode or "off",
            fail_on_empty=True,
        )
    except NoAnalyzableImages as exc:
        console.print(str(exc), markup=False)
        raise typer.Exit(code=1) from exc


@app.command()
def export(
    run_dir: Path = typer.Argument(
        ..., exists=True, file_okay=False,
        help="Run output dir (the one containing scores.csv)"),
    naming: str = typer.Option("lightroom", "--naming", help="lightroom | darktable"),
    fmt: str = typer.Option("xmp", "--format", "-f", help="xmp | csv"),
    target: str = typer.Option(
        "alongside", "--target", "-t",
        help="alongside = sidecar next to each original (what Lightroom "
             "and Capture One pick up) | collected = sidecars gathered in "
             "<run>/xmp/ | embedded = write IPTC into the originals "
             "(needs exiftool)"),
    out: Optional[Path] = typer.Option(
        None, "--out", "-o", help="CSV path (--format csv only)"),
) -> None:
    """Export ratings to XMP sidecars (Lightroom / C1) or CSV.

    v2.40 — this was a stub that raised ``typer.Exit(1)`` with no message
    since V0.5, while the packaging blurb advertised "XMP/IPTC export,
    Lightroom & Capture One ready".  Export did exist, but only inside
    the web workspace, so the CLI path v2.31 opened up for pip users
    dead-ended here.  It now runs the *same* code the server does —
    ``_build_results`` for the rows, then ``write_xmp`` /
    ``write_iptc_to_file`` — rather than a second implementation that
    could drift.
    """
    scores = run_dir / "scores.csv"
    if not scores.is_file():
        console.print(f"[red]no scores.csv in {run_dir}[/] — point this at a "
                      f"run's output dir (the one `pixcull run --output` "
                      f"created).")
        raise typer.Exit(code=2)

    fmt = fmt.strip().lower()
    if fmt not in ("xmp", "csv"):
        console.print(f"[red]unknown --format {fmt!r}[/] (xmp | csv)")
        raise typer.Exit(code=2)

    if fmt == "csv":
        dest = out or (run_dir / "ratings.csv")
        n = _export_ratings_csv(scores, dest)
        from pixcull.plugins import fire_event
        fire_event("after_export", {"output": str(run_dir), "target": "csv", "written": n})
        console.print(f"[green]✓[/] {n} rows → {dest}")
        prov = _write_session_provenance(run_dir, dest.parent)
        if prov is not None:
            console.print(f"[dim]  + {prov.name} — 这批判定是怎么来的[/dim]")
        return

    target = target.strip().lower()
    if target not in ("alongside", "collected", "embedded"):
        console.print(f"[red]unknown --target {target!r}[/] "
                      f"(alongside | collected | embedded)")
        raise typer.Exit(code=2)

    if naming not in ("lightroom", "darktable"):
        raise typer.BadParameter("Expected lightroom or darktable", param_hint="--naming")
    try:
        written, skipped, per_decision = _export_xmp(run_dir, target, naming)
    except (OSError, ValueError) as exc:
        typer.echo(f"Export interrupted. Check previously written files. {exc}", err=True)
        raise typer.Exit(1) from exc
    if not written:
        console.print("[yellow]nothing written[/] — no source images were "
                      "resolvable (moved originals, or an external drive is "
                      "offline)")
        raise typer.Exit(code=1)
    from pixcull.plugins import fire_event
    fire_event("after_export", {"output": str(run_dir), "target": target,
                                "written": written, "skipped": skipped,
                                "per_decision": dict(per_decision)})
    breakdown = " · ".join(f"{k} {v}" for k, v in sorted(per_decision.items()))
    where = {"alongside": "next to each original",
             "collected": f"{run_dir / 'xmp'}",
             "embedded": "embedded in the originals"}[target]
    console.print(f"[green]✓[/] {written} sidecars → {where}"
                  + (f"  [dim]({breakdown})[/dim]" if breakdown else ""))
    prov = _write_session_provenance(
        run_dir, (run_dir / "xmp") if target == "collected" else run_dir)
    if prov is not None:
        console.print(f"[dim]  + {prov.name} — 这批判定是怎么来的[/dim]")
    if skipped:
        console.print(f"[yellow]{skipped} skipped[/] "
                      f"[dim](source image not reachable)[/dim]")


@app.command(name="import-catalog")
def import_catalog(
    catalog: Path = typer.Argument(
        ..., exists=True, dir_okay=False,
        help="A Lightroom Classic .lrcat file. Opened read-only."),
    dry_run: bool = typer.Option(
        True, "--dry-run/--write",
        help="Default is a dry run: report what would be imported and change nothing. --write is NOT implemented and exits 2."
             "change nothing."),
) -> None:
    """v3.35 — read picks and ratings out of a Lightroom catalogue.

    The reader has never seen a real catalogue.  Every test builds its own
    SQLite fixture in the shape it expects, which proves the reader is
    self-consistent and proves nothing about Adobe's schema — so this
    command exists to make the one thing only the owner can do into one
    line, and to make the refusal legible when the schema differs.

    Nothing here can activate personalisation.  Imported labels carry
    `lr_catalog` provenance, which is deliberately absent from
    `PersonalProfile.TRUSTED`: a Lightroom flag can mean "the best frame",
    "the one the client bought" or "what I flagged before lunch", and the
    acts look identical.
    """
    from collections import Counter

    from pixcull.io.lrcat import PROVENANCE, UnsupportedCatalog, read_labels

    try:
        labels = read_labels(catalog)
    except UnsupportedCatalog as exc:
        console.print(f"[yellow]this catalogue is not the shape the reader "
                      f"knows[/yellow]\n{exc}")
        console.print("[dim]That is a result, not a failure — the schema it "
                      "expected is named above.[/dim]")
        raise typer.Exit(code=2)
    except sqlite3.DatabaseError as exc:
        # v3.79 — the refusal above covers "right file, wrong schema".
        # A file that is not a database at all, or a catalogue Lightroom
        # still has open, fell past it into a Rich traceback with
        # internal paths in it. Same shape as the contact-sheet fault
        # v3.75 fixed; that sweep read CLI handlers for missing files and
        # did not reach the ones that open a database.
        console.print(f"[red]cannot read {catalog} as a Lightroom "
                      f"catalogue[/red] — {exc}")
        console.print("[dim]A .lrcat is a SQLite file. If Lightroom has it "
                      "open, quit it or point this at a copy.[/dim]")
        raise typer.Exit(code=2)
    except OSError as exc:
        console.print(f"[red]cannot open {catalog}[/red] — {exc}")
        raise typer.Exit(code=2)

    counts = Counter(l.decision for l in labels)
    console.print(f"[green]✓[/] {len(labels)} judged frames "
                  f"({counts.get('keep', 0)} keep · "
                  f"{counts.get('cull', 0)} cull), provenance "
                  f"[cyan]{PROVENANCE}[/cyan]")
    console.print("[dim]Frames the photographer never flagged or rated are "
                  "not imported: an untouched frame is not a judgement.[/dim]")
    if dry_run:
        console.print("[dim]--dry-run (default). Nothing was written. "
                      "--write is not implemented yet, so this is "
                      "currently the only mode.[/dim]")
        return
    # v3.75 — this used to print the line and fall off the end, exiting
    # 0. The dry-run branch above says "re-run with --write once the
    # numbers look right", so the product sent the user to a flag that
    # does nothing and then reported success. Exit non-zero: a script
    # that chains on it must not proceed as though labels were imported.
    console.print("[yellow]--write is not implemented.[/yellow] The reader "
                  "has to be confirmed against a real catalogue before "
                  "anything imports from one — see docs/OPEN-ITEMS.md "
                  "ask 4. Nothing was written.")
    raise typer.Exit(code=2)


def _write_session_provenance(run_dir: Path, out_dir: Path) -> Path | None:
    """v3.22 — record HOW this export was produced, beside it.

    Never raises: a provenance file is an addition to a delivery that has
    already been made, and failing the export over it would be the tail
    wagging the dog.
    """
    import csv as _csv

    from pixcull.export.provenance import build, write
    try:
        scores = run_dir / "scores.csv"
        with scores.open(encoding="utf-8", newline="") as fh:
            rows = list(_csv.DictReader(fh))
        ledger = None
        try:
            from pixcull.fallback_ledger import LEDGER
            ledger = LEDGER.to_json()
        except Exception:  # noqa: BLE001
            ledger = None
        profile = None
        try:
            from pixcull.scoring.personalized import load_profile
            profile = load_profile(
                Path.home() / ".pixcull" / "personal_profile.json")
        except Exception:  # noqa: BLE001
            profile = None
        return write(out_dir, build(rows, ledger=ledger, profile=profile))
    except Exception:  # noqa: BLE001
        return None


def _export_ratings_csv(scores_csv: Path, dest: Path) -> int:
    """filename, decision, stars, colour label — the flat form C1 and
    spreadsheet workflows ask for."""
    import csv as _csv
    from pixcull.io.xmp import decision_to_xmp

    rows = []
    with scores_csv.open(encoding="utf-8", newline="") as fh:
        for r in _csv.DictReader(fh):
            decision = (r.get("decision") or "").strip()
            stars, label = decision_to_xmp(decision)
            rows.append({"filename": r.get("filename", ""),
                         "decision": decision,
                         "rating": stars,
                         "color_label": label,
                         "score_final": r.get("score_final", "")})
    dest.parent.mkdir(parents=True, exist_ok=True)
    with dest.open("w", encoding="utf-8", newline="") as fh:
        w = _csv.DictWriter(fh, fieldnames=["filename", "decision", "rating",
                                            "color_label", "score_final"])
        w.writeheader()
        w.writerows(rows)
    return len(rows)


def _export_xmp(run_dir: Path, target: str, naming: str = "lightroom") -> tuple[int, int, dict]:
    """Write XMP/IPTC for every row, mirroring the server's exporter."""
    import csv as _csv
    from collections import Counter

    from pixcull.io.xmp import (
        build_iptc_fields_from_row, decision_to_xmp, write_xmp,
    )

    from pixcull.annotations import decision_for, decision_overrides

    path_map = _run_path_map(run_dir)
    # v3.76 — a correction made in the review page has to reach the file
    # on disk. This read scores.csv raw, so an hour of re-deciding was
    # discarded at the one moment it was for: the pipeline said cull,
    # the photographer said keep, and Lightroom was handed cull.
    overrides = decision_overrides(run_dir)
    xmp_dir = run_dir / "xmp"
    if target == "collected":
        xmp_dir.mkdir(parents=True, exist_ok=True)

    written = skipped = 0
    per_decision: Counter = Counter()
    with (run_dir / "scores.csv").open(encoding="utf-8", newline="") as fh:
        for row in _csv.DictReader(fh):
            fn = row.get("filename") or ""
            if not fn:
                continue
            decision = decision_for(row, overrides)
            stars, label = decision_to_xmp(decision)
            iptc = build_iptc_fields_from_row(row, run_id=run_dir.parent.name)

            if target == "collected":
                write_xmp(xmp_dir / Path(fn).name, stars, label, naming=naming,
                          keywords=iptc["keywords"],
                          description=iptc["description"],
                          headline=iptc["headline"])
            else:
                src = path_map.get(fn)
                if src is None:
                    skipped += 1
                    continue
                if target == "embedded":
                    from pixcull.io.iptc_embed import write_iptc_to_file
                    if not write_iptc_to_file(
                            src, rating=stars, color_label=label,
                            keywords=iptc["keywords"],
                            description=iptc["description"],
                            headline=iptc["headline"]):
                        skipped += 1
                        continue
                else:
                    write_xmp(src, stars, label, naming=naming,
                              keywords=iptc["keywords"],
                              description=iptc["description"],
                              headline=iptc["headline"])
            written += 1
            per_decision[decision] += 1
    return written, skipped, dict(per_decision)


@app.command(name="proof-sheet")
def proof_sheet(
    run_dir: Path = typer.Argument(
        ..., exists=True, file_okay=False,
        help="Run output dir (the one containing scores.csv)"),
    out: Path = typer.Option(..., "--out", "-o",
                             help="Folder to write the proof sheet into"),
    title: str = typer.Option("", "--title", help="Shown to the client, and "
                                                  "used as the watermark"),
    contact: str = typer.Option("", "--contact",
                                help="How the client should send picks back"),
    webhook: str = typer.Option("", "--webhook",
                                help="Optional URL the gallery POSTs picks to"),
    only: str = typer.Option("keep", "--only",
                             help="keep | maybe | cull | all"),
) -> None:
    """Export a watermarked proof sheet the client opens with no account.

    v2.87 — writes a folder: downsized watermarked derivatives plus one
    HTML file. No server, no database, no hosting, no sign-in. The
    photographer sends the folder however they already send things.
    """
    import csv as _csv
    from pixcull.export.proof_sheet import write_proof_sheet
    from pixcull.report.serve_app import _scores_path_map

    scores = run_dir / "scores.csv"
    if not scores.is_file():
        console.print(f"[red]No scores.csv in {run_dir}[/red]")
        raise typer.Exit(code=1)
    with scores.open("r", encoding="utf-8-sig", newline="") as fh:
        rows = list(_csv.DictReader(fh))
    try:
        from pixcull.photo_id import apply_unique_names
        apply_unique_names(rows)
    except Exception:  # noqa: BLE001
        pass
    index = _scores_path_map(run_dir)
    res = write_proof_sheet(
        rows, out, resolve=index.get, title=title or run_dir.parent.name,
        contact=contact, webhook=webhook,
        only=("" if only == "all" else only),
        run_output=str(run_dir.resolve()))
    console.print(f"[green]✓ {res['written']} photographs[/green] → {out}")
    console.print(f"  open [bold]{out / 'index.html'}[/bold] to check it "
                  "before sending")
    if res["missing"]:
        # Never silent: a proof sheet quietly missing four photographs is
        # a client conversation nobody wants.
        console.print(f"[yellow]⚠ {len(res['missing'])} could not be "
                      f"exported[/yellow] — originals moved or unreadable:")
        for m in res["missing"][:5]:
            console.print(f"    {m}")
        if len(res["missing"]) > 5:
            console.print(f"    … and {len(res['missing']) - 5} more")
    if res.get("unrenderable"):
        # v3.94.2 — the watermark is on every frame the client sees.
        from pixcull.utils.fonts import INSTALL_HINT
        console.print(f"[yellow]⚠ the watermark draws "
                      f"{' '.join(res['unrenderable'])} as boxes[/yellow] — "
                      f"no installed font has them. {INSTALL_HINT}")


@app.command(name="view-folder")
def view_folder(
    run_dir: Path = typer.Argument(
        ..., exists=True, file_okay=False,
        help="Run output dir (the one containing scores.csv)"),
    out: Path = typer.Option(..., "--out", "-o",
                             help="Folder to write, e.g. an iPad drop"),
    only: str = typer.Option("keep", "--only",
                             help="keep | maybe | cull | all | client"),
    max_width: int = typer.Option(
        0, "--max-width",
        help="Downsize to this width (0 = copy the originals)"),
) -> None:
    """Export a folder built to be looked at, with the structure intact.

    v2.99 — chapters become folders, bursts become folders inside them,
    and the best frame of each burst sorts first. When the client says
    "is there another where her eyes are open", the answer is one folder
    away instead of back at the computer.
    """
    import csv as _csv
    from pixcull.export.view_folder import write_view_folder
    from pixcull.report.serve_app import _scores_path_map

    scores = run_dir / "scores.csv"
    if not scores.is_file():
        console.print(f"[red]No scores.csv in {run_dir}[/red]")
        raise typer.Exit(code=1)
    with scores.open("r", encoding="utf-8-sig", newline="") as fh:
        rows = list(_csv.DictReader(fh))
    try:
        from pixcull.photo_id import apply_unique_names
        apply_unique_names(rows)
    except Exception:  # noqa: BLE001
        pass
    index = _scores_path_map(run_dir)
    if only == "client":
        # v3.0 — what the CLIENT asked for, which is a different question
        # from what the photographer kept and routinely a different set.
        from pixcull.client_picks import picked_filenames
        picks = picked_filenames(run_dir)
        if not picks:
            console.print(
                f"[yellow]No client picks recorded for {run_dir}[/yellow] — "
                "run `pixcull picks` with their reply first.")
            raise typer.Exit(code=1)
        rows = [r for r in rows if str(r.get("filename")) in picks]
        only = ""
    res = write_view_folder(rows, out, resolve=index.get,
                            only=("" if only == "all" else only),
                            max_width=max_width)
    # v3.58 — an empty folder is not a success.
    #
    # This used to raise FileNotFoundError from the manifest write when
    # nothing matched, because the destination was only ever created as a
    # side effect of copying the first photograph. Creating it up front
    # fixed the traceback and left the softer version of the same
    # problem: a green tick over "0 photographs", handed to somebody who
    # asked for a folder to give a client.
    if not res["written"]:
        shown = only or "all"
        console.print(
            f"[yellow]Nothing to deliver[/yellow] — no frame in {run_dir} "
            f"matches [bold]{shown}[/bold], so {out} is empty.")
        if shown == "keep":
            console.print(
                "  [dim]This run has no keeps yet. Decide some frames "
                "first, or pass --only all.[/dim]")
        raise typer.Exit(code=1)
    console.print(
        f"[green]✓ {res['written']} photographs[/green] → {out}\n"
        f"  {res['chapters']} 个章节 · {res['bursts']} 组连拍 · "
        f"{res['singles']} 张单帧")
    if res["missing"]:
        console.print(
            f"[yellow]⚠ {len(res['missing'])} 张导不出来[/yellow] —— "
            "原图被移动或读不了:")
        for m in res["missing"][:5]:
            console.print(f"    {m}")
        if len(res["missing"]) > 5:
            console.print(f"    … 还有 {len(res['missing']) - 5} 张")


@app.command(name="picks")
def picks(
    proof_dir: Path = typer.Argument(
        ..., exists=True, file_okay=False,
        help="The folder `pixcull proof-sheet` wrote"),
    reply: str = typer.Argument(
        ..., help="What the client sent back, e.g. \"3、7、12\" or \"第3张 第7张\""),
    out: Optional[Path] = typer.Option(
        None, "--out", "-o",
        help="Write the picked filenames here (default: <proof_dir>/client_picks.json)"),
) -> None:
    """Turn the client's reply into filenames.

    v2.98 — the numbers are burned into the pictures the client is
    looking at, and the mapping comes from the manifest written when
    those pictures were exported. It is never recomputed from the run:
    cull one more frame and every number after it shifts, while the
    client is still holding the old ones.
    """
    import json as _json
    from pixcull.export.proof_sheet import parse_picks

    man_path = proof_dir / "picks_manifest.json"
    if not man_path.is_file():
        console.print(
            f"[red]No picks_manifest.json in {proof_dir}[/red] — that folder "
            "was not written by `pixcull proof-sheet`, or predates v2.98.")
        raise typer.Exit(code=1)
    man = _json.loads(man_path.read_text(encoding="utf-8"))
    by_index = man.get("by_index") or {}
    labels = man.get("labels") or {}
    n = int(man.get("n") or len(by_index))

    idx, problems = parse_picks(reply, n=n)
    if not idx and not problems:
        console.print("[yellow]Nothing recognised in that reply.[/yellow]")
        raise typer.Exit(code=1)

    picked = [(i, by_index.get(str(i), ""), labels.get(str(i), "")) for i in idx]
    table = Table(title=f"客户选了 {len(picked)} 张 · {man.get('title', '')}")
    table.add_column("#", justify="right")
    table.add_column("客户看到的名字")
    table.add_column("run 内的文件名")
    for i, fn, lab in picked:
        table.add_row(str(i), lab or "—", fn or "[red]不在清单里[/red]")
    console.print(table)

    if problems:
        # Never silent: a dropped number is a photograph the client asked
        # for and will not get.
        console.print("[yellow]这些没能用上[/yellow] —— 回去问一句比猜一次便宜:")
        for p_ in problems:
            console.print(f"    {p_}")

    # v3.0 — the picks go back to the run they came from, in their own
    # file. Never into annotations.jsonl: that index is latest-wins on
    # the WHOLE record, so one line of the client's opinion would erase
    # the photographer's own verdict from every reader of it.
    run_output = man.get("run_output")
    if run_output and Path(run_output).is_dir():
        from pixcull.client_picks import record as _rec
        n = _rec(run_output, [fn for _i, fn, _l in picked if fn],
                 source="wechat-reply", note=reply[:200])
        console.print(f"[green]✓[/green] {n} 条写入 "
                      f"{Path(run_output) / 'client_picks.jsonl'}")
    elif run_output:
        console.print(f"[yellow]⚠ run 目录不在了[/yellow] ({run_output}) — "
                      "只写了本地 JSON")
    else:
        console.print("[dim]这份清单没记录来源 run(v3.0 之前导出的),"
                      "只写本地 JSON[/dim]")

    dest = out or (proof_dir / "client_picks.json")
    dest.write_text(_json.dumps({
        "schema": "pixcull.client_picks/v1",
        "proof_digest": man.get("digest"),
        "reply": reply,
        "picked": [{"index": i, "filename": fn, "label": lab}
                   for i, fn, lab in picked],
        "unresolved": problems,
    }, ensure_ascii=False, indent=1), encoding="utf-8")
    console.print(f"[green]✓[/green] {dest}")


@app.command(name="contact-sheet")
def contact_sheet(
    run_dir: Path = typer.Argument(
        ..., exists=True, file_okay=False,
        help="Run output dir (contains scores.csv)"),
    out: Path = typer.Option(Path("contact_sheet.pdf"), "--out", "-o",
                             help="Output PDF path"),
    decision: str = typer.Option("keep", "--decision", "-d",
                                 help="keep | maybe | cull | all"),
    cols: int = typer.Option(4, "--cols", help="Thumbnails per row"),
    rows: int = typer.Option(5, "--rows", help="Rows per page"),
    title: str = typer.Option(None, "--title",
                              help="Sheet title (default: run name + count)"),
    images_dir: Path = typer.Option(
        None, "--images",
        help="Where to find thumbnails (default: <run>/thumbs)"),
    studio: str = typer.Option(
        None, "--studio", help="Studio / photographer name on the cover"),
    date: str = typer.Option(
        None, "--date", help="Shoot date line on the cover"),
    no_cover: bool = typer.Option(
        False, "--no-cover", help="Skip the branded cover page"),
) -> None:
    """v2.5-P1 — export a client-ready contact-sheet PDF of a run's selects.

    A branded deliverable: cover page (studio / date), then a printable
    grid — thumbnail + filename + 1-5 star rating per cell — of the
    photos with the chosen decision.
    """
    from pixcull.report.contact_sheet import contact_sheet_from_run
    # v3.75 — every sibling command (export, proof-sheet, view-folder)
    # catches this and says one sentence. This one let the
    # FileNotFoundError reach Rich's traceback renderer, so pointing at
    # the source folder instead of the run's --output folder — the
    # obvious mistake — produced a call stack with internal paths in it
    # and no hint of what to do.
    try:
        n_pages, n_photos = contact_sheet_from_run(
            run_dir, out, decision=decision, cols=cols, rows_per_page=rows,
            title=title, images_dir=images_dir,
            studio=studio, date=date, with_cover=not no_cover)
    except FileNotFoundError:
        console.print(
            f"[red]no scores.csv in {run_dir}[/red] — point this at a run's "
            "output dir (the one `pixcull run --output` created).")
        raise typer.Exit(code=2)
    typer.echo(
        f"✓ {out}  ·  {n_photos} {decision} photo(s)  ·  {n_pages} page(s)")


@app.command()
def bench(
    folder: Path = typer.Argument(..., exists=True, file_okay=False),
    limit: int = typer.Option(24, "--limit", "-n",
                              help="How many images to time (0 = all)"),
    workers: Optional[int] = typer.Option(
        None, "--workers", "-w", help="Worker processes (default: auto)"),
    keep_output: bool = typer.Option(
        False, "--keep-output", help="Leave the scratch run dir in place"),
) -> None:
    """Benchmark images-per-second throughput on this machine.

    v2.40 — was a stub that exited 1 with no message since V0.5.  Runs
    the real pipeline (the same one `pixcull run` uses), because the
    number people actually want is end-to-end throughput, not a
    micro-benchmark of one detector.

    The first run on a cold machine also pays model loading, which is
    reported separately so a 24-image sample isn't mistaken for the
    steady-state rate.
    """
    import shutil
    import tempfile
    import time

    from pixcull.io.loader import list_images

    images = list_images(folder)
    if not images:
        console.print(f"[red]no readable images in {folder}[/]")
        raise typer.Exit(code=2)
    if limit and limit > 0:
        images = images[:limit]

    scratch = Path(tempfile.mkdtemp(prefix="pixcull_bench_"))
    sample_dir = scratch / "sample"
    sample_dir.mkdir()
    # Symlink rather than copy: copying a few hundred RAWs would time the
    # disk instead of the pipeline.
    for p in images:
        try:
            (sample_dir / p.name).symlink_to(p.resolve())
        except OSError:
            shutil.copy2(p, sample_dir / p.name)

    # run_pipeline takes no `workers` argument — the pool reads
    # PIXCULL_WORKERS (pipeline/parallel.py::_default_workers), so set
    # that rather than offering a flag that silently does nothing.
    prev_workers = os.environ.get("PIXCULL_WORKERS")
    if workers and workers > 0:
        os.environ["PIXCULL_WORKERS"] = str(workers)
    # A benchmark must not file its throwaway sample into the user's
    # cross-run library: the scratch dir is deleted straight after, so
    # every row would become a permanently stale hit in /library.
    prev_noindex = os.environ.get("PIXCULL_NO_AUTO_INDEX")
    os.environ["PIXCULL_NO_AUTO_INDEX"] = "1"

    console.print(f"[cyan]Benchmarking[/] {len(images)} image(s) from {folder}"
                  + (f" · {workers} workers" if workers else ""))
    try:
        from pixcull.pipeline.orchestrator import run_pipeline
        t0 = time.perf_counter()
        run_pipeline(sample_dir, scratch / "out")
        elapsed = time.perf_counter() - t0
    finally:
        if prev_workers is None:
            os.environ.pop("PIXCULL_WORKERS", None)
        else:
            os.environ["PIXCULL_WORKERS"] = prev_workers
        if prev_noindex is None:
            os.environ.pop("PIXCULL_NO_AUTO_INDEX", None)
        else:
            os.environ["PIXCULL_NO_AUTO_INDEX"] = prev_noindex
        if not keep_output:
            shutil.rmtree(scratch, ignore_errors=True)

    n = len(images)
    rate = n / elapsed if elapsed else 0.0
    console.print(
        f"\n[bold green]{rate:.2f} img/s[/]  "
        f"[dim]({n} images in {elapsed:.1f}s, {elapsed / n:.2f}s each)[/dim]")
    for shoot, label in ((500, "small shoot"), (1500, "wedding"),
                         (5000, "multi-day event")):
        if rate:
            mins = shoot / rate / 60
            console.print(f"  [dim]{shoot:>5,} photos ({label}): "
                          f"~{mins:.0f} min[/dim]")
    console.print("[dim]First run includes one-off model loading; re-run for "
                  "the steady-state rate.[/dim]")
    if keep_output:
        console.print(f"[dim]scratch kept at {scratch}[/dim]")


@app.command()
def transcribe(
    media: Path = typer.Argument(..., exists=True, dir_okay=False,
                                 help="Video or audio file"),
    output: Optional[Path] = typer.Option(
        None, "--output", "-o",
        help="Run dir to write transcript.json + transcript.srt into "
             "(default: alongside the media file)"),
    engine: str = typer.Option(
        "auto", "--engine", "-e",
        help="auto | paraformer (Mandarin-first, FunASR) | whisper"),
    language: str = typer.Option(
        "", "--language", "-l", help="Language hint, e.g. zh / en"),
    shots: bool = typer.Option(
        True, "--shots/--no-shots",
        help="Tag each line with the shot it starts in (needs "
             "pixcull[shots]); makes 'jump to this line' land on a real "
             "shot rather than mid-cut"),
    speakers: bool = typer.Option(
        False, "--speakers",
        help="Label who is speaking (Paraformer only; loads cam++). "
             "Needs a long enough clip — FunASR's clusterer gives up "
             "under 20 speech segments and reports one speaker."),
    hotword: list[str] = typer.Option(
        [], "--hotword", "-H",
        help="Bias recognition towards a term (repeatable). Shoot-specific "
             "vocabulary — a venue, a couple's names — on top of the "
             "built-in Mandarin lexicon. Paraformer only."),
) -> None:
    """Transcribe speech to transcript.json + an SRT sidecar.

    v2.43 — before this, PixCull could tell you a clip was sharp, stable
    and had a laugh in it, but not a word of what was said.
    """
    from pixcull.scoring.transcribe import (
        TranscriptionUnavailable, available_engines, transcribe as _run,
        write_transcript,
    )

    out_dir = output or media.parent
    cut_points = []
    if shots:
        from pixcull.scoring.shot_boundaries import available as _shots_ok
        from pixcull.scoring.shot_boundaries import detect_cuts
        if _shots_ok():
            cut_points = detect_cuts(media)
            if cut_points:
                console.print(f"[dim]{len(cut_points)} shot boundaries[/dim]")

    try:
        result = _run(media, engine=engine, language=language,
                      cut_points=cut_points, hotwords=hotword,
                      speakers=speakers)
    except TranscriptionUnavailable as exc:
        # escape(): rich reads "[asr]" as a style tag and swallows it,
        # which turned the install hint into `pip install "pixcull"` —
        # i.e. we'd be telling the user the wrong command.
        console.print(f"[red]{escape(str(exc))}[/]")
        raise typer.Exit(code=3) from None
    except ValueError as exc:
        console.print(f"[red]{escape(str(exc))}[/]")
        raise typer.Exit(code=2) from None

    if not result.segments:
        console.print("[yellow]no speech found[/] "
                      "[dim](silent clip, or the wrong --language)[/dim]")
        raise typer.Exit(code=1)

    if speakers:
        found = {s.speaker for s in result.segments if s.speaker}
        if found:
            console.print(f"[dim]{len(found)} speaker(s) distinguished[/dim]")
        else:
            console.print(
                "[yellow]no speakers distinguished[/] [dim](one person, or "
                "the clip is too short for the clusterer — see "
                "--speakers help)[/dim]")

    written = write_transcript(result, out_dir)
    dur = max((s.end_s for s in result.segments), default=0.0)
    console.print(
        f"[green]✓[/] {written['n_segments']} lines · {dur:.1f}s · "
        f"{result.engine}"
        + (f" · {result.language}" if result.language else ""))
    console.print(f"  [dim]{written['json']}[/dim]")
    console.print(f"  [dim]{written['srt']}[/dim]")
    _ = available_engines


@app.command(name="transcribe-engines")
def transcribe_engines() -> None:
    """List installed ASR engines (diagnostic)."""
    from pixcull.scoring.transcribe import ENGINES, available_engines

    have = available_engines()
    for e in ENGINES:
        mark = "[green]✓[/]" if e in have else "[dim]·[/]"
        extra = "asr" if e == "paraformer" else "asr-whisper"
        hint = "" if e in have else (
            f'  [dim]pip install "pixcull{escape("[" + extra + "]")}"[/dim]')
        console.print(f"  {mark} {e}{hint}")
    if not have:
        console.print("[yellow]no engine installed[/] — "
                      "`pixcull transcribe` will exit 3 until one is")


def _forget_earlier_audio(output: Path) -> bool:
    """Remove an ``audio_events.json`` an earlier run left in ``output``.

    The file has three readers and each reads whatever is there. When
    this run does not listen — ``--no-audio``, or the pass failed — a
    file from the last run would be read as this run's: another clip's
    laughter in this clip's reel captions. True if one was removed.
    """
    stale = Path(output) / "audio_events.json"
    try:
        stale.unlink()
    except FileNotFoundError:
        return False
    except OSError:
        return False
    return True


def _video_audio_stage(output: Path, frames_dir: Path | None = None) -> None:
    """Listen to the clip and say what was found — or why nothing was.

    v3.93 — `pixcull video` never ran this. The reel detector, the review
    page and the lightbox scrubber all read ``audio_events.json``, and
    nothing wrote it.

    A failure here is reported and the command goes on: the audio is one
    input to the reel caption, not a reason to lose the temporal pass.
    """
    from pixcull.scoring.audio_events import run_audio_analysis

    console.print("[bold]Audio (laughter / applause / music)…[/bold]")
    try:
        audio = run_audio_analysis(output, frames_dir=frames_dir)
    except Exception as exc:  # noqa: BLE001
        _forget_earlier_audio(output)
        console.print(f"[yellow]⚠ Audio analysis failed and was skipped: "
                      f"{type(exc).__name__}: {exc}[/yellow]")
        return
    if audio.tagger is None:
        console.print(f"[yellow]Audio → audio_events.json, no events: "
                      f"{audio.note}[/yellow]")
        return
    counts = {k: sum(1 for e in audio.events if e.kind == k)
              for k in ("laughter", "applause", "music")}
    heard = " · ".join(f"{n} {k}" for k, n in counts.items() if n) \
        or "none heard"
    console.print(f"[green]✓ Audio → audio_events.json[/green]  "
                  f"({heard}; tagger: {audio.tagger})")


@app.command()
def video(
    path: Path = typer.Argument(
        ..., exists=True, dir_okay=False,
        help="Video file (.mp4 / .mov / .mkv / .m4v / …)",
    ),
    output: Path = typer.Option(
        Path("./output"), "--output", "-o",
        help="Run output folder (frames land in video_frames/<id>/)",
    ),
    mode: str = typer.Option(
        "interval", "--mode",
        help="interval (1 frame / interval-s) | keyframe (1 frame / GOP)",
    ),
    interval_s: float = typer.Option(
        1.0, "--interval-s",
        help="Seconds between frames in interval mode (auto-widened "
             "if it would exceed --max-frames).",
    ),
    max_frames: int = typer.Option(
        3000, "--max-frames",
        help="Safety cap on extracted frames.",
    ),
    max_dim: Optional[int] = typer.Option(
        None, "--max-dim",
        help="v2.0-P2-1 proxy: cap extracted-frame long edge to N px "
             "(e.g. 1920 for 4K/8K). Faster + lighter scoring; full res "
             "if unset.",
    ),
    extract_only: bool = typer.Option(
        False, "--extract-only",
        help="Stop after frame extraction; skip the scoring pipeline.",
    ),
    scene: Optional[str] = typer.Option(
        None, "--scene",
        help="Force scene for the scoring pass (see `run`).",
    ),
    strictness: str = typer.Option("standard", "--strictness"),
    rescorer_mode: Optional[str] = typer.Option(
        None, "--rescorer-mode",
        help="off | shadow | adjudicate (see `run`).",
    ),
    no_temporal: bool = typer.Option(
        False, "--no-temporal",
        help="Skip the v2.0-P0-2 temporal pass (score_temporal + "
             "per-window aggregation).",
    ),
    window_s: float = typer.Option(
        1.0, "--window-s",
        help="Time-window length (s) for temporal aggregation.",
    ),
    no_reel: bool = typer.Option(
        False, "--no-reel",
        help="Skip the v2.0-P0-3 reel-candidate detector.",
    ),
    no_audio: bool = typer.Option(
        False, "--no-audio",
        help="Skip listening to the clip's audio (laughter / applause / "
             "music events, written to audio_events.json).",
    ),
    reel_max: int = typer.Option(
        20, "--reel-max",
        help="Max reel candidates to emit (default 10–20).",
    ),
) -> None:
    """v2.0 — Import a video: extract → score → audio → temporal → reel.

    The extracted ``video_frames/<id>/`` folder is scored by the same
    pipeline as a photo shoot, so the video becomes one PixCull "run"
    (a dense burst group).  After scoring, the clip's audio is listened
    to (``audio_events.json``), a temporal pass adds ``score_temporal``
    per frame + per-window scores (``temporal.json``), then a
    reel-candidate detector emits the best diverse clips
    (``reel_candidates.json``).  Use ``--extract-only`` to stop after
    frame extraction, ``--no-audio`` / ``--no-temporal`` / ``--no-reel``
    to skip a stage.
    """
    from pixcull.io.video import import_video, FFmpegError

    try:
        result = import_video(
            path, output,
            mode=mode, interval_s=interval_s, max_frames=max_frames,
            max_dim=max_dim,
        )
    except FFmpegError as exc:
        console.print(f"[red]✗ {exc}[/red]")
        raise typer.Exit(code=2)
    except ValueError as exc:
        console.print(f"[red]✗ {exc}[/red]")
        raise typer.Exit(code=2)

    m = result.meta
    table = Table(title=f"Imported {m.source_name} → {result.frame_count} frames")
    table.add_column("Field", style="cyan")
    table.add_column("Value")
    table.add_row("video_id", m.video_id)
    table.add_row("codec", str(m.codec))
    table.add_row("resolution", f"{m.width}×{m.height}")
    table.add_row("fps", str(m.fps))
    table.add_row("duration", f"{m.duration_s}s")
    table.add_row("audio tracks", str(m.audio_track_count))
    table.add_row("mode", result.mode + (
        f" ({result.interval_s}s)" if result.interval_s else ""))
    table.add_row("frames", str(result.frame_count))
    table.add_row("frames dir", str(result.frames_dir))
    console.print(table)

    if extract_only:
        console.print("[dim]--extract-only set; skipping scoring.[/dim]")
        return

    console.print("[bold]Scoring extracted frames…[/bold]")
    from pixcull.pipeline.orchestrator import run_pipeline

    run_pipeline(
        result.frames_dir, output,
        scene_override=scene,
        strictness=strictness,
        rescorer_mode=rescorer_mode,
    )
    console.print(f"[green]✓ Run complete → {output}[/green]")

    # v3.93 — before the temporal gate, not after it: the audio does not
    # depend on the temporal pass, and the reel detector below reads
    # audio_events.json, so it has to exist by then.
    if no_audio:
        removed = _forget_earlier_audio(output)
        console.print("[dim]--no-audio set; not listening to the clip."
                      + (" Removed the audio_events.json an earlier run "
                         "left here." if removed else "") + "[/dim]")
    else:
        _video_audio_stage(output, result.frames_dir)

    if no_temporal:
        console.print("[dim]--no-temporal set; skipping temporal pass.[/dim]")
        return

    console.print("[bold]Temporal pass (score_temporal + windows)…[/bold]")
    from pixcull.scoring.temporal import run_temporal_analysis

    temporal = run_temporal_analysis(
        output, result.frames_dir, window_s=window_s)
    best = max(temporal.windows, key=lambda w: w.window_score, default=None)
    if best is not None:
        console.print(
            f"[green]✓ Temporal → temporal.json[/green]  "
            f"({len(temporal.windows)} windows; best "
            f"[{best.start_s:.1f}–{best.end_s:.1f}s] "
            f"score={best.window_score:.2f}, peak {best.peak_frame_id})"
        )

    if no_reel:
        console.print("[dim]--no-reel set; skipping reel detector.[/dim]")
        return

    console.print("[bold]Reel candidate detector…[/bold]")
    from pixcull.scoring.reel import run_reel_detection

    candidates = run_reel_detection(output, n_max=reel_max)
    console.print(
        f"[green]✓ Reel → reel_candidates.json[/green]  "
        f"({len(candidates)} candidates)"
    )
    rtab = Table(title="Top reel candidates")
    rtab.add_column("#", style="cyan", justify="right")
    rtab.add_column("span")
    rtab.add_column("score", justify="right")
    rtab.add_column("why")
    for c in candidates[:8]:
        rtab.add_row(
            str(c.rank),
            f"{c.start_s:.1f}–{c.end_s:.1f}s",
            f"{c.score:.2f}",
            c.why,
        )
    if candidates:
        console.print(rtab)


@app.command()
def reel(
    run_dir: Path = typer.Argument(
        ..., exists=True, file_okay=False,
        help="A video run dir (with reel_candidates.json + manifest).",
    ),
    ranks: Optional[str] = typer.Option(
        None, "--ranks",
        help="Comma-separated candidate ranks to assemble (default: "
             "top-scoring up to --target-s).",
    ),
    target_s: float = typer.Option(
        60.0, "--target-s", help="Target reel length when auto-selecting."),
    crossfade_s: float = typer.Option(
        0.5, "--crossfade", help="Cross-fade seconds (0 = hard cuts)."),
    reel_id: str = typer.Option("reel", "--id", help="Output reel id."),
    edl_only: bool = typer.Option(
        False, "--edl-only", help="Write the EDL only; skip ffmpeg render."),
    add: Optional[list[Path]] = typer.Option(
        None, "--add",
        help="v2.1 — add another video run dir to build a multi-clip "
             "SHOOT reel (repeatable). Each run contributes its top "
             "candidates across --target-s.",
    ),
    export: Optional[str] = typer.Option(
        None, "--export",
        help="v2.2 — also re-frame the reel to a delivery preset "
             "(reels | square | wide) with loudness-normalised audio.",
    ),
) -> None:
    """v2.0/v2.1 — Auto-assemble reel candidates into one cut + EDL.

    Single run by default; pass --add <run> (repeatable) to stitch a
    shoot-level reel across multiple clips.
    """
    from pixcull.io.reel_assembly import (
        assemble_from_run, assemble_shoot, export_preset)
    from pixcull.io.video import FFmpegError

    def _maybe_export(result) -> None:
        if not export or not getattr(result, "mp4_path", None):
            return
        try:
            ep = export_preset(result.mp4_path, result.mp4_path.parent, export)
            console.print(f"  Export ({export}): {ep}")
        except (FFmpegError, ValueError) as exc:
            console.print(f"  [yellow]export skipped: {exc}[/yellow]")

    # v2.1-P1-2 — multi-run shoot reel.
    if add:
        try:
            result = assemble_shoot(
                [run_dir, *add], run_dir, target_s=target_s,
                crossfade_s=crossfade_s, reel_id="shoot_reel",
                edl_only=edl_only)
        except (FFmpegError, FileNotFoundError, ValueError) as exc:
            console.print(f"[red]✗ {exc}[/red]")
            raise typer.Exit(code=2)
        console.print(
            f"[green]✓ Shoot reel assembled[/green] — {len(result.clips)} "
            f"clips from {1 + len(add)} runs, {result.duration_s}s")
        console.print(f"  EDL: {result.edl_path}")
        if result.mp4_path:
            console.print(f"  MP4: {result.mp4_path}")
        _maybe_export(result)
        return

    rank_list = None
    if ranks:
        try:
            rank_list = [int(x) for x in ranks.split(",") if x.strip()]
        except ValueError:
            console.print("[red]✗ --ranks must be comma-separated ints[/red]")
            raise typer.Exit(code=2)
    try:
        result = assemble_from_run(
            run_dir, ranks=rank_list, target_s=target_s,
            crossfade_s=crossfade_s, reel_id=reel_id, edl_only=edl_only)
    except (FFmpegError, FileNotFoundError, ValueError) as exc:
        console.print(f"[red]✗ {exc}[/red]")
        raise typer.Exit(code=2)

    console.print(
        f"[green]✓ Reel assembled[/green] — {len(result.clips)} clips, "
        f"{result.duration_s}s")
    console.print(f"  EDL: {result.edl_path}")
    if result.mp4_path:
        console.print(f"  MP4: {result.mp4_path}")
        _maybe_export(result)
    else:
        console.print("  [dim](--edl-only; no MP4 rendered)[/dim]")


@app.command()
def proxy(
    path: Path = typer.Argument(..., exists=True, dir_okay=False,
                                help="A RAW or video file."),
    output: Path = typer.Option(Path("./output"), "--output", "-o",
                                help="Where the ProRes proxy is written."),
    transcoder: Optional[str] = typer.Option(
        None, "--transcoder",
        help="Vendor RAW transcoder, called as `<tool> <in> <out>` "
             "(else PIXCULL_RAW_TRANSCODER)."),
) -> None:
    """v2.1 — Make a ProRes proxy (RAW → guided transcode bridge)."""
    from pixcull.io.raw_proxy import make_proxy, raw_proxy_recipe, needs_proxy
    from pixcull.io.video import FFmpegError

    if needs_proxy(path):
        console.print(f"[yellow]{path.name} is RAW video.[/yellow] "
                      f"{raw_proxy_recipe(path).advice}")
    try:
        out = make_proxy(path, output, transcoder=transcoder)
    except FFmpegError as exc:
        console.print(f"[red]✗ {exc}[/red]")
        raise typer.Exit(code=2)
    console.print(f"[green]✓ proxy → {out}[/green]  (then: pixcull video {out})")


# v0.13.13 — plugin management.
plugins_app = typer.Typer(help="Manage PixCull plugins (v0.13.13).",
                           no_args_is_help=True)
app.add_typer(plugins_app, name="plugins")


@plugins_app.command("list")
def plugins_list() -> None:
    """Show installed plugins + enabled state."""
    from pixcull.plugins import get_registry, load_all
    load_all()
    info = get_registry().info()
    if not info:
        console.print("[yellow]No plugins installed.[/yellow]")
        console.print("Drop a .py file into "
                      "[cyan]~/.pixcull/plugins/[/cyan] then "
                      "[cyan]pixcull plugins reload[/cyan].")
        return
    table = Table(title=f"PixCull plugins ({len(info)})",
                   show_lines=False)
    table.add_column("Name", style="bold")
    table.add_column("Version", style="dim")
    table.add_column("Author", style="dim")
    table.add_column("Status")
    table.add_column("Axes", justify="right")
    table.add_column("Reasons", justify="right")
    table.add_column("Handlers", justify="right")
    for p in info:
        status = "[green]enabled[/green]" if p.enabled else "[dim]disabled[/dim]"
        table.add_row(
            p.name, p.version, p.author or "—", status,
            str(p.n_axes), str(p.n_cull_reasons),
            str(p.n_event_handlers),
        )
    console.print(table)


@plugins_app.command("enable")
def plugins_enable(name: str = typer.Argument(...)) -> None:
    """Mark a plugin as active."""
    from pixcull.plugins import get_registry, load_all
    load_all()
    reg = get_registry()
    if reg.enable(name):
        console.print(f"[green]✓ enabled {name}[/green]")
    else:
        console.print(f"[red]✗ no plugin named {name!r}[/red]")
        raise typer.Exit(code=2)


@plugins_app.command("disable")
def plugins_disable(name: str = typer.Argument(...)) -> None:
    """Mark a plugin as inactive (kept on disk)."""
    from pixcull.plugins import get_registry, load_all
    load_all()
    reg = get_registry()
    if reg.disable(name):
        console.print(f"[yellow]✓ disabled {name}[/yellow]")
    else:
        console.print(f"[red]✗ no plugin named {name!r}[/red]")
        raise typer.Exit(code=2)


@plugins_app.command("reload")
def plugins_reload() -> None:
    """Re-scan + re-register all plugin files."""
    from pixcull.plugins import load_all, get_registry
    n = load_all()
    console.print(f"[green]✓ re-loaded {n} plugin(s)[/green]")
    n_axes = len(get_registry().axes())
    n_reasons = len(get_registry().cull_reasons())
    console.print(
        f"  {n_axes} custom axes · {n_reasons} custom cull reasons "
        f"(enabled only)")


# v2.2-P1-2 — optional learned-model manager.
models_app = typer.Typer(
    help="Pull + locate PixCull's optional learned models (v2.2-P1-2).",
    no_args_is_help=True)
app.add_typer(models_app, name="models")


# --------------------------------------------------------------------------
# v2.48 — MiniMax M3, the primary vision judge
# --------------------------------------------------------------------------

m3_app = typer.Typer(
    help="MiniMax M3 — the cloud vision judge (v2.48).",
    no_args_is_help=True)
app.add_typer(m3_app, name="m3")


@app.command("flag-lift")
def flag_lift(
    labels: Path = typer.Option(..., "--labels", exists=True,
                                help="A blind pass from `pixcull m3 label`."),
    scores: Path = typer.Option(..., "--scores", exists=True,
                                help="scores.csv for the same frames."),
) -> None:
    """Which detector flags are evidence, and which only look like it.

    Every flag in this product asserts "this frame has a defect worth
    your attention". Nothing had ever checked whether the frames a given
    flag fires on are the frames YOU delete.

    Two numbers per flag, and the second is the one that decides:

    * **lift** — cull rate among flagged frames over the base rate.
      Almost every flag passes this, because flags fire on frames whose
      score is already low and a low score already sends them to MAYBE.
    * **marginal** — of the frames the flag ALONE moves off KEEP, how
      many you culled. On the blind set `shadows_clipped` moved 22
      frames and 2 were culls: 9.1%, the base rate exactly. Twenty-two
      second looks, bought nothing.

    Reports intervals, and refuses to judge a flag that fired fewer than
    20 times — a 0.00x lift on four firings is four frames, not a
    verdict.
    """
    import csv as _csv

    from pixcull.config import PixCullConfig
    from pixcull.scoring import decision as _dec
    from pixcull.scoring.flag_lift import MIN_FIRINGS, marginal, measure
    from pixcull.report.review_sheet import load_strata, load_verdicts
    from pixcull.scoring.vlm_eval import _flags_of

    truth = load_verdicts(labels)
    if not truth:
        console.print("[red]No verdicts in that labels file.[/red]")
        raise typer.Exit(1)
    # A stratified pass carries its own inverse-probability weights, and
    # v2.65 made a file that claims stratification without them a refusal
    # rather than a silent uniform average.
    weights = {fn: m["pop"] / m["sampled"]
               for fn, m in (load_strata(labels) or {}).items()
               if isinstance(m, dict) and m.get("sampled")}

    rows, seen = [], set()
    with open(scores, encoding="utf-8-sig", newline="") as fh:
        for r in _csv.DictReader(fh):
            fn = r.get("filename", "")
            if fn not in truth or fn in seen:
                continue
            seen.add(fn)
            rows.append(r)
    if not rows:
        console.print("[red]None of the labelled frames are in that "
                      "scores.csv.[/red]")
        raise typer.Exit(1)

    cfg = PixCullConfig.load()
    triples, quads = [], []
    for r in rows:
        fn = r["filename"]
        try:
            sf = float(r.get("score_final") or 0)
        except (TypeError, ValueError):
            sf = 0.0
        fl = tuple(_flags_of(r))
        w = weights.get(fn, 1.0)
        d, _ = _dec.decide(sf, list(fl), cfg, "standard",
                           scene=str(r.get("scene") or ""),
                           vlm_authority="off")
        triples.append((fl, truth[fn], w))
        quads.append((fl, truth[fn], d.value, w))

    stats = measure(triples)
    base = next(iter(stats.values())).base_rate if stats else 0.0
    console.print(f"[dim]{len(rows)} labelled frames · base cull rate "
                  f"{base:.1%} · flags judged at >= {MIN_FIRINGS} "
                  f"firings[/dim]")
    t = Table()
    for c in ("flag", "fired", "lift", "95% CI", "marginal", "of which culls",
              "verdict"):
        t.add_column(c, justify="right" if c != "flag" else "left")
    for f, st in stats.items():
        mg = marginal(quads, f, base)
        lo, hi = st.lift_ci
        t.add_row(f, str(st.n_raw), f"{st.lift:.2f}x",
                  f"[{lo:.2f}, {hi:.2f}]",
                  f"{mg.n_changed}", f"{mg.n_changed_culls}",
                  st.verdict)
    console.print(t)
    console.print(
        "[dim]`marginal` counts only the frames this flag alone moves off "
        "KEEP. A flag whose marginal cull rate matches the base rate is "
        "buying second looks and returning nothing.[/dim]")


@app.command("calibrate")
def calibrate(
    labels: Path = typer.Option(..., "--labels", exists=True,
                                help="A blind pass from `pixcull m3 label`."),
    scores: Path = typer.Option(..., "--scores", exists=True,
                                help="scores.csv from `pixcull run` on the "
                                     "same frames."),
    write: bool = typer.Option(False, "--write",
                               help="Save the profile. Without this the "
                                    "command only reports what it would do."),
    out: Path = typer.Option(None, "--out",
                             help="Profile path (default: "
                                  "~/.pixcull/personal_profile.json)."),
) -> None:
    """Fit the keep/cull boundary to YOUR eye, from a blind pass.

    The rule stack ships one threshold for everybody. Measured against a
    blind pass on a real shoot it culled 53 of 150 frames while the
    photographer culled 10 — over-culling by 5.3x. A threshold that wrong
    for one photographer is not a bug in the detectors, it is a constant
    standing in for a preference.

    Reads the labels you produced blind, fits the shift, and REPORTS
    before it writes: how far the boundary moves, how many frames change
    decision, and what happens to the frames you actually wanted deleted.
    A calibration that cannot show its own effect is a badge.
    """
    import csv as _csv
    import json as _json

    from pixcull.config import PixCullConfig
    from pixcull.scoring.decision import decide
    from pixcull.scoring.personalized import (
        MIN_ANNS_FOR_PERSONALIZATION, profile_from_preferences, save_profile,
    )
    from pixcull.scoring.vlm_eval import _flags_of, load_labels

    lab = load_labels(Path(str(labels)).expanduser())
    raw = _json.loads(Path(str(labels)).expanduser().read_text("utf-8"))
    provenance = (raw.get("selection") or "") if isinstance(raw, dict) else ""
    if provenance != "blind":
        console.print(
            f"[red]{labels.name} is not a blind pass[/red] "
            f"(selection={provenance or 'unknown'!r}). Fitting a threshold "
            f"to labels formed while a verdict was on screen calibrates you "
            f"to the rule stack — this project has done that once already, "
            f"and was off by 3.1x. Build one with `pixcull m3 label`.")
        raise typer.Exit(code=1)

    with open(scores, encoding="utf-8-sig", newline="") as fh:
        rows = [r for r in _csv.DictReader(fh)
                if (r.get("filename") or "").strip() in lab]
    if not rows:
        console.print("[red]No overlap[/red] between the labels and the "
                      "scores file — are they the same frames?")
        raise typer.Exit(code=1)

    cfg = PixCullConfig.load()

    def _truth(r):
        return lab[(r.get("filename") or "").strip()]["manual_label"]

    def _decide_with(r, shift):
        try:
            sf = float(r.get("score_final") or 0)
        except (TypeError, ValueError):
            sf = 0.0
        d, _ = decide(sf, _flags_of(r), cfg, "standard",
                      scene=str(r.get("scene") or ""), personal_shift=shift)
        return d.value

    # --- fit ----------------------------------------------------------
    scene_counts: dict = {}
    axis_sum: dict = {"keep": {}, "cull": {}}
    axis_n: dict = {"keep": 0, "cull": 0}
    AXES = ("technical", "subject", "composition", "light", "moment",
            "aesthetic")
    for r in rows:
        t = _truth(r)
        sc = scene_counts.setdefault(str(r.get("scene") or "—"),
                                     {"keep": 0, "maybe": 0, "cull": 0})
        sc[t] = sc.get(t, 0) + 1
        if t in axis_n:
            axis_n[t] += 1
            for a in AXES:
                try:
                    axis_sum[t][a] = axis_sum[t].get(a, 0.0) + float(
                        r.get(f"rubric_{a}_stars") or 0)
                except (TypeError, ValueError):
                    pass
    # v3.99.1 — what the machine keeps of these same frames, unshifted:
    # the shift is measured against it, not against a fixed 65%.
    before = {r["filename"]: _decide_with(r, 0.0) for r in rows}
    prefs = {
        "user_id": "local",
        "total_human_annotations": len(rows),
        "scene_decision_counts": scene_counts,
        "avg_rubric_when": {
            k: {a: v / max(axis_n[k], 1) for a, v in axis_sum[k].items()}
            for k in ("keep", "cull")},
        "label_provenance": "blind",
        "machine_keep_rate": sum(v == "keep" for v in before.values()) / len(rows),
    }
    prof = profile_from_preferences(prefs)
    shift = prof.keep_threshold_shift

    # --- report -------------------------------------------------------
    after = {r["filename"]: _decide_with(r, shift) for r in rows}
    truth = {r["filename"]: _truth(r) for r in rows}
    changed = [f for f in before if before[f] != after[f]]

    def _cull_recall(dec):
        want = [f for f in truth if truth[f] == "cull"]
        hit = [f for f in want if dec[f] == "cull"]
        return len(hit), len(want)

    def _over_cull(dec):
        return sum(1 for f in dec if dec[f] == "cull")

    t = Table(title=f"calibration on {len(rows)} blind-labelled frames")
    t.add_column("", style="bold")
    t.add_column("before", justify="right")
    t.add_column("after", justify="right")
    b_hit, n_want = _cull_recall(before)
    a_hit, _ = _cull_recall(after)
    t.add_row("keep threshold shift", "0.000", f"{shift:+.3f}")
    t.add_row("frames the rule culls", str(_over_cull(before)),
              str(_over_cull(after)))
    t.add_row(f"of your {n_want} culls, found", str(b_hit), str(a_hit))
    t.add_row("decisions changed", "—", str(len(changed)))
    console.print(t)
    console.print(f"[dim]you culled {sum(1 for v in truth.values() if v == 'cull')}"
                  f" of {len(rows)}; you keep {prof.keep_rate:.0%} of these frames "
                  f"and the machine keeps {prof.machine_keep_rate:.0%}, which is "
                  f"what the shift is measured against[/dim]")

    if len(rows) < MIN_ANNS_FOR_PERSONALIZATION:
        console.print(f"[yellow]{len(rows)} frames — a profile needs "
                      f"{MIN_ANNS_FOR_PERSONALIZATION}.[/yellow] Label more "
                      f"before writing one.")
        raise typer.Exit(code=1)

    # v2.59 — when the threshold cannot help, say WHY and name what can.
    #
    # A shift moves the score boundary. It cannot touch a hard cull,
    # because those fire on flags regardless of score. Measured on the
    # first real calibration: all 53 of the rule's culls were
    # flag-driven and none came from the threshold, so a -0.080 shift
    # moved 26 decisions and changed neither the over-culling nor the
    # recall. Reporting only "this fit does nothing" would leave the
    # photographer with a negative result and no next step.
    from pixcull.scoring.decision import _HARD_CULL_FLAGS_FOR_REPORT
    flag_culls, thresh_culls = 0, 0
    proposals: list = []
    per_flag: dict = {}
    n_cull_truth = sum(1 for v in truth.values() if v == "cull")
    for r in rows:
        fn = r["filename"]
        fl = set(_flags_of(r))
        hard = fl & _HARD_CULL_FLAGS_FOR_REPORT
        # v2.68 — a hard flag no longer produces CULL, it produces MAYBE.
        # What this loop looks for is "the flag decided this frame, not
        # the score", and that is still exactly what happened; only the
        # verdict it lands on changed. Keying on CULL alone made the
        # exemption proposal silently unreachable the moment the policy
        # flipped: still documented, still tested, and never firing again.
        if hard and before[fn] != "keep":
            flag_culls += 1
        elif before[fn] == "cull":
            thresh_culls += 1
        for f in fl:
            seen, hits = per_flag.get(f, (0, 0))
            per_flag[f] = (seen + 1, hits + (truth[fn] == "cull"))

    if flag_culls and not thresh_culls:
        console.print(
            f"[yellow]The threshold cannot help here.[/yellow] All "
            f"{flag_culls} of the rule's non-keep verdicts fire on hard "
            f"flags, which a score shift does not touch; none came from "
                f"the boundary.")
        base = n_cull_truth / max(len(rows), 1)
        worst = sorted(
            ((f, n, h) for f, (n, h) in per_flag.items() if n >= 5),
            key=lambda x: (x[2] / x[1]))
        # v2.60 — propose per-scene exemptions from the labels, with an
        # evidence bar. Naming a bad flag is only half an answer; the
        # actionable unit is (flag, scene), because `no_clear_subject` is
        # meaningless for a landscape and load-bearing for a portrait.
        #
        # MIN_FIRINGS is the whole guard. This project has drawn a
        # confident conclusion from a handful of rows more than once, and
        # a scene that fired three times says nothing about a scene.
        MIN_FIRINGS = 8
        by_scene: dict = {}
        for r in rows:
            fn = r["filename"]
            for f in _flags_of(r):
                if f not in _HARD_CULL_FLAGS_FOR_REPORT:
                    continue
                k = (f, str(r.get("scene") or "—"))
                seen, hits = by_scene.get(k, (0, 0))
                by_scene[k] = (seen + 1, hits + (truth[fn] == "cull"))
        for (f, sc), (n, h) in sorted(by_scene.items(),
                                      key=lambda kv: -kv[1][0]):
            if n < MIN_FIRINGS:
                continue
            # v2.63 — only propose what would actually change something.
            #
            # This counted FIRINGS, not culls caused. A flag can appear in
            # `flags` while already being exempt for that scene, so the
            # first version proposed `no_clear_subject in wildlife` (in
            # the shipped tolerant set since V18) and `in unknown` (added
            # in v2.60). Advising someone to do what is already done is
            # the report's own version of advertised-but-unreachable.
            #
            # v2.68 — "would change something" is asked by comparing the
            # flagged verdict against the UNFLAGGED one, not by testing
            # it against the literal string "cull". The first version
            # wrote the intent as a value, and the day flags stopped
            # culling and started demoting, this line silently skipped
            # every candidate: the proposal survived its own tests and
            # never fired again. The same mistake, in the same file, in
            # the same feature, twice.
            d_now, _ = decide(0.9, [f], cfg, "standard", scene=sc)
            d_clean, _ = decide(0.9, [], cfg, "standard", scene=sc)
            if d_now is d_clean:
                continue        # already exempt here; nothing to propose
            if h == 0:
                proposals.append((f, sc, n, h, "never"))
            elif base > 0 and (h / n) / base < 0.5:
                proposals.append((f, sc, n, h, f"{(h/n)/base:.1f}x"))
        if proposals:
            console.print("[cyan]proposed exemptions[/cyan] "
                          f"(>= {MIN_FIRINGS} firings, culled far below "
                          f"your {base:.1%} baseline):")
            for f, sc, n, h, why in proposals:
                console.print(f"    {f} in {sc:14s} fired {n:3d}, you culled "
                              f"{h:2d}  [{why}]")
            console.print("[dim]These are proposals, not a fit — a scene "
                          "that fired a handful of times says nothing about "
                          "the scene. Widen the pass before acting.[/dim]")

        if worst and base > 0:
            console.print("[dim]flags that fire often and predict your culls "
                          "poorly (baseline "
                          f"{base:.1%}):[/dim]")
            for f, n, h in worst[:3]:
                lift = (h / n) / base
                console.print(f"[dim]    {f:24s} fired {n:3d}, of those you "
                              f"culled {h:2d}  ({h/n:5.1%}, {lift:.1f}x)[/dim]")
            console.print("[dim]A flag under 1.0x is costing you frames it "
                          "cannot justify. Scene exemptions live in "
                          "decision.py's hard_cull set.[/dim]")
    elif a_hit <= b_hit and _over_cull(after) >= _over_cull(before):
        console.print("[yellow]This fit finds no more of your culls and "
                      "culls no less.[/yellow] Writing it would change the "
                      "boundary for nothing.")

    if not write:
        console.print("[dim]Report only. `--write` saves the profile.[/dim]")
        return
    # v2.60.1 — the proposals are the point of writing at all now, so
    # they travel with the profile. Global defaults stay untouched: one
    # shoot is evidence about one shoot.
    learned: dict = {}
    for f, sc, _n, _h, _why in proposals:
        learned.setdefault(f, [])
        if sc not in learned[f]:
            learned[f].append(sc)
    prof.scene_exemptions = learned
    if learned:
        console.print(f"[dim]writing {sum(len(v) for v in learned.values())} "
                      f"scene exemption(s) into the profile[/dim]")
    dest = Path(str(out)).expanduser() if out else (
        Path.home() / ".pixcull" / "personal_profile.json")
    dest.parent.mkdir(parents=True, exist_ok=True)
    save_profile(prof, dest)
    console.print(f"[green]written[/green] {dest} "
                  f"(provenance=blind, n={len(rows)})")


@m3_app.command("doctor")
def m3_doctor(
    image: Path = typer.Option(None, "--image",
                               help="A photo to probe image input with."),
    video: Path = typer.Option(None, "--video",
                               help="A short clip (<50 MB) to probe video "
                                    "input with. Without this, the video "
                                    "content-part shape stays unverified "
                                    "and score_video() will refuse to run."),
    save: bool = typer.Option(True, "--save/--no-save",
                              help="Record findings to "
                                   "~/.pixcull/m3_capabilities.json"),
) -> None:
    """Make real calls to M3 and report what the endpoint actually accepts.

    Every failure mode in this integration is silent: a stale endpoint,
    a stale model string, an expired key and a wrong video content-part
    all surface identically — as ``verdict.error`` on every row — so a
    run of 3000 nulls reads exactly like a run that worked.  This command
    is the loud version.

    It also settles the one thing the vendor docs would not tell us: which
    JSON encoding of a video content part the live endpoint accepts.  It
    tries each candidate and records the winner.
    """
    from pixcull.scoring.m3 import (
        BASE_URL, MODEL, api_key_from_env, capability_path,
        probe_capabilities, save_capabilities,
    )

    key = api_key_from_env()
    if not key:
        console.print(
            "[red]No MiniMax key found.[/red]\n"
            "PixCull reads it from the environment or the macOS keychain — "
            "never from the repo.\n\n"
            "  export MINIMAX_API_KEY=…            (this shell only)\n"
            "  security add-generic-password -a \"$USER\" \\\n"
            "      -s MINIMAX_API_KEY -w           (persistent, prompts you)\n")
        raise typer.Exit(code=2)

    console.print(f"[dim]endpoint[/dim] {BASE_URL}   [dim]model[/dim] {MODEL}")
    caps = probe_capabilities(key, image, video)

    table = Table(title="M3 capability probe")
    table.add_column("Capability", style="bold")
    table.add_column("Result")

    def _row(label: str, detail: object, skipped_hint: str = "") -> None:
        if detail is None:
            table.add_row(label, f"[dim]not probed — {skipped_hint}[/dim]")
        elif detail == "ok":
            table.add_row(label, "[green]ok[/green]")
        else:
            table.add_row(label, f"[red]{detail}[/red]")

    _row("auth + model string", caps.get("text"))
    # The failure the owner actually hits. Printing a raw 402 next to a
    # raw 401 leaves them to work out which of two opposite fixes applies.
    from pixcull.scoring.m3 import explain_api_error
    _hint = explain_api_error(Exception(str(caps.get("text") or "")))
    _row("json_object output", caps.get("json_object"))
    _row("image input", caps.get("image"), "pass --image <photo>")

    shape = caps.get("video_part_shape")
    if not caps.get("video_attempts"):
        table.add_row("video input",
                      "[dim]not probed — pass --video <clip.mp4>[/dim]")
    elif shape:
        table.add_row("video input", f"[green]ok[/green] — shape: {shape}")
    else:
        table.add_row("video input", "[red]no candidate shape accepted[/red]")
    console.print(table)

    for name, detail in (caps.get("video_attempts") or {}).items():
        if detail != "ok":
            console.print(f"  [dim]video shape {name}: {detail}[/dim]")

    if _hint:
        console.print(f"\n[yellow]{_hint}[/yellow]")
    if save:
        save_capabilities(caps)
        console.print(f"[dim]saved → {capability_path()}[/dim]")

    # Exit non-zero when the load-bearing capability failed, so this is
    # usable as a pre-flight check in a script.
    if caps.get("text") != "ok":
        raise typer.Exit(code=1)


@m3_app.command("consent")
def m3_consent(
    grant: bool = typer.Option(False, "--grant",
                               help="Record that you agree to upload."),
    revoke: bool = typer.Option(False, "--revoke",
                                help="Withdraw it. Cloud judging then "
                                     "refuses to run until re-granted."),
) -> None:
    """Show, grant or withdraw permission to upload photos to MiniMax.

    v2.50 ships cloud judging on by default. That is defensible only if
    the first upload is something you chose — wedding and commercial
    contracts routinely forbid third-party cloud processing of client
    images, and the person who signed one cannot find out afterwards.
    """
    from pixcull.scoring.m3 import (
        CONSENT_NOTICE, consent_path, grant_consent, has_consent,
        revoke_consent,
    )

    if revoke:
        console.print("[green]Withdrawn.[/green] Cloud judging will refuse "
                      "to run; `--vlm-mode off` is unaffected."
                      if revoke_consent() else
                      "[dim]Nothing on file to withdraw.[/dim]")
        return
    if grant:
        console.print(CONSENT_NOTICE)
        p = grant_consent()
        console.print(f"[green]Recorded[/green] → {p}\n"
                      f"[dim]Withdraw at any time: "
                      f"pixcull m3 consent --revoke[/dim]")
        return

    if has_consent():
        console.print(f"[green]Granted.[/green] {consent_path()}")
    else:
        console.print(CONSENT_NOTICE)
        console.print("[yellow]Not granted.[/yellow] Cloud judging will "
                      "refuse to run.\n  pixcull m3 consent --grant")


@m3_app.command("eval")
def m3_eval(
    labels: Path = typer.Option(..., "--labels", exists=True,
                                help="Your corrected label sheet — a CSV "
                                     "with `filename` and `manual_label`."),
    scores: Path = typer.Option(None, "--scores", exists=True,
                                help="scores.csv with `path` + detector "
                                     "metrics. Defaults to --labels when "
                                     "that file carries them itself."),
    limit: int = typer.Option(None, "--limit",
                              help="Evaluate only the first N rows — use "
                                   "this to sanity-check cost first."),
    out: Path = typer.Option(Path("docs/M3-EVAL.md"), "--out",
                             help="Where to write the report."),
    vertical: str = typer.Option(None, "--vertical"),
    review: list[Path] = typer.Option(None, "--review", exists=True,
                                      help="A saved `pixcull m3 review` "
                                           "result. Your verdicts override "
                                           "the label sheet — which is the "
                                           "whole point: a label set that "
                                           "never contradicts the rule stack "
                                           "cannot rank it against anything. "
                                           "Repeatable: pass --review once "
                                           "per review pass and they merge."),
    dry_run: bool = typer.Option(False, "--dry-run",
                                 help="Check the join, the photo paths and "
                                      "the estimated cost — without calling "
                                      "M3 or spending anything."),
) -> None:
    """Measure whether M3 actually decides better than the rule stack.

    This is the gate in front of the positioning rewrite. v2.48 built a
    judge that CAN decide; nothing showed it decides WELL, and rewriting
    the product's public promises on an unmeasured assumption is a bet.

    The report's headline is a verdict, and it is allowed to say no.
    """
    import csv as _csv

    from pixcull.config import PixCullConfig
    from pixcull.scoring.m3 import (
        MODEL, VerdictCache, api_key_from_env, default_cache_path,
    )
    from pixcull.scoring.vlm_eval import evaluate, load_labels, render_report
    from pixcull.scoring.vlm_judge import make_minimax_judge

    key = api_key_from_env()
    # v2.65 (moved before the key check in v2.65.1) — a stratified label file must arrive with its weights.
    #
    # `--labels blind4-review.json` declared `selection: "stratified"`
    # and the eval scored it unweighted, because the strata lived in a
    # side file nothing knew to read. The result came from a
    # deliberately over-sampled tail and said so nowhere. Refusing is
    # the only safe answer: a stratified sample scored flat is not
    # approximately right, it is a different question.
    _row_weights: dict[str, float] | None = None
    if str(labels).lower().endswith(".json"):
        from pixcull.report.review_sheet import load_selection, load_strata
        if load_selection(labels) == "stratified":
            _st = load_strata(labels)
            if not _st:
                console.print(
                    f"[red]{Path(labels).name} says its sample is "
                    f"stratified but carries no strata.[/red] Scoring it "
                    f"flat would weight an over-sampled tail as if it "
                    f"were the corpus. Rebuild the batch with a version "
                    f"that records them, or pass a census instead.")
                raise typer.Exit(code=1)
            _row_weights = {fn: m["pop"] / m["sampled"]
                            for fn, m in _st.items()
                            if m.get("sampled")}
            console.print("[dim]stratum weights from "
                          f"{Path(labels).name}: " + ", ".join(
                              f"{s} ×{p/n:.2f}" for s, (p, n) in
                              sorted({m["stratum"]: (m["pop"], m["sampled"])
                                      for m in _st.values()}.items())) +
                          "[/dim]")
    # v3.94.2 — loaded before the review passes, which write into it. It
    # used to be loaded after them, so any --review raised
    # UnboundLocalError before a single verdict was read.
    lab = load_labels(labels)
    if not lab:
        console.print(f"[red]{labels} has no rows with a manual_label.[/red] "
                      "An unlabelled row cannot make anyone right or wrong.")
        raise typer.Exit(code=2)

    # v2.53.2 — repeatable. As a single Option this silently kept only the
    # LAST --review: passing both review passes threw the first one's
    # judgements away and reported a smaller, quieter number as if it were
    # the whole evidence base.
    reviewed_fns: set[str] = set()
    # Biased unless every pass says otherwise — see load_selection().
    review_selection = "all"
    if review:
        from pixcull.report.review_sheet import load_selection, load_verdicts
        applied, seen = 0, {}
        sels = {load_selection(s) for s in review}
        review_selection = (sels.pop() if len(sels) == 1
                            and sels <= {"random", "stratified"}
                            else "disagreements")
        for src in review:
            for fn, verdict in load_verdicts(src).items():
                # The same frame judged twice, differently, is the reviewer
                # contradicting themselves. Silently taking the later file
                # would bury that; it is worth their attention.
                if fn in seen and seen[fn][1] != verdict:
                    console.print(
                        f"[yellow]conflict:[/yellow] {fn} — "
                        f"{seen[fn][0].name} says {seen[fn][1]}, "
                        f"{src.name} says {verdict}; using {verdict}")
                seen[fn] = (src, verdict)
                if fn in lab:
                    # Independent whether or not it CHANGED the label: a
                    # frame you looked at and confirmed is still your
                    # judgement, not the rule stack's echo.
                    reviewed_fns.add(fn)
                if fn in lab and lab[fn].get("manual_label") != verdict:
                    lab[fn] = {**lab[fn], "manual_label": verdict}
                    applied += 1
        console.print(f"[dim]review: {applied} label(s) replaced by your "
                      f"own verdict, from {len(review)} pass(es)[/dim]")
    if not key:
        console.print("[red]No MiniMax key.[/red] "
                      "See `pixcull m3 doctor` for how to supply one.")
        raise typer.Exit(code=2)

    src = scores or labels
    with open(src, encoding="utf-8-sig", newline="") as fh:
        rows = list(_csv.DictReader(fh))

    n_join = sum(1 for r in rows if (r.get("filename") or "").strip() in lab)
    console.print(f"[dim]{len(lab)} labelled · {len(rows)} scored · "
                  f"{n_join} joined[/dim]")
    if not n_join:
        console.print("[red]Nothing joined on `filename`.[/red] The label "
                      "sheet and the scores file describe different shoots.")
        raise typer.Exit(code=2)
    if not any(r.get("path") for r in rows):
        console.print("[yellow]No `path` column — M3 cannot be shown the "
                      "photos.[/yellow] Pass --scores pointing at a run's "
                      "scores.csv.")
        raise typer.Exit(code=2)

    # v2.49 — verify before spending. A 608-row run that dies on row 3
    # because the photos moved has still been billed for rows 1 and 2,
    # and the failure mode looks identical to "the model had no opinion".
    live = sum(1 for r in rows
               if r.get("path") and Path(str(r["path"])).exists())
    console.print(f"[dim]{live}/{n_join} joined rows have a readable photo"
                  f"[/dim]")
    if not live:
        console.print(
            "[red]None of the photos are where the CSV says they are.[/red] "
            "Paths go stale when a drive remounts under a different name or "
            "a /tmp working copy is cleared — fix the paths, not the eval.")
        raise typer.Exit(code=2)
    todo = min(live, limit) if limit else live
    # v2.49.2 — measured, not assumed. The first estimate used 150 output
    # tokens; M3 is a reasoning model and actually spends ~1400 (it thinks
    # inside <think> before answering), so the real per-photo rate is
    # roughly 4x what was first assumed. Under-quoting a bill by 4x is
    # worse than not quoting it.
    est = todo * 0.021
    console.print(f"[dim]≈{todo} calls, ≈¥{est:.2f}, "
                  f"≈{todo / 200 * 60:.0f}s at the 200 RPM limit[/dim]")
    if dry_run:
        console.print("[green]Dry run — nothing was sent.[/green] "
                      "Drop --dry-run to measure for real.")
        return

    judge = make_minimax_judge(key)
    judge._cache = VerdictCache(default_cache_path())
    res = evaluate(rows, lab, judge, PixCullConfig.load(),
                   vertical=vertical, limit=limit,
                   row_weights=_row_weights,
                   selection="stratified" if _row_weights else "all",
                   progress=lambda n, t, fn: (
                       console.print(f"[dim]{n}/{t} {fn}[/dim]")
                       if n % 25 == 0 or n == t else None))

    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(render_report(res, labels_path=str(labels.name),
                                 model=MODEL), encoding="utf-8")

    table = Table(title="vlm_authority — three modes, same rows")
    table.add_column("", style="bold")
    table.add_column("off (rule)", justify="right")
    table.add_column("rescue", justify="right")
    table.add_column("primary", justify="right")
    for label in ("keep", "cull"):
        r, s, v = (res.rule.get(label), res.rescue.get(label),
                   res.vlm.get(label))
        table.add_row(f"{label} F1", f"{r.f1:.3f}" if r else "—",
                      f"{s.f1:.3f}" if s else "—",
                      f"{v.f1:.3f}" if v else "—")
    table.add_row("macro F1", f"{res.rule_macro_f1:.3f}",
                  f"{res.rescue_macro_f1:.3f}", f"{res.vlm_macro_f1:.3f}")
    console.print(table)
    # v2.56.1 — on EVERY path, not just the `--review` one.
    #
    # v2.55 gated the verdict on a bootstrap interval, then wired
    # compute_cis() only into the reviewed-subset branch. A run driven by
    # `--labels blind.json` therefore printed "SHIP `vlm_authority=
    # rescue`" with no interval computed at all — the exact contradiction
    # v2.55 existed to remove, still live one branch over. Both of that
    # run's intervals spanned zero.
    _print_cis(res)
    console.print(f"\n[bold]{res.verdict}[/bold]\n")

    # v2.54 — the same three modes on the rows the owner actually judged.
    #
    # The full-set table above is still ~87% circular: only the reviewed
    # filenames carry a label that can disagree with the rule stack, and
    # on every other row the rule's own decision IS the answer key, so a
    # model is scored as wrong for changing anything. That is not a
    # rounding error — it is the difference between "rescue loses" and
    # "rescue wins", and reporting only the first would have sent the
    # product the wrong way on the strength of a rigged denominator.
    if reviewed_fns:
        # A stratified sample is biased ON PURPOSE and by a known amount,
        # which is the only kind of bias you can subtract back out. Each
        # row stands for (stratum population / stratum sampled) rows of
        # the corpus, so the estimate is unbiased for the corpus rather
        # than for the sample. Computed here, from the population, rather
        # than trusted from the verdict file: the sheet knows what it
        # sampled, it does not know what it sampled FROM.
        weights = None
        if review_selection == "stratified":
            from pixcull.scoring.decision import decide as _decide
            from pixcull.scoring.vlm_eval import _flags_of as _fl
            _cfg = PixCullConfig.load()

            def _stratum(r):
                try:
                    f = float(r.get("score_final") or 0)
                except (TypeError, ValueError):
                    f = 0.0
                d, _ = _decide(f, _fl(r), _cfg, "standard",
                               scene=str(r.get("scene") or ""))
                return d.value

            pop, samp, of = {}, {}, {}
            for r in rows:
                fn_ = (r.get("filename") or "").strip()
                if fn_ not in lab:
                    continue
                st = _stratum(r)
                pop[st] = pop.get(st, 0) + 1
                of[fn_] = st
                if fn_ in reviewed_fns:
                    samp[st] = samp.get(st, 0) + 1
            weights = {fn_: pop[st] / samp[st]
                       for fn_, st in of.items()
                       if fn_ in reviewed_fns and samp.get(st)}
            console.print("[dim]stratum weights: " + ", ".join(
                f"{st} {samp[st]}/{pop[st]}→×{pop[st]/samp[st]:.2f}"
                for st in sorted(samp)) + "[/dim]")
        sub = evaluate(rows, lab, judge, PixCullConfig.load(),
                       vertical=vertical, only=reviewed_fns,
                       selection=review_selection, row_weights=weights)
        t2 = Table(title=f"same modes, {sub.n_scored} independently "
                         f"reviewed rows only")
        t2.add_column("", style="bold")
        for c in ("off (rule)", "rescue", "primary"):
            t2.add_column(c, justify="right")
        for label in ("keep", "cull"):
            r, s, v = (sub.rule.get(label), sub.rescue.get(label),
                       sub.vlm.get(label))
            t2.add_row(f"{label} F1", f"{r.f1:.3f}" if r else "—",
                       f"{s.f1:.3f}" if s else "—",
                       f"{v.f1:.3f}" if v else "—")
        t2.add_row("macro F1", f"{sub.rule_macro_f1:.3f}",
                   f"{sub.rescue_macro_f1:.3f}", f"{sub.vlm_macro_f1:.3f}")
        console.print(t2)
        console.print(
            f"[dim]{sub.n_scored} of {res.n_scored} rows carry a label you "
            f"formed independently. On the other "
            f"{res.n_scored - sub.n_scored} the rule stack's own decision "
            f"is the answer key, so any change scores as an error.[/dim]")
        # v2.55 — the point estimate has been wrong three times here
        # (circular labels, disagreement-selected sample, no cull ground
        # truth). Each time it was one confident number that said nothing
        # about its own stability. Resample before believing it.
        _print_cis(sub)
        console.print(f"\n[bold]{sub.verdict}[/bold]\n")
    console.print(
        f"[yellow]{res.n_overrides} hard-cull override(s) need your eyes[/] — "
        f"evidence fusion stands or falls on whether they were right.")
    console.print(f"[dim]report → {out}[/dim]")


@m3_app.command("review")
def m3_review(
    labels: Path = typer.Option(..., "--labels", exists=True),
    scores: Path = typer.Option(..., "--scores", exists=True),
    out: Path = typer.Option(Path("~/pixcull_review.html"), "--out"),
    only: str = typer.Option("overrides", "--only",
                             help="'overrides' — frames M3 rescued from a "
                                  "hard cull (the highest-signal set) | "
                                  "'disagreements' — every row the two "
                                  "systems decided differently | 'random' — "
                                  "an unbiased sample of ALL rows, agreement "
                                  "included. Only 'random' produces labels "
                                  "that can rank the two systems; the other "
                                  "two sample the rule stack exactly where "
                                  "it is weakest | 'stratified' — even "
                                  "coverage of each rule decision, which "
                                  "`m3 eval` reweights back to the corpus. "
                                  "Use this: a uniform sample of a 89%-keep "
                                  "corpus contains too few culls to score "
                                  "one."),
    limit: int = typer.Option(60, "--limit",
                              help="Cap the page. 60 is about as many as "
                                   "anyone reviews carefully in one sitting."),
    serve: bool = typer.Option(True, "--serve/--no-serve",
                               help="Serve the page over loopback and open "
                                    "it, instead of leaving a file:// path "
                                    "whose save button the browser blocks."),
) -> None:
    """Build a page for judging M3 against your own eye.

    This is the mechanism that unblocked the whole M3 evaluation. The
    label set had been reviewed but never CONTRADICTED, so the rule stack
    scored 1.000 against its own answers and no comparison was possible.
    Ten minutes on 18 frames produced the first labels that could tell
    the two systems apart.

    Uses only cached verdicts — a frame M3 has not judged is skipped
    rather than billed, so building the page is free.

    The photos never leave this machine: thumbnails are embedded in a
    local HTML file. Reviewing your own client work should not require
    uploading it anywhere, including to us.
    """
    import csv as _csv

    from pixcull.config import PixCullConfig
    from pixcull.report.review_sheet import write
    from pixcull.scoring.decision import decide
    from pixcull.scoring.m3 import (
        VerdictCache, api_key_from_env, default_cache_path,
    )
    from pixcull.scoring.vlm_eval import _flags_of, load_labels
    from pixcull.scoring.vlm_judge import make_minimax_judge

    cfg = PixCullConfig.load()
    lab = load_labels(labels)
    with open(scores, encoding="utf-8-sig", newline="") as fh:
        rows = list(_csv.DictReader(fh))

    judge = make_minimax_judge(api_key_from_env() or "x" * 8)
    judge._cache = VerdictCache(default_cache_path())
    judge._require_consent = False

    items, no_verdict = [], 0
    for r in rows:
        fn = (r.get("filename") or "").strip()
        p = r.get("path") or ""
        if fn not in lab or not p or not Path(p).exists():
            continue
        v = judge.score(Path(p), scene=str(r.get("scene") or ""), row=r)
        # elapsed_s == 0 marks a cache hit; anything else means we would
        # be paying to build a review page, which is not a trade anyone
        # asked for.
        if v.error or v.elapsed_s > 0:
            no_verdict += 1
            continue
        axes = {k: a.stars for k, a in v.axes.items()}
        try:
            final = float(r.get("score_final") or 0)
        except ValueError:
            final = 0.0
        flags, scene = _flags_of(r), str(r.get("scene") or "")
        m3_dec, reasons = decide(final, flags, cfg, "standard", scene=scene,
                                 vlm_label=v.overall_label, vlm_axes=axes,
                                 vlm_authority="primary")
        rule_dec, _ = decide(final, flags, cfg, "standard", scene=scene)
        rescued = [x for x in reasons if "vlm_kept_despite" in x]
        if only == "overrides" and not rescued:
            continue
        # 'random' keeps agreements on purpose: a sample drawn only from
        # disagreements measures the rule stack solely on the rows it is
        # arguing about, which is a floor rather than an estimate. The
        # rows where both systems already agree are most of the corpus
        # and they are what makes the comparison honest.
        if only == "disagreements" and rule_dec.value == m3_dec.value:
            continue
        items.append({
            "fn": fn, "path": p, "scene": scene, "axes": axes,
            # The stakes differ per direction, so record it: M3 wanting to
            # CULL a rule-keep can destroy a keeper, while a demotion to
            # maybe costs a second look. stratify() covers the first kind
            # in full rather than proportionally.
            "bucket": f"{rule_dec.value}->{m3_dec.value}",
            "a": rule_dec.value, "b": m3_dec.value,
            "a_label": "规则", "b_label": "M3",
            "note": ("推翻了 " + rescued[0].split("(")[1].rstrip(")")
                     if rescued else ""),
            "why": v.overall_rationale,
            # The verdict saved for each answer is that side's actual
            # decision, which varies per row: a keep→maybe demotion
            # records `maybe` when M3 was right, not `keep`.
            "yes_value": m3_dec.value, "no_value": rule_dec.value,
            "yes": f"M3 对了 · {m3_dec.value}",
            "no": f"规则对了 · {rule_dec.value}",
        })
        # An agreement row cannot ask "which one was right" — there is
        # only one answer on offer, so BOTH buttons would record the same
        # verdict and the reviewer could not disagree with anything. The
        # `random` batch is 40% agreements by design (that is what makes
        # it unbiased), so left alone those rows would echo the rule stack
        # straight back into the label set: the exact circularity this
        # sample exists to escape, rebuilt inside it.
        #
        # So the question changes with the row. Keep/cull is also the
        # axis the F1 actually scores; `maybe` is excluded from it.
        if rule_dec.value == m3_dec.value:
            items[-1].update({
                "yes_value": "keep", "no_value": "cull",
                "yes": "留下 · keep", "no": "删掉 · cull",
                "note": f"两边都判 {rule_dec.value}",
            })

    if only == "stratified" and items:
        # Even coverage of each rule-stack decision, NOT proportional.
        # The corpus is 89% keep / 7% cull, so a proportional 40-row
        # sample expects <3 culls — and the owner's actual random pass
        # returned zero SCOREABLE ones, because both sampled culls were
        # judged `maybe`. Without cull ground truth the cull F1 is 0.000
        # for every mode and the comparison cannot run at all.
        #
        # The bias this introduces is exact and therefore removable:
        # `m3 eval` reweights each row by (stratum population / stratum
        # sampled), which is unbiased for the corpus rather than for the
        # sample. That is the whole reason the stratum is recorded.
        import hashlib as _h
        buckets: dict[str, list] = {}
        for it in items:
            buckets.setdefault(it["a"], []).append(it)
        for b in buckets.values():
            b.sort(key=lambda it: _h.sha1(it["fn"].encode()).hexdigest())
        picked, i = [], 0
        while len(picked) < limit and any(buckets.values()):
            for key in sorted(buckets):          # round-robin over strata
                if buckets[key] and len(picked) < limit:
                    picked.append(buckets[key].pop(0))
            i += 1
            if i > limit:
                break
        items = picked
    elif only == "random" and items:
        # Deterministic and seedless: a stable hash of the filename, so
        # the same corpus always yields the same sample and a reviewer can
        # resume a batch. Math.random / random.random would silently pick
        # a different 40 on every rebuild.
        import hashlib as _h
        items.sort(key=lambda it: _h.sha1(
            it["fn"].encode("utf-8")).hexdigest())
        items = items[:limit]
    elif items and len(items) > limit:
        from pixcull.report.review_sheet import stratify
        # keep->cull first (destroying a keeper), then maybe->cull.
        items = stratify(items, limit,
                         priority=("keep->cull", "maybe->cull"))

    if not items:
        console.print("[yellow]Nothing to review.[/yellow] "
                      + (f"{no_verdict} rows had no cached verdict — run "
                         f"`pixcull m3 eval` first." if no_verdict else ""))
        raise typer.Exit(code=1)

    dest = write(
        items, Path(str(out)).expanduser(),
        title={"overrides": f"M3 推翻硬性剔除 · {len(items)} 张待复核",
               "random": f"随机抽样复核 · {len(items)} 张(含两边一致的)",
               "stratified": f"分层抽样复核 · {len(items)} 张(各判决等量)"}
              .get(only, f"M3 与规则分歧 · {len(items)} 张"),
        slug={"overrides": "m3-overrides", "random": "m3-random",
              "stratified": "m3-stratified"}.get(only, "m3-disagreements"),
        selection=(only if only in ("random", "stratified")
                   else "disagreements"),
        yes_key="keep", no_key="cull",
        lede="这些照片本机检测器判定必须剔除,但 M3 <b>在 prompt 里已经读到了"
             "那些实测值</b>,仍然选择保留。<br>「证据融合」成立与否就压在这批"
             "推翻对不对上 —— <b>只有你能判</b>。判完点「保存结果」,"
             "存成 JSON 再喂给 <code>pixcull m3 eval --review</code>。")
    console.print(f"[green]{len(items)} frames[/green] → {dest}")
    if no_verdict:
        console.print(f"[dim]{no_verdict} rows skipped: no cached verdict "
                      f"(building this page never spends money)[/dim]")
    if serve:
        _serve_review_page(dest, REVIEW_PORT, open_browser=True)
    else:
        # Deliberately NOT `open <file>`: that lands the reviewer on a
        # file:// origin where the save button fails silently.
        console.print(f"[dim]pixcull m3 open {dest}[/dim]")


# v2.53.2 — the review page is served, not double-clicked.
#
# Opening it as a `file://` document put the reviewer on an origin where
# Safari blocks blob downloads outright, and where localStorage is
# restricted.  Both failures are silent: the buttons look alive and the
# save button opens its panel, but nothing lands.  Over loopback HTTP the
# page is on an ordinary origin and behaves like any other web page —
# verified end to end in a real browser.
#
# THE PORT IS FIXED ON PURPOSE.  localStorage is keyed by origin, and the
# reviewer's in-progress verdicts are the scarcest input this system has.
# An ephemeral port would hand them a different origin on every run and
# silently show an empty sheet after they had already judged half of it.
REVIEW_PORT = 8731


def _review_server(page: Path, port: int):
    """Build (do not start) the loopback server for one review page."""
    import http.server

    body = Path(page).read_bytes()

    # One file, not the directory.  A review run's folder also holds the
    # label CSVs and the eval input — client data that has no reason to be
    # reachable, even from this machine.
    class _Handler(http.server.BaseHTTPRequestHandler):
        def do_GET(self):                                   # noqa: N802
            if self.path.split("?")[0] not in ("/", "/index.html"):
                self.send_error(404)
                return
            self.send_response(200)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, *a):                          # noqa: N802
            pass

    return http.server.ThreadingHTTPServer(("127.0.0.1", port), _Handler)


def _print_cis(res) -> None:
    """Resample, print, and — via compute_cis — let the verdict use it."""
    from pixcull.scoring.vlm_eval import bootstrap_delta
    res.compute_cis()
    for arm, name in (("vlm", "primary"), ("rescue", "rescue")):
        pt, lo, hi = bootstrap_delta(res, arm)
        spans = lo <= 0 <= hi
        console.print(
            f"[{'yellow' if spans else 'green'}]{name:8s} {pt:+6.1f} pts"
            f"   95% CI [{lo:+.1f}, {hi:+.1f}]"
            + ("  ← spans 0: not distinguishable from no change"
               if spans else "") + "[/]")


def _page_title_on(port: int) -> str:
    """The <title> of whatever already holds the port, for the error.

    Naming the squatter is the whole value: "已判完的那批" turns a
    baffling collision into an obvious one.
    """
    import re
    import urllib.request
    try:
        with urllib.request.urlopen(
                f"http://127.0.0.1:{port}/", timeout=2) as r:
            head = r.read(4096).decode("utf-8", "replace")
    except OSError:
        return ""
    m = re.search(r"<title>([^<]{1,120})</title>", head)
    return f"“{m.group(1).strip()}”" if m else ""


def _serve_review_page(page: Path, port: int, *, open_browser: bool) -> None:
    """Serve exactly one HTML file on loopback until Ctrl-C."""
    import webbrowser

    page = Path(str(page)).expanduser()
    if not page.is_file():
        console.print(f"[red]{page} not found.[/red] Build it first with "
                      f"`pixcull m3 review`.")
        raise typer.Exit(code=1)

    try:
        srv = _review_server(page, port)
    except OSError as exc:
        import errno as _errno
        if exc.errno != _errno.EADDRINUSE:
            raise
        # v2.54.3 — the fixed port makes this collision routine: finish a
        # batch, leave the server up, build the next batch, and the new
        # one cannot bind. Python's own message is `[Errno 48] Address
        # already in use` under forty lines of traceback, which names
        # neither the cause nor the fix.
        #
        # The dangerous outcome is not the crash. It is opening the URL
        # anyway and being served the PREVIOUS batch — already judged,
        # visually identical in structure — and reading that as "the new
        # sample did not build".
        console.print(f"[red]Port {port} is already serving "
                      f"{_page_title_on(port) or 'another page'}.[/red]")
        console.print(
            "[dim]That is almost certainly an earlier `pixcull m3 open` "
            "still running — stop it with Ctrl-C in its terminal, or:[/dim]")
        console.print(f"[dim]    pkill -f 'pixcull m3 open'[/dim]")
        console.print(
            f"[dim]`--port` works too, but a different port is a different "
            f"origin, and localStorage is per-origin: verdicts you record "
            f"there will not appear when you come back to {port}.[/dim]")
        raise typer.Exit(code=1) from None
    url = f"http://127.0.0.1:{srv.server_address[1]}/"
    console.print(f"[green]{page.name}[/green] → {url}")
    console.print("[dim]loopback only; judge, then 保存结果. Ctrl-C when "
                  "done.[/dim]")
    if open_browser:
        webbrowser.open(url)
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        console.print("\n[dim]stopped[/dim]")
    finally:
        srv.server_close()


@m3_app.command("open")
def m3_open(
    page: Path = typer.Argument(Path("~/pixcull_review.html"),
                                help="A page built by `pixcull m3 review`."),
    port: int = typer.Option(REVIEW_PORT, "--port",
                             help="Keep this stable across sessions — "
                                  "localStorage is per-origin, so a "
                                  "different port hides verdicts you have "
                                  "already recorded."),
    open_browser: bool = typer.Option(True, "--open/--no-open"),
) -> None:
    """Serve a review page over loopback and open it in the browser.

    Use this instead of double-clicking the file.  A `file://` page is
    subject to browser restrictions that make the save button fail
    without saying so.
    """
    _serve_review_page(page, port, open_browser=open_browser)


@m3_app.command("label")
def m3_label(
    folder: Path = typer.Option(..., "--folder", exists=True,
                                help="A folder of photographs."),
    out: Path = typer.Option(Path("~/pixcull_blind.html"), "--out"),
    limit: int = typer.Option(150, "--limit"),
    scores: Path = typer.Option(None, "--scores", exists=True,
                                help="Optional run output. If given, the "
                                     "sample is stratified over the rule "
                                     "stack's decisions and `m3 eval` "
                                     "reweights it back to the corpus."),
    serve: bool = typer.Option(True, "--serve/--no-serve"),
) -> None:
    """Label photographs BLIND — no system's opinion on screen.

    Every circular label set this project has produced came from a
    person looking at a decision and agreeing with it. Four times, in
    four disguises, each caught after the fact by a guard written for
    the previous one. A blind pass cannot produce them: the card carries
    the photograph, a serial number and two buttons, and nothing else.

    Costs nothing and needs no scoring first — label, then score, then
    compare. That order is what makes the labels usable as ground truth.
    """
    import hashlib as _h

    from pixcull.report.review_sheet import write

    exts = {".jpg", ".jpeg", ".png", ".JPG", ".JPEG", ".PNG"}
    # `._NAME.JPG` are AppleDouble resource forks, which macOS writes
    # onto every non-HFS volume — exactly the external drives a
    # photographer keeps originals on. They carry a real image suffix and
    # are not images, and one of them aborted a 150-frame build.
    files = sorted(p for p in Path(str(folder)).expanduser().iterdir()
                   if p.suffix in exts and not p.name.startswith("._"))
    if not files:
        console.print(f"[red]No photographs in {folder}.[/red]")
        raise typer.Exit(code=1)

    strata: dict[str, str] = {}
    if scores is not None:
        import csv as _csv

        from pixcull.config import PixCullConfig
        from pixcull.scoring.decision import decide
        from pixcull.scoring.vlm_eval import _flags_of
        cfg = PixCullConfig.load()
        with open(scores, encoding="utf-8-sig", newline="") as fh:
            for r in _csv.DictReader(fh):
                try:
                    sf = float(r.get("score_final") or 0)
                except (TypeError, ValueError):
                    sf = 0.0
                d, _ = decide(sf, _flags_of(r), cfg, "standard",
                              scene=str(r.get("scene") or ""))
                strata[(r.get("filename") or "").strip()] = d.value

    def _key(p: Path) -> str:
        return _h.sha1(p.name.encode("utf-8")).hexdigest()

    if strata:
        buckets: dict[str, list[Path]] = {}
        for p in files:
            buckets.setdefault(strata.get(p.name, "unscored"), []).append(p)
        for b in buckets.values():
            b.sort(key=_key)
        picked: list[Path] = []
        while len(picked) < limit and any(buckets.values()):
            drained = True
            for k in sorted(buckets):
                if buckets[k] and len(picked) < limit:
                    picked.append(buckets[k].pop(0))
                    drained = False
            if drained:
                break
        chosen = picked
        console.print("[dim]strata: " + ", ".join(
            f"{k} {sum(1 for p in chosen if strata.get(p.name) == k)}"
            for k in sorted({strata.get(p.name, "unscored")
                             for p in chosen})) + "[/dim]")
    else:
        chosen = sorted(files, key=_key)[:limit]

    items = [{"fn": p.name, "path": str(p)} for p in chosen]
    dest = write(items, Path(str(out)).expanduser(), blind=True,
                 slug="blind", selection="blind",
                 title=f"盲标 · {len(items)} 张",
                 lede="只有照片。<b>没有任何系统的判决、理由或评分</b> —— "
                      "看到答案的人就不再是独立的答案来源。<br>"
                      "两个按钮:这张你会留还是删。判完存成 JSON,"
                      "再拿去和系统比。")
    console.print(f"[green]{len(items)} frames[/green] → {dest}")
    if serve:
        _serve_review_page(dest, REVIEW_PORT, open_browser=True)
    else:
        console.print(f"[dim]pixcull m3 open {dest}[/dim]")


@m3_app.command("status")
def m3_status() -> None:
    """Show the recorded capabilities, key presence, and today's spend."""
    from pixcull.llm_budget import snapshot
    from pixcull.scoring.m3 import (
        MODEL, api_key_from_env, capability_path, default_cache_path,
        load_capabilities,
    )

    caps = load_capabilities()
    cache = default_cache_path()
    n_cached = 0
    if cache.exists():
        try:
            n_cached = sum(1 for line in cache.open(encoding="utf-8")
                           if line.strip())
        except OSError:
            pass

    table = Table(title="M3 status")
    table.add_column("", style="bold")
    table.add_column("")
    table.add_row("key", "[green]found[/green]" if api_key_from_env()
                  else "[red]missing[/red]")
    table.add_row("model", MODEL)
    table.add_row("probed", caps.get("probed_at")
                  or "[red]never — run `pixcull m3 doctor`[/red]")
    table.add_row("video shape", caps.get("video_part_shape")
                  or "[dim]unverified[/dim]")
    table.add_row("cached verdicts", f"{n_cached} ({cache})")
    try:
        snap = snapshot()
        table.add_row("spend today",
                      f"¥{snap.get('total_today', 0):.2f} / "
                      f"¥{snap.get('cap_yuan', 0):.2f}")
    except Exception:  # noqa: BLE001
        pass
    console.print(table)
    console.print(f"[dim]capabilities → {capability_path()}[/dim]")


@models_app.command("list")
def models_list() -> None:
    """Show the optional-model catalogue + install state."""
    from pixcull.models_manager import list_models
    rows = list_models()
    table = Table(title=f"PixCull optional models ({len(rows)})")
    table.add_column("Name", style="bold")
    table.add_column("Status")
    table.add_column("Size", justify="right", style="dim")
    table.add_column("Used by", style="dim")
    for r in rows:
        if r.installed:
            status = "[green]installed[/green]"
        elif r.spec.published:
            status = "[cyan]available — pull[/cyan]"
        else:
            status = "[dim]unpublished[/dim]"
        size = f"{r.spec.size / 1e6:.1f} MB" if r.spec.size else "—"
        table.add_row(r.spec.name, status, size, r.spec.used_by)
    console.print(table)
    console.print(
        "Cache: [cyan]~/.pixcull/models/[/cyan]  ·  fetch with "
        "[cyan]pixcull models pull <name>[/cyan]")


@models_app.command("pull")
def models_pull(
    name: str = typer.Argument(..., help="Catalogue name, e.g. audio-tagger."),
    force: bool = typer.Option(False, "--force", "-f",
                               help="Re-download even if already cached."),
) -> None:
    """Download + checksum-verify a model into ~/.pixcull/models/."""
    from pixcull.models_manager import pull, ChecksumError, NotPublishedError
    try:
        path = pull(name, force=force)
    except KeyError as exc:
        console.print(f"[red]✗ {exc}[/red]")
        raise typer.Exit(code=2)
    except NotPublishedError as exc:
        console.print(f"[yellow]• {exc}[/yellow]")
        raise typer.Exit(code=3)
    except ChecksumError as exc:
        console.print(f"[red]✗ {exc}[/red]")
        raise typer.Exit(code=4)
    except Exception as exc:  # noqa: BLE001 — network / IO
        console.print(f"[red]✗ download failed: {exc}[/red]")
        raise typer.Exit(code=5)
    console.print(f"[green]✓ {name} → {path}[/green]")


@models_app.command("path")
def models_path(
    name: str = typer.Argument(..., help="Catalogue name, e.g. audio-tagger."),
) -> None:
    """Print a model's local cache path (exit 1 if not installed).

    Scriptable: ``MODEL=$(pixcull models path audio-tagger) && …``.
    """
    from pixcull.models_manager import get_spec, is_installed, resolve_path
    try:
        get_spec(name)
    except KeyError as exc:
        console.print(f"[red]✗ {exc}[/red]")
        raise typer.Exit(code=2)
    print(resolve_path(name))          # plain stdout, no rich markup
    if not is_installed(name):
        raise typer.Exit(code=1)


# v2.4-P0-2 — personal taste profile learned from your own corrections.
personalize_app = typer.Typer(
    help="Learn / show / reset a local taste profile from your keep-cull "
         "corrections (v2.4-P0-2).", no_args_is_help=True)
app.add_typer(personalize_app, name="personalize")

_PROFILE_PATH = Path.home() / ".pixcull" / "personal_profile.json"


#: Why `excluded_reason` left a correction out, in a reader's words.
_LEFT_OUT_WHY = {
    "compare_rejected": "burst siblings rejected in compare (kept as pairs)",
    "synced": "synced from another photographer",
}


@personalize_app.command("learn")
def personalize_learn(
    runs_root: Path = typer.Option(
        Path.home() / ".pixcull" / "runs",
        help="Where your run dirs (annotations.jsonl + scores.csv) live."),
) -> None:
    """Fit a taste profile from your corrections + report held-out
    keep-F1, personalised vs generic."""
    from collections import Counter

    from pixcull.scoring.personal_learn import (
        evaluate, gather_examples_from_runs, learn_profile)
    from pixcull.scoring.personalized import (
        MIN_ANNS_FOR_PERSONALIZATION, save_profile)
    left_out: Counter = Counter()
    exs = gather_examples_from_runs(runs_root, excluded=left_out)
    if not exs:
        console.print(f"[yellow]No corrections found under {runs_root}.[/yellow] "
                      "Cull a batch first (1 / 2 / 3), then re-run.")
        raise typer.Exit(code=1)
    prof = learn_profile(exs)
    save_profile(prof, _PROFILE_PATH)
    ev = evaluate(exs)
    console.print(f"[green]✓ learned from {prof.n_annotations} corrections[/green] "
                  f"→ {_PROFILE_PATH}")
    table = Table(title="Your taste")
    table.add_column("metric")
    table.add_column("value", justify="right")
    table.add_row("keep rate", f"{prof.keep_rate:.0%}")
    table.add_row("threshold shift", f"{prof.keep_threshold_shift:+.3f} ({_shift_basis(prof)})")
    table.add_row("most-cared axis", prof.most_cared_axis or "—")
    # v3.96 — the rule that leaves some corrections out used to do it
    # without a word, so nobody could say how many there were.
    if left_out:
        table.add_row("not learned from", "; ".join(
            f"{_LEFT_OUT_WHY.get(k, k)}: {n}" for k, n in sorted(left_out.items())))
    # v2.83 — an unmeasurable evaluation used to print 0.000 in these
    # three cells, which reads as "measured, personalisation does
    # nothing" and is the opposite of what happened.
    if ev.get("refused"):
        table.add_row("held-out keep-F1", "[yellow]not measured[/yellow]")
        table.add_row("why", ev["refused"])
    else:
        scope = ("across shoots" if ev.get("grouped")
                 else "within one shoot — see note below")
        table.add_row("held-out keep-F1 · generic", f"{ev['generic_f1']:.3f}")
        table.add_row("held-out keep-F1 · personal", f"{ev['personal_f1']:.3f}")
        table.add_row("Δ (personal − generic)", f"{ev['delta']:+.3f}")
        fd = ev.get("fold_deltas") or []
        if fd:
            table.add_row("Δ per held-out fold",
                          f"{min(fd):+.3f} … {max(fd):+.3f} ({len(fd)} folds)")
        if ev.get("generic_cull_recall") is not None:
            table.add_row("held-out cull recall · generic → personal",
                          f"{ev['generic_cull_recall']:.0%} → {ev['personal_cull_recall']:.0%}")
        table.add_row("held out", scope)
    console.print(table)
    # v3.98 — the case keep-F1 hides: a profile that lowers the bar looks
    # better on a keep-heavy set while it stops finding the culls.
    if (not ev.get("refused") and ev.get("generic_cull_recall") is not None
            and ev["delta"] > 0
            and ev["personal_cull_recall"] < ev["generic_cull_recall"]):
        console.print(
            "[yellow]The profile scores higher by keeping more: of the frames "
            "you culled, it finds fewer than the generic decision. That is "
            "not a better reading of your taste.[/yellow]")
    if not ev.get("refused") and not ev.get("grouped"):
        console.print(
            "[dim]Every correction came from one shoot, so the held-out "
            "frames sit beside the ones it learned from — same light, "
            "same day. That figure shows it remembered, not that it "
            "generalises. Cull a second shoot and re-run.[/dim]")
    if not prof.is_active():
        console.print(
            f"[dim]< {MIN_ANNS_FOR_PERSONALIZATION} corrections — the pipeline "
            "treats personalization as inactive until then.[/dim]")


@personalize_app.command("show")
def personalize_show() -> None:
    """Print the current saved taste profile."""
    from pixcull.scoring.personalized import legacy_shift_note, load_profile
    prof = load_profile(_PROFILE_PATH)
    if prof is None:
        console.print("[yellow]No profile yet.[/yellow] Run "
                      "[cyan]pixcull personalize learn[/cyan].")
        raise typer.Exit(code=1)
    console.print(
        f"[bold]Taste profile[/bold] ({prof.n_annotations} corrections) · "
        f"keep {prof.keep_rate:.0%} · shift {prof.keep_threshold_shift:+.3f} "
        f"({_shift_basis(prof)}) · "
        f"cares most about [cyan]{prof.most_cared_axis or '—'}[/cyan]")
    note = legacy_shift_note(prof)
    if note:
        console.print(f"[yellow]{note}[/yellow]")


def _shift_basis(prof) -> str:
    """v3.99.1 — what a profile's shift was measured against, in words."""
    if prof.shift_basis == "machine":
        return f"against the machine's {prof.machine_keep_rate:.0%} keep on the same photos"
    if prof.shift_basis == "none":
        return "no shift: the machine's verdicts on these photos were not available"
    return "against a fixed 65%, written before v3.99.1"


@personalize_app.command("reset")
def personalize_reset() -> None:
    """Delete the saved profile (back to generic scoring)."""
    if _PROFILE_PATH.exists():
        _PROFILE_PATH.unlink()
        console.print("[green]✓ profile reset[/green] — scoring is generic again.")
    else:
        console.print("[dim]No profile to reset.[/dim]")


@app.command(name="dedup-across")
def dedup_across(
    runs: list[Path] = typer.Argument(
        ..., help="Run output dirs, each with embeddings.npz + scores.csv"),
    threshold: float = typer.Option(
        0.92, "--threshold", "-t", help="Cosine floor (0.5–0.999)"),
    output: Optional[Path] = typer.Option(
        None, "--output", "-o", help="Write a JSON report"),
) -> None:
    """Find visually near-duplicate photos that recur ACROSS shoots.

    The cross-session cull: a frame delivered in one shoot that reappears in
    another. Each run dir needs an ``embeddings.npz`` (built by semantic
    search or the near-dup fold); runs without one are skipped with a note.
    """
    import csv
    import json

    import numpy as np

    from pixcull.scoring.near_dup import (
        group_cross_shoot, pick_cross_shoot_heroes)

    shoots: list[tuple[str, list[str], np.ndarray]] = []
    scores: dict[tuple[str, str], float] = {}
    for rd in runs:
        npz = rd / "embeddings.npz"
        if not npz.exists():
            console.print(
                f"[yellow]skip {rd} — no embeddings.npz "
                f"(run semantic search / near-dup first)[/yellow]")
            continue
        data = np.load(npz, allow_pickle=True)
        fns = [str(x) for x in data["filenames"]]
        vecs = np.asarray(data["vectors"], dtype=np.float32)
        sid = rd.parent.name if rd.name == "output" else rd.name
        shoots.append((sid, fns, vecs))
        sc = rd / "scores.csv"
        if sc.exists():
            with open(sc, encoding="utf-8") as fh:
                for row in csv.DictReader(fh):
                    try:
                        scores[(sid, row["filename"])] = float(
                            row.get("score_final") or 0.0)
                    except (ValueError, KeyError, TypeError):
                        pass
    if len(shoots) < 2:
        console.print(
            "[red]Need >=2 runs with embeddings.npz for cross-shoot dedup.[/red]")
        raise typer.Exit(1)

    groups = group_cross_shoot(shoots, threshold=threshold)
    if not groups:
        console.print(
            f"[green]No cross-shoot visual near-dups (threshold {threshold}).[/green]")
        return
    heroes = pick_cross_shoot_heroes(groups, scores)
    table = Table(title=f"Cross-shoot near-dups — {len(groups)} group(s) "
                        f"@ threshold {threshold}")
    table.add_column("#", justify="right")
    table.add_column("keep (hero)")
    table.add_column("duplicates (safe to cull)")
    for i, h in enumerate(heroes, 1):
        hero = f"{h['hero'][0]} / {h['hero'][1]}"
        dups = "\n".join(f"{s} / {f}" for s, f in h["duplicates"])
        table.add_row(str(i), hero, dups)
    console.print(table)
    n_dups = sum(len(h["duplicates"]) for h in heroes)
    console.print(f"[bold]{n_dups} cross-shoot duplicate(s) can be cleaned.[/bold]")

    if output:
        rep = {
            "schema": "pixcull.dedup_across.v1",
            "threshold": threshold,
            "groups": [
                {"hero": list(h["hero"]),
                 "members": [list(m) for m in h["members"]],
                 "duplicates": [list(d) for d in h["duplicates"]]}
                for h in heroes],
        }
        output.write_text(json.dumps(rep, ensure_ascii=False, indent=2),
                          encoding="utf-8")
        console.print(f"[dim]report → {output}[/dim]")


@app.command(name="trim-dupes")
def trim_dupes(
    frames_dir: Path = typer.Argument(
        ..., exists=True, file_okay=False,
        help="Dir of extracted video frames (frame_*.jpg)"),
    max_distance: int = typer.Option(
        6, "--max-distance", "-d", help="dHash Hamming floor for 'same frame'"),
    min_run: int = typer.Option(
        2, "--min-run", help="Min consecutive frames to call a static run"),
    keep: str = typer.Option(
        "first", "--keep", help="first | middle | last — frame kept per run"),
    output: Optional[Path] = typer.Option(
        None, "--output", "-o", help="Write the JSON trim plan"),
) -> None:
    """Find near-static / duplicate frame runs in an extracted-frames dir.

    A locked-off or paused stretch leaves a run of near-identical frames;
    each run collapses to one representative and the rest are reported as
    trim candidates (reported, never deleted — review before acting).
    """
    import json

    from pixcull.scoring.dup_frames import dhash, trim_plan

    exts = {".jpg", ".jpeg", ".png"}
    frames = sorted(p for p in frames_dir.iterdir() if p.suffix.lower() in exts)
    if not frames:
        console.print(f"[red]no frames in {frames_dir}[/red]")
        raise typer.Exit(1)
    ids = [p.name for p in frames]
    hashes = [dhash(p) for p in frames]
    plan = trim_plan(ids, hashes, max_distance=max_distance,
                     min_run=min_run, keep=keep)
    n_drop = len(plan["drop_ids"])
    if not plan["runs"]:
        console.print(
            f"[green]No near-static runs in {len(frames)} frames.[/green]")
        return
    table = Table(title=f"Near-static runs — {len(plan['runs'])} run(s), "
                        f"{n_drop} trimmable / {len(frames)} frames")
    table.add_column("run", justify="right")
    table.add_column("frames")
    table.add_column("keep")
    for i, r in enumerate(plan["runs"], 1):
        span = f"{r['start']}–{r['end']} ({r['end'] - r['start'] + 1})"
        table.add_row(str(i), span, r["keep"])
    console.print(table)
    console.print(
        f"[bold]{n_drop} duplicate frame(s) trimmable[/bold] "
        f"({100 * n_drop // max(1, len(frames))}% of {len(frames)})")
    if output:
        output.write_text(json.dumps(
            {"schema": "pixcull.trim_dupes.v1", "max_distance": max_distance,
             "min_run": min_run, "keep": keep, "n_frames": len(frames), **plan},
            ensure_ascii=False, indent=2), encoding="utf-8")
        console.print(f"[dim]plan → {output}[/dim]")



@app.command()
def serve(
    port: int = typer.Option(8770, help="Preferred port (auto-falls back if busy)"),
    host: str = typer.Option("127.0.0.1",
                             help="Bind address. 0.0.0.0 exposes to the LAN — "
                                  "no auth, only on networks you trust."),
    root: Optional[Path] = typer.Option(
        None, "--root",
        help="Where runs live (default ~/.pixcull/runs for an installed "
             "PixCull, /tmp/pixcull_demo in a dev checkout)"),
    open_browser: bool = typer.Option(True, "--open/--no-open",
                                      help="Open a browser tab on startup"),
) -> None:
    """v2.31 — launch the review workspace (the keyboard-first culling
    grid, lightbox glass box, compare, XMP export).

    Until now this only ran from a git checkout via
    ``python scripts/serve_demo.py``; the server now ships inside the
    package, so a ``pip install pixcull`` user gets the same UI.
    """
    import sys as _sys

    # serve_app evaluates _DEMO_ROOT from PIXCULL_DEMO_ROOT AT IMPORT TIME,
    # so the env must be set BEFORE the import — setting it afterwards
    # silently served the wrong tree (caught while prepping a real
    # labeling session: --root pointed at runs the server never listed).
    if root is not None:
        os.environ["PIXCULL_DEMO_ROOT"] = str(Path(root).expanduser())
    elif not os.environ.get("PIXCULL_DEMO_ROOT"):
        # A pip-installed user has no /tmp/pixcull_demo convention and no
        # repo; default their runs to a stable home directory instead.
        import importlib.util as _ilu
        _in_checkout = (Path(__file__).resolve().parent.parent
                        / "pyproject.toml").is_file()
        if not _in_checkout:
            os.environ["PIXCULL_DEMO_ROOT"] = str(
                Path.home() / ".pixcull" / "runs")

    from pixcull.report import serve_app

    # serve_app.main() parses sys.argv (argparse) — hand it the flags it
    # expects rather than duplicating its ~30 options here.
    argv = ["pixcull-serve", "--port", str(port), "--host", host]
    if not open_browser:
        argv.append("--no-open")
    _saved, _sys.argv = _sys.argv, argv
    try:
        serve_app.main()
    finally:
        _sys.argv = _saved


# ── v2.32-P0 — cross-run library search ────────────────────────────────
library_app = typer.Typer(
    help="Search every shoot at once (v2.32): build and query a "
         "cross-run semantic index.",
    no_args_is_help=True)
app.add_typer(library_app, name="library")


def _iter_run_dirs(root: Path):
    """Yield (run_id, output_dir) for every run under `root`."""
    if not root.is_dir():
        return
    for child in sorted(root.iterdir()):
        out = child / "output"
        if out.is_dir() and (out / "scores.csv").is_file():
            yield child.name, out


@library_app.command("index")
def library_index_cmd(
    root: Optional[Path] = typer.Option(
        None, "--root", help="Runs directory (default: PIXCULL_DEMO_ROOT, "
                             "else ~/.pixcull/runs, else /tmp/pixcull_demo)"),
    library: Optional[Path] = typer.Option(
        None, "--library", help="Index location (default ~/.pixcull/library)"),
    encode_missing: bool = typer.Option(
        False, "--encode-missing",
        help="Also CLIP-encode runs that have no embeddings.npz yet. SLOW "
             "(minutes per thousand photos); off by default so indexing "
             "stays a near-instant copy of caches search already built."),
) -> None:
    """Add every run's photos to the cross-run index.

    Reuses each run's ``output/embeddings.npz`` — the cache per-run
    semantic search already builds — so this is a copy, not a re-encode.
    Idempotent: re-running only picks up new or changed photos.
    """
    from pixcull.scoring import library_index as LX
    from pixcull.scoring.semantic_search import (
        build_embeddings_cache, load_embeddings_cache,
    )

    if root is None:
        env = os.environ.get("PIXCULL_DEMO_ROOT")
        if env:
            root = Path(env)
        elif (Path.home() / ".pixcull" / "runs").is_dir():
            root = Path.home() / ".pixcull" / "runs"
        else:
            root = Path("/tmp/pixcull_demo")
    lib = library or LX.LIBRARY_DIR

    runs = list(_iter_run_dirs(root))
    if not runs:
        console.print(f"[yellow]no runs under {root}[/yellow]")
        raise typer.Exit(0)

    total_added = total_skipped = 0
    for run_id, out_dir in runs:
        cache_path = out_dir / "embeddings.npz"
        cache = load_embeddings_cache(cache_path)
        if cache is None:
            if not encode_missing:
                console.print(
                    f"[dim]{run_id}: no embeddings.npz — skipped "
                    f"(--encode-missing to build it)[/dim]")
                continue
            paths = _resolve_run_images(out_dir)
            if not paths:
                console.print(f"[dim]{run_id}: no readable images[/dim]")
                continue
            console.print(f"[cyan]{run_id}: encoding {len(paths)} photos…[/cyan]")
            cache = build_embeddings_cache(paths, cache_path)

        names = [str(x) for x in cache["filenames"]]
        path_map = _run_path_map(out_dir)      # one pass, not one per photo
        entries, rows = [], []
        for i, fn in enumerate(names):
            p = path_map.get(fn)
            if p is None:
                continue          # can't record a path we can't resolve
            try:
                mtime = p.stat().st_mtime
            except OSError:
                continue
            entries.append((fn, str(p), mtime))
            rows.append(i)
        if not entries:
            console.print(
                f"[dim]{run_id}: {len(names)} vectors but no source photo "
                f"resolved — moved, or an external drive is offline[/dim]")
            continue

        res = LX.append_run(run_id, entries, cache["vectors"][rows],
                            library_dir=lib, model=cache.get("model", ""))
        total_added += res["added"]
        total_skipped += res["skipped"]
        if res["added"]:
            console.print(f"[green]{run_id}: +{res['added']}[/green]"
                          + (f" ({res['skipped']} already indexed)"
                             if res["skipped"] else ""))

    st = LX.status(lib)
    console.print(f"\n[bold]library:[/bold] {st['n_photos']:,} photos · "
                  f"{st['n_runs']} runs · {st['disk_bytes']/1024/1024:.1f} MB"
                  f"  [dim](+{total_added} this pass, "
                  f"{total_skipped} unchanged)[/dim]")


def _run_path_map(out_dir: Path) -> dict[str, Path]:
    """``filename -> absolute source path`` for one run.

    v2.34 — built ONCE per run.  The v2.32 resolvers it replaces read
    manifest.json again for *every* photo, which is one file parse per
    photo on a 20,000-image shoot.

    Sources, most authoritative first:

    1. **scores.csv's own ``path`` column** — what the pipeline actually
       recorded per photo.  This is the only source that works for a
       plain ``pixcull run``, which writes no manifest.json and has no
       sibling ``input/`` directory.  v2.32 didn't consult it, so
       ``pixcull library index`` resolved *nothing* on real CLI runs and
       reported "nothing resolvable" even with vectors present.
    2. ``manifest.json`` — the demo server's filename→path map.
    3. ``<run>/input/<filename>`` — the demo server's on-disk layout.

    Only paths that exist right now are returned: indexing needs an
    mtime, and the library's own ``stale`` state covers photos that go
    missing *after* they were indexed.
    """
    import csv
    import json as _json

    out: dict[str, Path] = {}

    scores = out_dir / "scores.csv"
    if scores.is_file():
        try:
            with scores.open(encoding="utf-8", newline="") as fh:
                for r in csv.DictReader(fh):
                    fn, p = r.get("filename"), r.get("path")
                    if fn and p:
                        cand = Path(p)
                        if cand.is_file():
                            out[fn] = cand
        except (OSError, ValueError):
            pass

    manifest = out_dir / "manifest.json"
    if manifest.is_file():
        try:
            m = _json.loads(manifest.read_text(encoding="utf-8"))
            if isinstance(m, dict):
                for fn, p in m.items():
                    if fn not in out and isinstance(p, str) and Path(p).is_file():
                        out[fn] = Path(p)
        except (OSError, ValueError):
            pass

    inp = out_dir.parent / "input"
    if inp.is_dir():
        for cand in inp.iterdir():
            if cand.name not in out and cand.is_file():
                out[cand.name] = cand

    return out


def _resolve_run_images(out_dir: Path) -> list[Path]:
    """A run's source images, in scores.csv order where available."""
    return list(_run_path_map(out_dir).values())


@library_app.command("status")
def library_status_cmd(
    library: Optional[Path] = typer.Option(None, "--library"),
) -> None:
    """Show index size, run coverage, and how many photos went missing."""
    from pixcull.scoring import library_index as LX
    st = LX.status(library or LX.LIBRARY_DIR)
    console.print(f"[bold]{st['n_photos']:,}[/bold] photos across "
                  f"[bold]{st['n_runs']}[/bold] runs · "
                  f"{st['disk_bytes']/1024/1024:.1f} MB · dim {st['dim']}")
    console.print(f"[dim]{st['library_dir']}[/dim]")
    if st["n_stale"]:
        console.print(
            f"[yellow]{st['n_stale']} photo(s) not on disk right now[/yellow] "
            f"[dim](deleted, moved, or an external drive is offline — they "
            f"stay indexed and come back when the drive does)[/dim]")


@library_app.command("search")
def library_search_cmd(
    query: str = typer.Argument(..., help='e.g. "backlit hands close-up"'),
    k: int = typer.Option(20, "-k", help="How many hits"),
    library: Optional[Path] = typer.Option(None, "--library"),
) -> None:
    """Search across every indexed shoot."""
    from pixcull.scoring import library_index as LX
    from pixcull.scoring.semantic_search import encode_query

    lib = library or LX.LIBRARY_DIR
    if LX.status(lib)["n_photos"] == 0:
        console.print("[yellow]library is empty — run "
                      "`pixcull library index` first[/yellow]")
        raise typer.Exit(1)

    hits = LX.search(encode_query(query), k=k, library_dir=lib)
    if not hits:
        console.print("[dim]no hits[/dim]")
        raise typer.Exit(0)

    table = Table(title=f'library search — "{query}"')
    table.add_column("sim", justify="right")
    table.add_column("run")
    table.add_column("photo")
    table.add_column("")
    for h in hits:
        table.add_row(f"{h['similarity']:.3f}", h["run_id"], h["filename"],
                      "[yellow]missing[/yellow]" if h["stale"] else "")
    console.print(table)


@library_app.command("prune")
def library_prune_cmd(
    run: Optional[str] = typer.Option(
        None, "--run", help="Drop one run's rows instead of the stale ones"),
    library: Optional[Path] = typer.Option(None, "--library"),
    yes: bool = typer.Option(False, "--yes", help="Skip confirmation"),
) -> None:
    """Remove rows whose photos are gone (or one run's rows)."""
    from pixcull.scoring import library_index as LX
    lib = library or LX.LIBRARY_DIR
    st = LX.status(lib)
    if run is None and st["n_stale"] and not yes:
        console.print(
            f"[yellow]About to drop {st['n_stale']} row(s) whose files "
            f"aren't on disk.[/yellow] If an external drive is merely "
            f"offline, reconnect it instead — pruning loses those entries "
            f"until you re-index. Pass --yes to proceed.")
        raise typer.Exit(1)
    res = LX.prune(lib, run_id=run)
    console.print(f"removed {res['removed']}, {res['remaining']} remaining")


@app.command(name="cut")
def cut(
    run_dir: Path = typer.Argument(..., exists=True, file_okay=False,
                                   help="Run dir holding transcript.json"),
    drop_line: list[int] = typer.Option(
        [], "--drop-line", "-d",
        help="Transcript line to strike (0-based, repeatable)"),
    drop_chars: list[str] = typer.Option(
        [], "--drop-chars",
        help="Strike characters within a line: LINE:FIRST-LAST "
             "(0-based, inclusive). Needs an engine that reports "
             "per-character times."),
    source: str = typer.Option("source.mp4", "--source",
                               help="Clip name written into the EDL"),
    fps: float = typer.Option(25.0, "--fps"),
    edl: Optional[Path] = typer.Option(None, "--edl",
                                       help="Write a CMX-3600 EDL here"),
    render: bool = typer.Option(
        False, "--render",
        help="Also cut the source into <run>/edit/edit.mp4 (needs ffmpeg "
             "and the original video still on disk)"),
    crossfade: float = typer.Option(
        None, "--crossfade",
        help="Seconds of dissolve between kept spans. Default 0 — a "
             "dissolve mid-sentence eats the words you kept."),
) -> None:
    """Cut a clip by striking transcript text.

    v2.44 — the counterpart to `transcribe`: that one tells you what was
    said, this one removes it. Deletions are layered over an immutable
    transcript, so `edit.json` is a record of decisions, not a mangled
    copy of the source.
    """
    from pixcull.scoring.edit_model import EditError, EditSession
    from pixcull.scoring.transcribe import load_transcript

    tr = load_transcript(run_dir)
    if tr is None or not tr.segments:
        console.print(
            f"[red]no transcript in {run_dir}[/] "
            f"[dim]— run `pixcull transcribe` first[/dim]")
        raise typer.Exit(code=1)

    sess = EditSession(tr)
    console.print(
        f"[dim]{len(tr.segments)} lines · {sess.duration():.1f}s · "
        f"{sess.precision}-level edits available[/dim]")

    try:
        # Character ranges first: striking a whole line afterwards would
        # make an index the user typed refer to a line that is already
        # gone, and silently cutting the wrong words is the failure this
        # command exists to avoid.
        for spec in drop_chars:
            try:
                line, rng = spec.split(":", 1)
                first, last = rng.split("-", 1)
                sess.delete_chars(int(line), int(first), int(last))
            except ValueError as exc:
                console.print(f"[red]bad --drop-chars {escape(spec)!r}: "
                              f"{escape(str(exc))}[/]")
                raise typer.Exit(code=2) from None
        for i in drop_line:
            sess.delete_segment(i)
    except EditError as exc:
        console.print(f"[red]{escape(str(exc))}[/]")
        raise typer.Exit(code=2) from None

    (run_dir / "edit.json").write_text(sess.dumps(), encoding="utf-8")
    console.print(f"[green]✓[/] {sess.duration():.1f}s kept "
                  f"({len(sess.kept_spans())} clips)")
    console.print(f"  [dim]{run_dir / 'edit.json'}[/dim]")

    if edl:
        from pixcull.io.reel_assembly import build_edl
        edl.write_text(build_edl(sess.to_clips(), source, fps),
                       encoding="utf-8")
        console.print(f"  [dim]{edl}[/dim]")

    if render:
        from pixcull.io.reel_assembly import (
            EDIT_CROSSFADE_S, FFmpegError, assemble_from_edit,
        )
        xf = EDIT_CROSSFADE_S if crossfade is None else float(crossfade)
        try:
            res = assemble_from_edit(run_dir, crossfade_s=xf)
        except (FileNotFoundError, ValueError) as exc:
            console.print(f"[red]{escape(str(exc))}[/]")
            raise typer.Exit(code=2) from None
        except FFmpegError as exc:
            console.print(f"[red]render failed:[/] {escape(str(exc))}")
            raise typer.Exit(code=4) from None
        console.print(f"[green]✓[/] {res.duration_s:.1f}s rendered")
        console.print(f"  [dim]{res.mp4_path}[/dim]")


# v3.57 — this has to be the last thing in the file.
#
# It used to sit around line 2814, in the middle, and Typer registers a
# command when its decorator runs. So `python -m pixcull.cli` executed
# app() before `serve`, `cut` and `library` had been defined, and those
# three were missing from it — while the `pixcull` console script, which
# imports the whole module before calling the entry point, had all
# twenty-five. Two front doors to the same CLI, disagreeing by three
# commands, one of them `serve`.
#
# Found by a gate written for something else: the check that every
# command on the PyPI quickstart page exists asked `python -m` and was
# told `serve` did not.
@app.command(name="review")
def review_command(
    run_dir: Path = typer.Argument(..., exists=True, file_okay=False),
    out: Optional[Path] = typer.Option(None, "--out", help="New .json, .csv or .html report"),
    scope: Optional[str] = typer.Option(None, help="keep | client | union"),
    naming: str = typer.Option("lightroom", help="lightroom | darktable"),
    issue: Optional[str] = typer.Option(None, help="Queue reason, e.g. client_conflict"),
    scene: Optional[str] = typer.Option(None),
    flag: Optional[str] = typer.Option(None),
    threshold: Optional[float] = typer.Option(None),
    margin: float = typer.Option(0.05),
    deep: bool = typer.Option(False, "--deep", help="Decode supported raster formats"),
    hashes: bool = typer.Option(False, "--hashes", help="Read entire files for duplicate detection"),
    max_bytes: Optional[int] = typer.Option(None, min=0),
    previous: Optional[Path] = typer.Option(None, exists=True, dir_okay=False),
    strict: bool = typer.Option(False, "--strict"),
    init_project: bool = typer.Option(False, "--init-project", help="Register and verify source identities"),
    source_root: Optional[Path] = typer.Option(None, exists=True, file_okay=False),
    commission_template: bool = typer.Option(False, "--commission-template", help="Print an empty personal checklist"),
    plan_commission: Optional[Path] = typer.Option(None, exists=True, dir_okay=False),
    destination: Optional[Path] = typer.Option(None, help="Bind a planned original-copy destination"),
    approve: Optional[str] = typer.Option(None, help="Apply this preview ID with --actor"),
    actor: Optional[str] = typer.Option(None),
    undo: Optional[str] = typer.Option(None, help="Preview reversal of the current revision"),
    history: bool = typer.Option(False, "--history"),
    commission: bool = typer.Option(False, "--commission", help="Require the approved project checklist"),
    deliver: Optional[Path] = typer.Option(None, help="New folder for verified copies of selected originals"),
):
    """Check a run locally. Filters affect reports only, never delivery selection."""
    import csv
    import json
    import sqlite3

    from pixcull import assets, operations, review
    from pixcull.commission import EMPTY

    try:
        actions = sum(bool(x) for x in (init_project, commission_template, plan_commission, approve, undo, history))
        if destination and not plan_commission or actor and not approve:
            raise ValueError("--destination requires --plan-commission and --actor requires --approve")
        if actions:
            if actions != 1 or any((out, commission, deliver, scope, issue, scene, flag,
                                    previous, strict, deep, hashes, threshold is not None,
                                    max_bytes is not None, naming != "lightroom", margin != 0.05)):
                raise ValueError("Use one project operation per invocation, without report options")
            if commission_template:
                result = EMPTY
            elif init_project:
                result = assets.initialize(run_dir, source_root)
            elif history:
                result = operations.history(run_dir)
            elif approve:
                result = operations.approve(run_dir, approve, actor, source_root=source_root)
            else:
                doc = json.loads(plan_commission.read_text(encoding="utf-8"),
                                 object_pairs_hook=assets.unique_dict) if plan_commission else None
                result = operations.preview(run_dir, doc, undo=undo, destination=destination,
                                            source_root=source_root)
            typer.echo(json.dumps(result, ensure_ascii=False, indent=2))
            return
        if source_root and not commission:
            raise ValueError("--source-root requires a project operation or --commission")
        if deliver and not commission and (run_dir / assets.DB).exists():
            raise ValueError("Registered projects require --commission for delivery")
        if deliver and any((issue, scene, flag)):
            raise ValueError("Use --scope for delivery. Queue filters are report-only.")
        options = dict(naming=naming, threshold=threshold, margin=margin, deep=deep, limit=max_bytes)
        if commission:
            report = operations.check(run_dir, scope=scope, source_root=source_root, **options)
        else:
            paths = _run_path_map(run_dir)
            report = review.review(run_dir, paths, scope=scope or "keep",
                                   hashes=hashes or bool(deliver), **options)
        if previous:
            report["changes"] = review.compare(report, json.loads(previous.read_text(encoding="utf-8")))
        if any((issue, scene, flag)):
            report["rows"] = [r for r in report["rows"] if
                              (not issue or issue in r["issues"]) and
                              (not flag or flag in r["flags"]) and
                              (not scene or scene == r["scene"])]
            report["filtered"] = True
        if out is None or out.suffix.lower() == ".json":
            content = json.dumps(report, ensure_ascii=False, allow_nan=False, indent=2)
        elif out.suffix.lower() == ".csv":
            content = review.as_csv(report["rows"])
        elif out.suffix.lower() == ".html":
            content = review.as_html(report)
        else:
            raise ValueError("Report extension must be .json, .csv or .html")
        if out:
            review.publish(out, content)
            typer.echo(f"{len(report['rows'])} rows, {report['selected']} selected, "
                       f"blockers: {', '.join(report['blockers']) or 'none'}")
        else:
            typer.echo(content)
        if report["blockers"] and (commission or strict or deliver):
            raise typer.Exit(3)
        if deliver:
            if commission:
                operations.deliver(run_dir, report, deliver, source_root=source_root)
            else:
                review.deliver(report, paths, deliver)
    except (OSError, ValueError, csv.Error, sqlite3.Error) as error:
        typer.echo(f"review: {error}", err=True)
        raise typer.Exit(1) from error


if __name__ == "__main__":
    app()
