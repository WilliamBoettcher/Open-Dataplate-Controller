from __future__ import annotations

import argparse
import json
import shlex
from dataclasses import dataclass
from typing import Optional

from .core import (
    COMMAND_SPECS,
    DECIMAL_COMMANDS,
    IMMEDIATE_COMMANDS,
    RAW16_COMMANDS,
    LHSHotplate,
    available_ports,
    command_help_text,
    interpret_result,
)


def _parse_user_byte(token: str) -> int:
    stripped = token.strip()
    if stripped.lower().startswith("0x"):
        return int(stripped, 16)
    if len(stripped) <= 2 and all(char in "0123456789abcdefABCDEF" for char in stripped):
        return int(stripped, 16)
    return int(stripped, 0)


def _format_ports(current_port: Optional[str]) -> str:
    rows = available_ports()
    if not rows:
        return "No COM ports found."
    lines = ["Available COM ports:"]
    for row in rows:
        marker = "*" if row["device"] == current_port else " "
        description = row["description"] or "(no description)"
        lines.append(f"{marker} {row['device']}: {description}")
    return "\n".join(lines)


def _render_result(command: str, interpreted: dict[str, object]) -> str:
    lines = [
        f"Command: {command}",
        f"TX: {interpreted['tx_hex']}",
        f"RX: {interpreted['rx_hex']}",
        f"ASCII: {interpreted['rx_ascii']!r}",
        f"Elapsed: {interpreted['elapsed_s']} s",
        f"Summary: {interpreted['summary']}",
    ]
    if "fields" in interpreted:
        lines.append("Fields:")
        for key, value in interpreted["fields"].items():
            lines.append(f"  {key}: {value}")
    else:
        extra_keys = [
            key for key in interpreted
            if key not in {"command", "tx_hex", "rx_hex", "rx_ascii", "elapsed_s", "summary"}
        ]
        for key in extra_keys:
            lines.append(f"{key}: {interpreted[key]}")
    return "\n".join(lines)


@dataclass
class ReplSession:
    port: Optional[str] = None
    client: Optional[LHSHotplate] = None
    baudrate: int = 300

    def connect(self, port: str) -> str:
        if self.client is not None:
            self.client.close()
        self.client = LHSHotplate(port, baudrate=self.baudrate)
        self.port = port
        return f"Connected to {port} @ {self.baudrate} baud."

    def set_baudrate(self, baudrate: int) -> str:
        if baudrate <= 0:
            raise ValueError("baud rate must be a positive integer")
        reconnect_port = self.port
        if self.client is not None:
            self.client.close()
            self.client = None
        self.baudrate = baudrate
        if reconnect_port:
            return self.connect(reconnect_port)
        return f"Baud rate set to {self.baudrate}. Use `open COM3` to connect."

    def close(self) -> None:
        if self.client is not None:
            self.client.close()
        self.client = None

    def require_client(self) -> LHSHotplate:
        if self.client is None:
            raise RuntimeError("No port is open. Use `ports` then `open COM3`.")
        return self.client

    def handle_line(self, line: str) -> str:
        return execute_command_text(
            line,
            client=self.client,
            current_port=self.port,
            opener=self.connect,
            current_baudrate=self.baudrate,
            baud_setter=self.set_baudrate,
        )


def execute_command_text(
    line: str,
    *,
    client: Optional[LHSHotplate],
    current_port: Optional[str],
    opener=None,
    current_baudrate: int = 300,
    baud_setter=None,
) -> str:
    text = line.strip()
    if not text:
        return ""
    parts = shlex.split(text)
    command = parts[0]
    args = parts[1:]

    if command in {"quit", "exit"}:
        raise EOFError
    if command == "help":
        return command_help_text(args[0] if args else None)
    if command == "ports":
        return _format_ports(current_port)
    if command == "open":
        if opener is None:
            raise RuntimeError("The GUI REPL does not support `open`; use the connection controls instead.")
        if len(args) != 1:
            return "Usage: open COM3"
        return opener(args[0])
    if command == "baud":
        if not args:
            if current_port:
                return f"Current baud rate: {current_baudrate} on {current_port}"
            return f"Current baud rate: {current_baudrate}"
        if len(args) != 1:
            return "Usage: baud [rate]"
        if baud_setter is None:
            raise RuntimeError("This REPL does not support changing the baud rate.")
        return baud_setter(int(args[0], 0))
    if command == "verify":
        if client is None:
            raise RuntimeError("No port is open. Use the connection controls first.")
        result = client.verify_interface()
        lines = [result.summary, f"F reply: {result.f_reply.hex(' ').upper()}", f"s reply: {result.s_reply.hex(' ').upper()}"]
        return "\n".join(lines)
    if command == "ascii":
        payload = text.partition(" ")[2]
        if client is None:
            raise RuntimeError("No port is open. Use the connection controls first.")
        result = client.send_ascii(payload)
        return _render_result("ascii", interpret_result("ascii", result))
    if command == "hex":
        payload = text.partition(" ")[2]
        if client is None:
            raise RuntimeError("No port is open. Use the connection controls first.")
        result = client.send_hex(payload)
        return _render_result("hex", interpret_result("hex", result))
    if command == "bytes":
        values = [_parse_user_byte(token) for token in args]
        if client is None:
            raise RuntimeError("No port is open. Use the connection controls first.")
        result = client.send_bytes(values)
        return _render_result("bytes", interpret_result("bytes", result))
    if command in IMMEDIATE_COMMANDS:
        if client is None:
            raise RuntimeError("No port is open. Use the connection controls first.")
        result = client.immediate(command)
        return _render_result(command, interpret_result(command, result))
    if command in RAW16_COMMANDS:
        if len(args) == 1:
            value = int(args[0], 0)
        elif len(args) == 2:
            value = _parse_user_byte(args[0]) | (_parse_user_byte(args[1]) << 8)
        else:
            spec = COMMAND_SPECS[command]
            return f"Usage: {spec.syntax}"
        if client is None:
            raise RuntimeError("No port is open. Use the connection controls first.")
        result = client.raw16le(command, value)
        return _render_result(command, interpret_result(command, result, sent_value=value))
    if command in DECIMAL_COMMANDS:
        if len(args) != 1:
            spec = COMMAND_SPECS[command]
            return f"Usage: {spec.syntax}"
        value = int(args[0], 0)
        if client is None:
            raise RuntimeError("No port is open. Use the connection controls first.")
        result = client.decimal(command, value)
        return _render_result(command, interpret_result(command, result, sent_value=value))
    if command == "json":
        payload = text.partition(" ")[2]
        return json.dumps({"echo": payload})
    return f"Unknown command: {command}. Use `help`."


def build_arg_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="Interactive REPL for the LHS hotplate.")
    parser.add_argument("--port", help="Serial port to open at startup, for example COM3.")
    parser.add_argument("--baud", type=int, default=300, help="Serial baud rate. Defaults to 300.")
    parser.add_argument("--list-ports", action="store_true", help="List available COM ports and exit.")
    parser.add_argument("--verify", action="store_true", help="Run interface verification and exit.")
    parser.add_argument("--command", help="Run one command non-interactively and exit.")
    return parser


def run_repl(port: Optional[str], baudrate: int = 300) -> int:
    session = ReplSession(baudrate=baudrate)
    if port:
        print(session.connect(port))
    print(command_help_text())
    while True:
        try:
            line = input("lhs> ")
            output = session.handle_line(line)
            if output:
                print(output)
        except EOFError:
            session.close()
            print("Bye.")
            return 0
        except KeyboardInterrupt:
            print()
        except Exception as exc:
            print(str(exc))


def main(argv: Optional[list[str]] = None) -> int:
    parser = build_arg_parser()
    args = parser.parse_args(argv)

    if args.list_ports:
        print(_format_ports(args.port))
        return 0

    session = ReplSession(baudrate=args.baud)
    try:
        if args.port:
            print(session.connect(args.port))
        if args.verify:
            result = session.require_client().verify_interface()
            print(result.summary)
            print(f"F reply: {result.f_reply.hex(' ').upper()}")
            print(f"s reply: {result.s_reply.hex(' ').upper()}")
            return 0
        if args.command:
            output = session.handle_line(args.command)
            if output:
                print(output)
            return 0
        return run_repl(args.port, baudrate=args.baud)
    finally:
        session.close()


__all__ = ["ReplSession", "build_arg_parser", "execute_command_text", "main", "run_repl"]
