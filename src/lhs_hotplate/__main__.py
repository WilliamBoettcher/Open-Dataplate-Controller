from __future__ import annotations

import argparse
from typing import Optional

from .gui import main as gui_main
from .repl import main as repl_main


def build_arg_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="LHS hotplate tools.")
    subparsers = parser.add_subparsers(dest="mode")

    repl_parser = subparsers.add_parser("repl", help="Run the interactive REPL.")
    repl_parser.add_argument("--port", help="Serial port to open at startup.")
    repl_parser.add_argument("--baud", type=int, default=300, help="Serial baud rate. Defaults to 300.")
    repl_parser.add_argument("--list-ports", action="store_true")
    repl_parser.add_argument("--verify", action="store_true")
    repl_parser.add_argument("--command")

    gui_parser = subparsers.add_parser("gui", help="Run the desktop GUI.")
    gui_parser.add_argument("--port", help="Reserved for future use.")
    return parser


def main(argv: Optional[list[str]] = None) -> int:
    parser = build_arg_parser()
    args = parser.parse_args(argv)
    if args.mode == "gui":
        return gui_main()
    repl_args: list[str] = []
    if getattr(args, "port", None):
        repl_args.extend(["--port", args.port])
    if getattr(args, "baud", None):
        repl_args.extend(["--baud", str(args.baud)])
    if getattr(args, "list_ports", False):
        repl_args.append("--list-ports")
    if getattr(args, "verify", False):
        repl_args.append("--verify")
    if getattr(args, "command", None):
        repl_args.extend(["--command", args.command])
    return repl_main(repl_args)


if __name__ == "__main__":
    raise SystemExit(main())
