"""Assemble a read-only, on-demand bundle for one WOLF run -- never
written automatically; this command only ever prints to stdout, and
where that output goes from there (a terminal, `> file.json`, a pipe)
is entirely the caller's own shell, never wolf's choice."""

from __future__ import annotations

import argparse
import json

from wolf import ui
from wolf.commands.common import resolve_environment_name
from wolf.qor import build_qor_companion
from wolf.run_setup import build_setup_document
from wolf.snapshot import build_snapshot, render_human
from wolf.status import select_run


def _resolve_run(args: argparse.Namespace):
    environment = resolve_environment_name(args.environment, required=False)
    run = select_run(environment, args.run)
    if run is None:
        if args.run:
            raise ValueError(f"WOLF run {args.run!r} does not exist")
        if environment:
            ui.info(f"No run is available for WOLF environment {environment!r}.")
            return None
        raise ValueError("no active WOLF environment; use --run PATH")
    return run, environment


def command_snapshot(args: argparse.Namespace) -> int:
    resolved = _resolve_run(args)
    if resolved is None:
        return 0
    run, environment = resolved
    if args.with_design_names and not args.qor:
        raise ValueError("--with-design-names only applies to --qor")
    if args.qor and args.setup:
        raise ValueError("--qor and --setup print different documents; pass one")
    if args.qor:
        companion = build_qor_companion(
            run, environment_name=environment, with_design_names=args.with_design_names,
        )
        if companion is None:
            ui.info(f"No flow.metrics yet for run {run}; nothing to report.")
            return 0
        print(json.dumps(companion, sort_keys=True, indent=2))
        return 0
    if args.setup:
        document = build_setup_document(run)
        if document is None:
            ui.info(f"No frozen setup YAML in run {run}; nothing to report.")
            return 0
        print(json.dumps(document, sort_keys=True, indent=2))
        return 0
    snapshot = build_snapshot(run, environment_name=environment, skip_pending=args.skip_pending)
    if args.json:
        print(json.dumps(snapshot, sort_keys=True, indent=2))
    else:
        render_human(snapshot)
    return 0


def register(subparsers: argparse._SubParsersAction) -> None:
    parser = subparsers.add_parser(
        "snapshot", help="assemble a read-only bundle of one WOLF run's identity/config/inputs/stages",
    )
    parser.add_argument("--run", help="run directory or active-environment run ID")
    parser.add_argument("--environment", help="environment used for latest-run lookup and the config section")
    parser.add_argument("--json", action="store_true", help="emit wolf.snapshot/v1 JSON")
    parser.add_argument(
        "--skip-pending", action="store_true",
        help="list only stages/steps with real evidence, instead of every planned one",
    )
    parser.add_argument(
        "--qor", action="store_true",
        help="emit the wolf.qor/v1 QoR companion (every real metric flow.metrics carries) instead",
    )
    parser.add_argument(
        "--with-design-names", action="store_true",
        help="with --qor: also include block names, timing path end points, and hinst tags",
    )
    parser.add_argument(
        "--setup", action="store_true",
        help="emit the wolf.setup/v1 document (every variable the run passed to Flowtool) instead",
    )
    parser.set_defaults(handler=command_snapshot, ui_kind="run", ui_section="WOLF run snapshot")
