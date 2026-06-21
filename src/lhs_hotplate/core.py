from __future__ import annotations

import time
from dataclasses import dataclass
from typing import Any, Final, Optional, Sequence


BAUDRATE: Final[int] = 300
BYTESIZE: Final[int] = 8
PARITY: Final[str] = "N"
STOPBITS: Final[int] = 1

IMMEDIATE_COMMANDS: Final[frozenset[str]] = frozenset("CFeGijklmnop")
RAW16_COMMANDS: Final[frozenset[str]] = frozenset("ABDE")
DECIMAL_COMMANDS: Final[frozenset[str]] = frozenset("abcdfgh")

STATUS_PROBE_MODE: Final[int] = 0x08
STATUS_PLATE_MODE: Final[int] = 0x10

MIN_TEMP_RAW: Final[int] = 0x2328
MAX_TEMP_RAW: Final[int] = 0xAFC8
MAX_STIR_RAW: Final[int] = 0x96
MAX_RAMP_RAW: Final[int] = 0x1383

MIN_PROBE_TEMP_C: Final[int] = 0
MAX_PROBE_TEMP_C: Final[int] = 400
MIN_PLATE_TEMP_C: Final[int] = 0
MAX_PLATE_TEMP_C: Final[int] = 400
MIN_PROBE_TEMP_F: Final[int] = 32
MAX_PROBE_TEMP_F: Final[int] = 752
MIN_PLATE_TEMP_F: Final[int] = 32
MAX_PLATE_TEMP_F: Final[int] = 752
MAX_STIR_RPM: Final[int] = MAX_STIR_RAW * 10
MAX_RAMP_C: Final[int] = MAX_RAMP_RAW // 9
MAX_RAMP_F: Final[int] = MAX_RAMP_RAW // 5


class HotplatePortOpenError(RuntimeError):
    """Raised when the configured serial port cannot be opened."""


@dataclass(frozen=True)
class CommandSpec:
    name: str
    family: str
    syntax: str
    description: str
    examples: tuple[str, ...]
    reply: str

    def help_text(self) -> str:
        lines = [
            f"{self.name}",
            f"  Family: {self.family}",
            f"  Syntax: {self.syntax}",
            f"  Description: {self.description}",
            f"  Reply: {self.reply}",
        ]
        if self.examples:
            lines.append("  Examples:")
            for example in self.examples:
                lines.append(f"    {example}")
        return "\n".join(lines)


COMMAND_SPECS: Final[dict[str, CommandSpec]] = {
    "C": CommandSpec("C", "Immediate", "C", "Clear active probe/plate target mode bits.", ("C",), "No reply."),
    "e": CommandSpec("e", "Immediate", "e", "Alias of C; clear active probe/plate target mode bits.", ("e",), "No reply."),
    "F": CommandSpec("F", "Immediate", "F", "Return the 10-byte binary snapshot frame.", ("F",), "10 binary bytes: status, stir, probe temp, plate temp, active setpoint, ramp."),
    "G": CommandSpec("G", "Immediate", "G", "Trigger the 3-chirp alarm pattern used at timer expiry.", ("G",), "No serial reply; the plate chirps."),
    "p": CommandSpec("p", "Immediate", "p", "Alias of G; trigger the 3-chirp alarm pattern.", ("p",), "No serial reply; the plate chirps."),
    "i": CommandSpec("i", "Immediate", "i", "Query probe temperature in degrees C.", ("i",), "ASCII digits plus CR LF; blank CR LF if no probe is connected."),
    "j": CommandSpec("j", "Immediate", "j", "Query probe temperature in degrees F.", ("j",), "ASCII digits plus CR LF; blank CR LF if no probe is connected."),
    "k": CommandSpec("k", "Immediate", "k", "Query plate temperature in degrees C.", ("k",), "ASCII digits plus CR LF."),
    "l": CommandSpec("l", "Immediate", "l", "Query plate temperature in degrees F.", ("l",), "ASCII digits plus CR LF."),
    "m": CommandSpec("m", "Immediate", "m", "Query measured stir speed in RPM.", ("m",), "ASCII digits plus CR LF."),
    "n": CommandSpec("n", "Immediate", "n", "Query ramp value in degrees C per hour.", ("n",), "ASCII digits plus CR LF."),
    "o": CommandSpec("o", "Immediate", "o", "Query ramp value in degrees F per hour.", ("o",), "ASCII digits plus CR LF."),
    "A": CommandSpec("A", "Raw Setter", "A <lo> <hi>", "Set the probe temperature target using a raw little-endian 16-bit value.", ("A 50 46", "hex 41 50 46"), "No reply."),
    "B": CommandSpec("B", "Raw Setter", "B <lo> <hi>", "Set the plate temperature target using a raw little-endian 16-bit value.", ("B BC 34", "hex 42 BC 34"), "No reply."),
    "D": CommandSpec("D", "Raw Setter", "D <lo> <hi>", "Set the stir target using a raw little-endian 16-bit value. Only the low byte matters.", ("D 1E 00", "hex 44 1E 00"), "No reply."),
    "E": CommandSpec("E", "Raw Setter", "E <lo> <hi>", "Set the ramp target using a raw little-endian 16-bit value.", ("E 5A 00", "hex 45 5A 00"), "No reply."),
    "a": CommandSpec("a", "Decimal Setter", "a<digits><CR>", "Set the probe temperature target in degrees C.", ("a 100",), "No reply."),
    "b": CommandSpec("b", "Decimal Setter", "b<digits><CR>", "Set the probe temperature target in degrees F.", ("b 212",), "No reply."),
    "c": CommandSpec("c", "Decimal Setter", "c<digits><CR>", "Set the plate temperature target in degrees C.", ("c 150",), "No reply."),
    "d": CommandSpec("d", "Decimal Setter", "d<digits><CR>", "Set the plate temperature target in degrees F.", ("d 302",), "No reply."),
    "f": CommandSpec("f", "Decimal Setter", "f<digits><CR>", "Set the stir target in RPM.", ("f 300",), "No reply."),
    "g": CommandSpec("g", "Decimal Setter", "g<digits><CR>", "Set the ramp target in degrees C per hour.", ("g 10",), "No reply."),
    "h": CommandSpec("h", "Decimal Setter", "h<digits><CR>", "Set the ramp target in degrees F per hour.", ("h 18",), "No reply."),
}

HELP_TOPICS: Final[dict[str, str]] = {
    "ports": "\n".join(
        [
            "ports",
            "  List the available COM ports.",
            "  Example:",
            "    ports",
        ]
    ),
    "open": "\n".join(
        [
            "open",
            "  Syntax: open COM3",
            "  Open a serial port in the REPL.",
            "  Example:",
            "    open COM3",
        ]
    ),
    "baud": "\n".join(
        [
            "baud",
            "  Syntax: baud [rate]",
            f"  Show or change the active baud rate. The default is {BAUDRATE} baud.",
            "  If a port is already open, changing the baud rate reconnects using the new value.",
            "  This is useful for close variants that use a different crystal or divider.",
            "  Examples:",
            "    baud",
            "    baud 300",
            "    baud 600",
        ]
    ),
    "verify": "\n".join(
        [
            "verify",
            "  Run interface verification using F and diagnostic s.",
            "  Outcomes:",
            "    - F reply: serial polarity and framing look correct",
            "    - s but not F: likely electrical inversion mismatch",
            "    - neither reply: interface is not currently working",
            "  Example:",
            "    verify",
        ]
    ),
    "ascii": "\n".join(
        [
            "ascii",
            "  Syntax: ascii <text>",
            "  Send raw ASCII bytes exactly as typed after the first space.",
            "  Example:",
            "    ascii F",
        ]
    ),
    "hex": "\n".join(
        [
            "hex",
            "  Syntax: hex <hex bytes>",
            "  Send raw bytes written as hexadecimal tokens.",
            "  Example:",
            "    hex 41 50 46",
        ]
    ),
    "bytes": "\n".join(
        [
            "bytes",
            "  Syntax: bytes <b0> <b1> ...",
            "  Send raw byte values written as decimal or hex integers.",
            "  Example:",
            "    bytes 0x46",
        ]
    ),
}


def _coerce_byte(value: str | int, *, name: str) -> int:
    if isinstance(value, int):
        if not 0 <= value <= 0xFF:
            raise ValueError(f"{name} out of range: {value!r}")
        return value
    if len(value) != 1:
        raise ValueError(f"{name} must be exactly one byte, got {value!r}")
    return ord(value)


def _require_range(name: str, value: int, lower: int, upper: int) -> None:
    if not lower <= value <= upper:
        raise ValueError(f"{name} must be between {lower} and {upper}, got {value!r}")


def _require_multiple(name: str, value: int, multiple: int) -> None:
    if value % multiple != 0:
        raise ValueError(f"{name} must be a multiple of {multiple}, got {value!r}")


def parse_int(value: str) -> int:
    return int(value, 0)


def parse_byte_token(token: str) -> int:
    value = parse_int(token)
    _require_range("byte", value, 0, 0xFF)
    return value


def parse_hex_bytes(text: str) -> bytes:
    cleaned = " ".join(part for part in text.replace(",", " ").split() if part)
    if not cleaned:
        return b""
    return bytes.fromhex(cleaned)


def temp_raw_from_c(degrees_c: int) -> int:
    _require_range("degrees_c", degrees_c, MIN_PROBE_TEMP_C, MAX_PROBE_TEMP_C)
    return (degrees_c + 100) * 90


def temp_raw_from_f(degrees_f: int) -> int:
    _require_range("degrees_f", degrees_f, MIN_PROBE_TEMP_F, MAX_PROBE_TEMP_F)
    return (degrees_f + 148) * 50


def temp_c_from_raw(raw: int) -> float:
    return (raw / 90.0) - 100.0


def temp_f_from_raw(raw: int) -> float:
    return (raw / 50.0) - 148.0


def ramp_raw_from_c(delta_c: int) -> int:
    _require_range("delta_c", delta_c, 0, MAX_RAMP_C)
    return delta_c * 9


def ramp_raw_from_f(delta_f: int) -> int:
    _require_range("delta_f", delta_f, 0, MAX_RAMP_F)
    return delta_f * 5


def ramp_c_from_raw(raw: int) -> float:
    return raw / 9.0


def ramp_f_from_raw(raw: int) -> float:
    return raw / 5.0


def stir_raw_from_rpm(rpm: int) -> int:
    _require_range("rpm", rpm, 0, MAX_STIR_RPM)
    _require_multiple("rpm", rpm, 10)
    return rpm // 10


def stir_rpm_from_raw(raw: int) -> int:
    return raw * 10


def _decode_ascii_reply(payload: bytes) -> str:
    masked = bytes(b & 0x7F for b in payload)
    return masked.decode("ascii", errors="replace")


def _parse_ascii_int(payload: bytes) -> int:
    text = _decode_ascii_reply(payload).strip()
    if not text:
        raise ValueError("reply was empty")
    if not text.isdigit():
        raise ValueError(f"reply was not an ASCII integer: {text!r}")
    return int(text, 10)


def _format_serial_open_error(port: str, exc: Exception) -> str:
    details = str(exc).strip() or exc.__class__.__name__
    lowered = details.lower()
    lines = [
        f"Could not open serial port {port!r}: {details}",
        "Most likely causes:",
        f"- Another program already has {port} open.",
        "- A previous run is still alive in another terminal.",
        "- Windows has not fully released the FTDI adapter after unplugging or a crash.",
        f"- {port} is not the adapter you intended to use.",
        "Recommended checks:",
        "- Close any serial terminal, monitor, IDE, or earlier test script that may own the port.",
        "- Unplug and replug the FTDI adapter, then retry.",
        "- Re-run the port list to confirm the current port name.",
    ]
    if "access is denied" in lowered or "permissionerror" in lowered:
        lines.append(f"- If it still fails immediately, rebooting Windows will clear a stale {port} handle.")
    return "\n".join(lines)


@dataclass(frozen=True)
class SnapshotFrame:
    status_b1: int
    stir_measured_b3: int
    probe_temp_raw: int
    plate_temp_raw: int
    active_setpoint_raw: int
    ramp_raw: int

    @classmethod
    def from_bytes(cls, payload: bytes) -> "SnapshotFrame":
        if len(payload) != 10:
            raise ValueError(f"snapshot payload must be 10 bytes, got {len(payload)}")
        return cls(
            status_b1=payload[0],
            stir_measured_b3=payload[1],
            probe_temp_raw=payload[2] | (payload[3] << 8),
            plate_temp_raw=payload[4] | (payload[5] << 8),
            active_setpoint_raw=payload[6] | (payload[7] << 8),
            ramp_raw=payload[8] | (payload[9] << 8),
        )

    @property
    def probe_mode_active(self) -> bool:
        return bool(self.status_b1 & STATUS_PROBE_MODE)

    @property
    def plate_mode_active(self) -> bool:
        return bool(self.status_b1 & STATUS_PLATE_MODE)

    @property
    def probe_temp_c(self) -> float:
        return temp_c_from_raw(self.probe_temp_raw)

    @property
    def probe_temp_f(self) -> float:
        return temp_f_from_raw(self.probe_temp_raw)

    @property
    def plate_temp_c(self) -> float:
        return temp_c_from_raw(self.plate_temp_raw)

    @property
    def plate_temp_f(self) -> float:
        return temp_f_from_raw(self.plate_temp_raw)

    @property
    def active_setpoint_c(self) -> float:
        return temp_c_from_raw(self.active_setpoint_raw)

    @property
    def active_setpoint_f(self) -> float:
        return temp_f_from_raw(self.active_setpoint_raw)

    @property
    def ramp_c(self) -> float:
        return ramp_c_from_raw(self.ramp_raw)

    @property
    def ramp_f(self) -> float:
        return ramp_f_from_raw(self.ramp_raw)

    @property
    def stir_measured_rpm(self) -> int:
        return stir_rpm_from_raw(self.stir_measured_b3)

    @property
    def frame_bytes(self) -> tuple[int, ...]:
        return (
            self.status_b1,
            self.stir_measured_b3,
            self.probe_temp_raw & 0xFF,
            (self.probe_temp_raw >> 8) & 0xFF,
            self.plate_temp_raw & 0xFF,
            (self.plate_temp_raw >> 8) & 0xFF,
            self.active_setpoint_raw & 0xFF,
            (self.active_setpoint_raw >> 8) & 0xFF,
            self.ramp_raw & 0xFF,
            (self.ramp_raw >> 8) & 0xFF,
        )

    def to_dict(self) -> dict[str, Any]:
        return {
            "status_b1": self.status_b1,
            "probe_mode_active": self.probe_mode_active,
            "plate_mode_active": self.plate_mode_active,
            "stir_measured_raw": self.stir_measured_b3,
            "stir_measured_rpm": self.stir_measured_rpm,
            "probe_temp_raw": self.probe_temp_raw,
            "probe_temp_c": round(self.probe_temp_c, 3),
            "probe_temp_f": round(self.probe_temp_f, 3),
            "plate_temp_raw": self.plate_temp_raw,
            "plate_temp_c": round(self.plate_temp_c, 3),
            "plate_temp_f": round(self.plate_temp_f, 3),
            "active_setpoint_raw": self.active_setpoint_raw,
            "active_setpoint_c": round(self.active_setpoint_c, 3),
            "active_setpoint_f": round(self.active_setpoint_f, 3),
            "ramp_raw": self.ramp_raw,
            "ramp_c_per_hour": round(self.ramp_c, 3),
            "ramp_f_per_hour": round(self.ramp_f, 3),
        }


@dataclass(frozen=True)
class TransactionResult:
    tx: bytes
    rx: bytes
    elapsed_s: float

    @property
    def tx_hex(self) -> str:
        return self.tx.hex(" ").upper()

    @property
    def rx_hex(self) -> str:
        return self.rx.hex(" ").upper()

    @property
    def rx_ascii(self) -> str:
        return _decode_ascii_reply(self.rx)

    @property
    def ascii_number(self) -> int:
        return _parse_ascii_int(self.rx)

    @property
    def snapshot(self) -> Optional[SnapshotFrame]:
        if len(self.rx) != 10:
            return None
        try:
            return SnapshotFrame.from_bytes(self.rx)
        except ValueError:
            return None


@dataclass(frozen=True)
class VerificationResult:
    status: str
    summary: str
    f_reply: bytes
    s_reply: bytes


class LHSHotplate:
    """
    Firmware-backed client for the LHS hotplate HC11 serial protocol.
    """

    def __init__(
        self,
        port: str,
        *,
        baudrate: int = BAUDRATE,
        timeout: float = 0.05,
        response_window: float = 0.40,
        idle_gap: float = 0.08,
        poll_interval: float = 0.005,
        serial_port=None,
    ) -> None:
        self.port = port
        self.baudrate = baudrate
        self.timeout = timeout
        self.response_window = response_window
        self.idle_gap = idle_gap
        self.poll_interval = poll_interval

        if serial_port is not None:
            self._serial = serial_port
            self._owns_port = False
            return

        try:
            import serial  # type: ignore
        except ImportError as exc:
            raise ImportError("pyserial is required unless you pass an open serial_port") from exc

        try:
            self._serial = serial.Serial(
                port=port,
                baudrate=baudrate,
                bytesize=serial.EIGHTBITS,
                parity=serial.PARITY_NONE,
                stopbits=serial.STOPBITS_ONE,
                timeout=timeout,
                write_timeout=1.0,
                rtscts=False,
                dsrdtr=False,
                xonxoff=False,
            )
        except Exception as exc:
            raise HotplatePortOpenError(_format_serial_open_error(port, exc)) from exc
        self._owns_port = True

        try:
            self._serial.dtr = False
            self._serial.rts = False
        except Exception:
            pass

    def close(self) -> None:
        if self._owns_port and getattr(self._serial, "is_open", False):
            self._serial.close()

    def __enter__(self) -> "LHSHotplate":
        return self

    def __exit__(self, exc_type, exc, tb) -> None:
        self.close()

    def flush_rx(self) -> bytes:
        waiting = getattr(self._serial, "in_waiting", 0)
        if waiting <= 0:
            return b""
        return self._serial.read(waiting)

    def transact(
        self,
        payload: bytes,
        *,
        response_window: Optional[float] = None,
        flush_rx: bool = True,
    ) -> TransactionResult:
        if flush_rx:
            self.flush_rx()
        started = time.monotonic()
        self._serial.write(payload)
        self._serial.flush()
        reply = self._read_reply(response_window or self.response_window)
        elapsed = time.monotonic() - started
        return TransactionResult(tx=payload, rx=reply, elapsed_s=elapsed)

    def send_ascii(self, text: str, *, response_window: Optional[float] = None) -> TransactionResult:
        return self.transact(text.encode("ascii"), response_window=response_window)

    def send_hex(self, hex_text: str, *, response_window: Optional[float] = None) -> TransactionResult:
        return self.transact(parse_hex_bytes(hex_text), response_window=response_window)

    def send_bytes(self, values: Sequence[int], *, response_window: Optional[float] = None) -> TransactionResult:
        return self.transact(bytes(values), response_window=response_window)

    def immediate(self, command: str | int, *, response_window: Optional[float] = None) -> TransactionResult:
        command_byte = _coerce_byte(command, name="command")
        if chr(command_byte) not in IMMEDIATE_COMMANDS:
            raise ValueError(f"unsupported immediate command: {command_byte:#04x}")
        return self.transact(bytes((command_byte,)), response_window=response_window)

    def raw16le(self, command: str | int, value: int, *, response_window: Optional[float] = None) -> TransactionResult:
        command_byte = _coerce_byte(command, name="command")
        if chr(command_byte) not in RAW16_COMMANDS:
            raise ValueError(f"unsupported raw16 command: {command_byte:#04x}")
        if not 0 <= value <= 0xFFFF:
            raise ValueError(f"value out of range: {value!r}")
        payload = bytes((command_byte, value & 0xFF, (value >> 8) & 0xFF))
        return self.transact(payload, response_window=response_window)

    def decimal(self, command: str | int, value: int, *, response_window: Optional[float] = None) -> TransactionResult:
        command_byte = _coerce_byte(command, name="command")
        if chr(command_byte) not in DECIMAL_COMMANDS:
            raise ValueError(f"unsupported decimal command: {command_byte:#04x}")
        if value < 0:
            raise ValueError("decimal command value must be non-negative")
        payload = bytes((command_byte,)) + str(value).encode("ascii") + b"\r"
        return self.transact(payload, response_window=response_window)

    def snapshot(self, *, response_window: Optional[float] = None) -> TransactionResult:
        return self.immediate("F", response_window=response_window)

    def clear_modes(self, *, response_window: Optional[float] = None) -> TransactionResult:
        return self.immediate("C", response_window=response_window)

    def trigger_alarm(self, *, response_window: Optional[float] = None) -> TransactionResult:
        return self.immediate("G", response_window=response_window)

    def set_probe_temp_raw(self, raw: int, *, response_window: Optional[float] = None) -> TransactionResult:
        _require_range("raw", raw, MIN_TEMP_RAW, MAX_TEMP_RAW)
        return self.raw16le("A", raw, response_window=response_window)

    def set_probe_temp_c(self, degrees_c: int, *, response_window: Optional[float] = None) -> TransactionResult:
        _require_range("degrees_c", degrees_c, MIN_PROBE_TEMP_C, MAX_PROBE_TEMP_C)
        return self.decimal("a", degrees_c, response_window=response_window)

    def set_probe_temp_f(self, degrees_f: int, *, response_window: Optional[float] = None) -> TransactionResult:
        _require_range("degrees_f", degrees_f, MIN_PROBE_TEMP_F, MAX_PROBE_TEMP_F)
        return self.decimal("b", degrees_f, response_window=response_window)

    def set_plate_temp_raw(self, raw: int, *, response_window: Optional[float] = None) -> TransactionResult:
        _require_range("raw", raw, MIN_TEMP_RAW, MAX_TEMP_RAW)
        return self.raw16le("B", raw, response_window=response_window)

    def set_plate_temp_c(self, degrees_c: int, *, response_window: Optional[float] = None) -> TransactionResult:
        _require_range("degrees_c", degrees_c, MIN_PLATE_TEMP_C, MAX_PLATE_TEMP_C)
        return self.decimal("c", degrees_c, response_window=response_window)

    def set_plate_temp_f(self, degrees_f: int, *, response_window: Optional[float] = None) -> TransactionResult:
        _require_range("degrees_f", degrees_f, MIN_PLATE_TEMP_F, MAX_PLATE_TEMP_F)
        return self.decimal("d", degrees_f, response_window=response_window)

    def set_stir_raw(self, raw: int, *, response_window: Optional[float] = None) -> TransactionResult:
        _require_range("raw", raw, 0, MAX_STIR_RAW)
        return self.raw16le("D", raw, response_window=response_window)

    def set_stir_rpm(self, rpm: int, *, response_window: Optional[float] = None) -> TransactionResult:
        _require_range("rpm", rpm, 0, MAX_STIR_RPM)
        _require_multiple("rpm", rpm, 10)
        return self.decimal("f", rpm, response_window=response_window)

    def set_ramp_raw(self, raw: int, *, response_window: Optional[float] = None) -> TransactionResult:
        _require_range("raw", raw, 0, MAX_RAMP_RAW)
        return self.raw16le("E", raw, response_window=response_window)

    def set_ramp_c(self, delta_c: int, *, response_window: Optional[float] = None) -> TransactionResult:
        _require_range("delta_c", delta_c, 0, MAX_RAMP_C)
        return self.decimal("g", delta_c, response_window=response_window)

    def set_ramp_f(self, delta_f: int, *, response_window: Optional[float] = None) -> TransactionResult:
        _require_range("delta_f", delta_f, 0, MAX_RAMP_F)
        return self.decimal("h", delta_f, response_window=response_window)

    def query_probe_temp_c(self, *, response_window: Optional[float] = None) -> int:
        return self.immediate("i", response_window=response_window).ascii_number

    def query_probe_temp_f(self, *, response_window: Optional[float] = None) -> int:
        return self.immediate("j", response_window=response_window).ascii_number

    def query_plate_temp_c(self, *, response_window: Optional[float] = None) -> int:
        return self.immediate("k", response_window=response_window).ascii_number

    def query_plate_temp_f(self, *, response_window: Optional[float] = None) -> int:
        return self.immediate("l", response_window=response_window).ascii_number

    def query_stir_rpm(self, *, response_window: Optional[float] = None) -> int:
        return self.immediate("m", response_window=response_window).ascii_number

    def query_ramp_c(self, *, response_window: Optional[float] = None) -> int:
        return self.immediate("n", response_window=response_window).ascii_number

    def query_ramp_f(self, *, response_window: Optional[float] = None) -> int:
        return self.immediate("o", response_window=response_window).ascii_number

    def verify_interface(self) -> VerificationResult:
        snapshot_result = self.snapshot()
        legacy_result = self.send_ascii("s")
        if snapshot_result.rx:
            return VerificationResult(
                status="ok",
                summary="The interface responds to F. Serial polarity and framing look correct.",
                f_reply=snapshot_result.rx,
                s_reply=legacy_result.rx,
            )
        if legacy_result.rx:
            return VerificationResult(
                status="likely_inverted",
                summary="The port replied to diagnostic s but not to F. This usually means the electrical levels or adapter inversion are wrong.",
                f_reply=snapshot_result.rx,
                s_reply=legacy_result.rx,
            )
        return VerificationResult(
            status="no_reply",
            summary="Neither F nor diagnostic s produced a reply. The interface is not currently working.",
            f_reply=snapshot_result.rx,
            s_reply=legacy_result.rx,
        )

    def _read_reply(self, window: float) -> bytes:
        deadline = time.monotonic() + window
        reply = bytearray()
        while time.monotonic() < deadline:
            waiting = getattr(self._serial, "in_waiting", 0)
            if waiting > 0:
                reply.extend(self._serial.read(waiting))
                deadline = time.monotonic() + self.idle_gap
            else:
                time.sleep(self.poll_interval)
        waiting = getattr(self._serial, "in_waiting", 0)
        if waiting > 0:
            reply.extend(self._serial.read(waiting))
        return bytes(reply)


def interpret_result(
    command: str,
    result: TransactionResult,
    *,
    sent_value: Optional[int] = None,
) -> dict[str, Any]:
    interpreted: dict[str, Any] = {
        "command": command,
        "tx_hex": result.tx_hex,
        "rx_hex": result.rx_hex,
        "rx_ascii": result.rx_ascii,
        "elapsed_s": round(result.elapsed_s, 6),
    }
    snapshot = result.snapshot
    if command == "F" and snapshot is not None:
        interpreted["summary"] = "Snapshot frame"
        interpreted["fields"] = snapshot.to_dict()
    elif command in {"i", "j", "k", "l", "m", "n", "o"}:
        stripped = result.rx_ascii.strip()
        if stripped:
            value = int(stripped)
            unit = {
                "i": "degC",
                "j": "degF",
                "k": "degC",
                "l": "degF",
                "m": "rpm",
                "n": "degC/hour",
                "o": "degF/hour",
            }[command]
            interpreted["summary"] = f"{value} {unit}"
            interpreted["value"] = value
            interpreted["unit"] = unit
        else:
            interpreted["summary"] = "Empty CR/LF reply"
    elif command in {"C", "e"}:
        interpreted["summary"] = "Cleared active probe/plate target mode bits."
    elif command in {"G", "p"}:
        interpreted["summary"] = "Triggered the 3-chirp alarm pattern."
    elif command in {"A", "B"} and sent_value is not None:
        interpreted["summary"] = "Raw temperature target written."
        interpreted["raw"] = sent_value
        interpreted["degC"] = round(temp_c_from_raw(sent_value), 3)
        interpreted["degF"] = round(temp_f_from_raw(sent_value), 3)
    elif command == "D" and sent_value is not None:
        interpreted["summary"] = "Raw stir target written."
        interpreted["raw"] = sent_value
        interpreted["rpm"] = stir_rpm_from_raw(sent_value & 0xFF)
    elif command == "E" and sent_value is not None:
        interpreted["summary"] = "Raw ramp target written."
        interpreted["raw"] = sent_value
        interpreted["degC_per_hour"] = round(ramp_c_from_raw(sent_value), 3)
        interpreted["degF_per_hour"] = round(ramp_f_from_raw(sent_value), 3)
    elif command in {"a", "c"} and sent_value is not None:
        interpreted["summary"] = "Temperature target written."
        interpreted["degC"] = sent_value
        interpreted["raw"] = temp_raw_from_c(sent_value)
    elif command in {"b", "d"} and sent_value is not None:
        interpreted["summary"] = "Temperature target written."
        interpreted["degF"] = sent_value
        interpreted["raw"] = temp_raw_from_f(sent_value)
    elif command == "f" and sent_value is not None:
        interpreted["summary"] = "Stir target written."
        interpreted["rpm"] = sent_value
        interpreted["raw"] = stir_raw_from_rpm(sent_value)
    elif command == "g" and sent_value is not None:
        interpreted["summary"] = "Ramp target written."
        interpreted["degC_per_hour"] = sent_value
        interpreted["raw"] = ramp_raw_from_c(sent_value)
    elif command == "h" and sent_value is not None:
        interpreted["summary"] = "Ramp target written."
        interpreted["degF_per_hour"] = sent_value
        interpreted["raw"] = ramp_raw_from_f(sent_value)
    else:
        interpreted["summary"] = "Raw transaction"
    return interpreted


def available_ports() -> list[dict[str, Optional[str]]]:
    try:
        from serial.tools import list_ports  # type: ignore
    except ImportError as exc:
        raise ImportError("pyserial is required to enumerate serial ports") from exc
    results: list[dict[str, Optional[str]]] = []
    for info in list_ports.comports():
        results.append(
            {
                "device": info.device,
                "name": info.name,
                "description": info.description,
                "hwid": info.hwid,
                "manufacturer": getattr(info, "manufacturer", None),
                "product": getattr(info, "product", None),
                "serial_number": getattr(info, "serial_number", None),
            }
        )
    return results


def command_help_text(command: Optional[str] = None) -> str:
    if command is None:
        lines = [
            "LHS Hotplate REPL Help",
            "",
            f"Transport default: {BAUDRATE} baud, 8N1",
            "Use `baud 600` or another integer rate if you are working with a close variant that clocks the SCI differently.",
            "",
            "Immediate commands:",
            "  C, e            clear active plate/probe setpoint mode bits",
            "  F               return a 10-byte binary snapshot",
            "  G, p            plate beeps 3x",
            "  i               query probe temperature in Celsius as ASCII digits plus CR LF",
            "  j               query probe temperature in Fahrenheit as ASCII digits plus CR LF",
            "  k               query plate temperature in Celsius as ASCII digits plus CR LF",
            "  l               query plate temperature in Fahrenheit as ASCII digits plus CR LF",
            "  m               query measured stir speed in RPM as ASCII digits plus CR LF",
            "  n               query ramp value in Celsius units as ASCII digits plus CR LF",
            "  o               query ramp value in Fahrenheit units as ASCII digits plus CR LF",
            "",
            "Raw setters:",
            "  A <lo> <hi>     set probe temperature setpoint in raw internal units",
            "  B <lo> <hi>     set plate temperature setpoint in raw internal units",
            "  D <lo> <hi>     set stir target in raw units; only the low byte matters",
            "  E <lo> <hi>     set ramp value in raw internal units",
            "",
            "Decimal setters:",
            "  a<digits><CR>   set probe setpoint in Celsius",
            "  b<digits><CR>   set probe setpoint in Fahrenheit",
            "  c<digits><CR>   set plate setpoint in Celsius",
            "  d<digits><CR>   set plate setpoint in Fahrenheit",
            "  f<digits><CR>   set stir target in RPM",
            "  g<digits><CR>   set ramp value in Celsius units",
            "  h<digits><CR>   set ramp value in Fahrenheit units",
            "",
            "REPL helpers:",
            "  help [topic]    show detailed help for a command or helper",
            "  ports           list COM ports",
            "  open COM3       switch ports",
            f"  baud [rate]     show or change baud rate, default {BAUDRATE}",
            "  verify          run interface verification",
            "  ascii <text>    send raw ASCII bytes",
            "  hex <hex>       send raw hex bytes",
            "  bytes <ints>    send raw byte values",
            "  quit            exit",
            "",
            "Use `help a`, `help F`, or `help baud` for command-specific details.",
        ]
        return "\n".join(lines)
    normalized = command.lstrip("-")
    spec = COMMAND_SPECS.get(normalized)
    if spec is not None:
        return spec.help_text()
    topic = HELP_TOPICS.get(normalized)
    if topic is not None:
        return topic
    raise KeyError(f"unknown command: {command}")


__all__ = [
    "BAUDRATE",
    "BYTESIZE",
    "COMMAND_SPECS",
    "CommandSpec",
    "DECIMAL_COMMANDS",
    "HotplatePortOpenError",
    "IMMEDIATE_COMMANDS",
    "LHSHotplate",
    "MAX_PLATE_TEMP_C",
    "MAX_PLATE_TEMP_F",
    "MAX_PROBE_TEMP_C",
    "MAX_PROBE_TEMP_F",
    "MAX_RAMP_C",
    "MAX_RAMP_F",
    "MAX_RAMP_RAW",
    "MAX_STIR_RAW",
    "MAX_STIR_RPM",
    "MIN_PLATE_TEMP_C",
    "MIN_PLATE_TEMP_F",
    "MIN_PROBE_TEMP_C",
    "MIN_PROBE_TEMP_F",
    "MIN_TEMP_RAW",
    "PARITY",
    "RAW16_COMMANDS",
    "STATUS_PLATE_MODE",
    "STATUS_PROBE_MODE",
    "STOPBITS",
    "SnapshotFrame",
    "TransactionResult",
    "VerificationResult",
    "available_ports",
    "command_help_text",
    "interpret_result",
    "parse_byte_token",
    "parse_hex_bytes",
    "parse_int",
    "ramp_c_from_raw",
    "ramp_f_from_raw",
    "ramp_raw_from_c",
    "ramp_raw_from_f",
    "stir_raw_from_rpm",
    "stir_rpm_from_raw",
    "temp_c_from_raw",
    "temp_f_from_raw",
    "temp_raw_from_c",
    "temp_raw_from_f",
]
