from __future__ import annotations

import ctypes
import heapq
import json
import math
import time
import tkinter as tk
from concurrent.futures import Future, ThreadPoolExecutor
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from tkinter import filedialog, messagebox, ttk
from typing import Callable, Optional

from .core import (
    BAUDRATE,
    LHSHotplate,
    MAX_PLATE_TEMP_C,
    MAX_PLATE_TEMP_F,
    MAX_RAMP_C,
    MAX_RAMP_F,
    MAX_RAMP_RAW,
    MAX_STIR_RAW,
    MAX_STIR_RPM,
    MIN_PLATE_TEMP_C,
    MIN_PLATE_TEMP_F,
    MIN_TEMP_RAW,
    SnapshotFrame,
    TransactionResult,
    VerificationResult,
    available_ports,
    command_help_text,
    ramp_c_from_raw,
    ramp_f_from_raw,
    ramp_raw_from_c,
    ramp_raw_from_f,
    stir_raw_from_rpm,
    stir_rpm_from_raw,
    temp_c_from_raw,
    temp_f_from_raw,
    temp_raw_from_c,
    temp_raw_from_f,
)
from .programs import HotplateProgram, ProgramStep, sample_program
from .repl import execute_command_text


BASE_TITLE = "LHS/Dataplate/046440 Hotplate Serial Control Panel"
DEG = "\N{DEGREE SIGN}"
UNIT_CHOICES = (f"{DEG}C", f"{DEG}F", "raw")
TEMP_TARGET_CHOICES = (("plate", "Plate"), ("probe", "Probe"))
ROLLING_WINDOW_S = 300.0
PROBE_MISSING_C = -100.0
FRAME_BYTE_LABELS = (
    ("byte 01", "mode flags"),
    ("byte 02", "stir measured raw"),
    ("byte 03", "probe temperature low"),
    ("byte 04", "probe temperature high"),
    ("byte 05", "plate temperature low"),
    ("byte 06", "plate temperature high"),
    ("byte 07", "active setpoint low"),
    ("byte 08", "active setpoint high"),
    ("byte 09", "ramp low"),
    ("byte 10", "ramp high"),
)


def resolve_toplevel_hwnd(widget: tk.Misc) -> int:
    try:
        widget.update_idletasks()
        hwnd = int(widget.winfo_id())
        user32 = ctypes.windll.user32
        GA_ROOT = 2
        root_hwnd = int(user32.GetAncestor(hwnd, GA_ROOT))
        return root_hwnd or hwnd
    except Exception:
        return int(widget.winfo_id())


@dataclass(order=True)
class ScheduledJob:
    due_at: float
    description: str
    action: Callable[[], None]


class PlotCanvas(tk.Canvas):
    def __init__(self, master: tk.Misc, *, title: str, y_label: str, **kwargs) -> None:
        super().__init__(master, highlightthickness=0, borderwidth=0, **kwargs)
        self.title = title
        self.y_label = y_label
        self.series: list[tuple[str, list[tuple[float, float]], str]] = []
        self.window_start: Optional[float] = None
        self.window_span: Optional[float] = None
        self.colors: dict[str, str] = {
            "plot_bg": "#FFFFFF",
            "plot_border": "#CBD5E1",
            "plot_grid": "#D7E0EA",
            "plot_axis": "#475569",
            "plot_title": "#0F172A",
        }

    def set_series(self, series: list[tuple[str, list[tuple[float, float]], str]]) -> None:
        self.series = series
        self.redraw()

    def set_theme(self, colors: dict[str, str]) -> None:
        self.colors = colors
        self.configure(background=colors["plot_bg"], highlightbackground=colors["plot_bg"])
        self.redraw()

    def set_labels(self, *, title: Optional[str] = None, y_label: Optional[str] = None) -> None:
        if title is not None:
            self.title = title
        if y_label is not None:
            self.y_label = y_label
        self.redraw()

    def set_window(self, start: Optional[float], span: Optional[float]) -> None:
        self.window_start = start
        self.window_span = span
        self.redraw()

    def redraw(self) -> None:
        self.delete("all")
        width = max(1, self.winfo_width())
        height = max(1, self.winfo_height())
        left = 58
        right = width - 18
        top = 48
        bottom = height - 40
        self.create_text(10, 12, anchor="nw", text=self.title, fill=self.colors["plot_title"], font=("Segoe UI", 11))
        self.create_text(10, 34, anchor="nw", text=self.y_label, fill=self.colors["plot_axis"], font=("Segoe UI", 9))
        self.create_rectangle(left, top, right, bottom, outline=self.colors["plot_border"], width=1)
        for index in range(1, 5):
            y = top + ((bottom - top) * index / 5.0)
            self.create_line(left, y, right, y, fill=self.colors["plot_grid"])

        points = [point for _, values, _ in self.series for point in values]
        if not points:
            self.create_text((left + right) / 2, (top + bottom) / 2, text="No data yet", fill=self.colors["plot_axis"], font=("Segoe UI", 10))
            return

        xs = [point[0] for point in points]
        all_min_x = min(xs)
        all_max_x = max(xs)
        min_x = all_min_x
        max_x = all_max_x
        if self.window_start is not None and self.window_span is not None and all_max_x - all_min_x > self.window_span:
            min_x = max(all_min_x, self.window_start)
            max_x = min(all_max_x, self.window_start + self.window_span)

        visible_points = [
            (x_value, y_value)
            for _, values, _ in self.series
            for (x_value, y_value) in values
            if min_x <= x_value <= max_x
        ]
        if not visible_points:
            visible_points = points
            min_x = all_min_x
            max_x = all_max_x

        ys = [point[1] for point in visible_points]
        min_y = min(ys)
        max_y = max(ys)
        if max_x <= min_x:
            max_x = min_x + 1.0
        if max_y <= min_y:
            max_y = min_y + 1.0

        tick_start = math.ceil(min_x)
        tick_end = math.floor(max_x)
        for tick in range(tick_start, tick_end + 1):
            x = left + ((tick - min_x) / (max_x - min_x)) * (right - left)
            tick_len = 10 if tick % 10 == 0 else 7 if tick % 5 == 0 else 4
            self.create_line(x, bottom, x, bottom + tick_len, fill=self.colors["plot_axis"])
            if tick % 10 == 0:
                self.create_text(x, bottom + 15, anchor="n", text=str(tick), fill=self.colors["plot_axis"], font=("Segoe UI", 8))

        for legend_index, (name, values, color) in enumerate(self.series):
            visible_values = [(x_value, y_value) for (x_value, y_value) in values if min_x <= x_value <= max_x]
            if not visible_values:
                continue
            if len(visible_values) == 1:
                x_value, y_value = visible_values[0]
                x = left + ((x_value - min_x) / (max_x - min_x)) * (right - left)
                y = bottom - ((y_value - min_y) / (max_y - min_y)) * (bottom - top)
                self.create_oval(x - 3, y - 3, x + 3, y + 3, fill=color, outline=color)
            else:
                coords: list[float] = []
                for x_value, y_value in visible_values:
                    x = left + ((x_value - min_x) / (max_x - min_x)) * (right - left)
                    y = bottom - ((y_value - min_y) / (max_y - min_y)) * (bottom - top)
                    coords.extend((x, y))
                self.create_line(*coords, fill=color, width=2, smooth=True)
            self.create_text(right - 8, top - 16 + 14 * legend_index, anchor="ne", text=name, fill=color, font=("Segoe UI", 9, "bold"))

        self.create_text(left - 6, bottom, anchor="e", text=_format_display_number(min_y), fill=self.colors["plot_axis"], font=("Segoe UI", 8))
        self.create_text(left - 6, top, anchor="e", text=_format_display_number(max_y), fill=self.colors["plot_axis"], font=("Segoe UI", 8))


def _format_display_number(value: float | int) -> str:
    if isinstance(value, int):
        return str(value)
    if abs(value - round(value)) < 0.05:
        return str(int(round(value)))
    return f"{value:.1f}"


def _temp_unit_label(unit_mode: str) -> str:
    return {"C": f"{DEG}C", "F": f"{DEG}F", "raw": "raw"}[unit_mode]


def _normalize_unit_mode(unit_mode: str) -> str:
    return {f"{DEG}C": "C", f"{DEG}F": "F", "C": "C", "F": "F", "raw": "raw"}.get(unit_mode, "C")


def _ramp_unit_label(unit_mode: str) -> str:
    return {"C": f"{DEG}C/hour", "F": f"{DEG}F/hour", "raw": "raw"}[unit_mode]


def _stir_unit_label(unit_mode: str) -> str:
    return "raw" if unit_mode == "raw" else "RPM"


def _temp_value_from_raw(raw: int, unit_mode: str) -> float:
    if unit_mode == "C":
        return temp_c_from_raw(raw)
    if unit_mode == "F":
        return temp_f_from_raw(raw)
    return float(raw)


def _temp_value_to_canonical(value: int, unit_mode: str) -> int:
    if unit_mode == "C":
        return value
    if unit_mode == "F":
        return int(round(temp_c_from_raw(temp_raw_from_f(value))))
    return int(round(temp_c_from_raw(value)))


def _temp_value_from_canonical(value_c: int, unit_mode: str) -> float:
    if unit_mode == "C":
        return float(value_c)
    raw = temp_raw_from_c(value_c)
    if unit_mode == "F":
        return temp_f_from_raw(raw)
    return float(raw)


def _ramp_value_from_raw(raw: int, unit_mode: str) -> float:
    if unit_mode == "C":
        return ramp_c_from_raw(raw)
    if unit_mode == "F":
        return ramp_f_from_raw(raw)
    return float(raw)


def _ramp_value_to_canonical(value: int, unit_mode: str) -> int:
    if unit_mode == "C":
        return value
    if unit_mode == "F":
        return int(round(ramp_c_from_raw(ramp_raw_from_f(value))))
    return int(round(ramp_c_from_raw(value)))


def _ramp_value_from_canonical(value_c: int, unit_mode: str) -> float:
    if unit_mode == "C":
        return float(value_c)
    raw = ramp_raw_from_c(value_c)
    if unit_mode == "F":
        return ramp_f_from_raw(raw)
    return float(raw)


def _stir_value_from_raw(raw: int, unit_mode: str) -> float:
    if unit_mode == "raw":
        return float(raw)
    return float(stir_rpm_from_raw(raw))


def _stir_value_to_canonical(value: int, unit_mode: str) -> int:
    if unit_mode == "raw":
        return stir_rpm_from_raw(value)
    return value


def _stir_value_from_canonical(value_rpm: int, unit_mode: str) -> float:
    if unit_mode == "raw":
        return float(stir_raw_from_rpm(value_rpm))
    return float(value_rpm)


def _temp_range_for_unit(unit_mode: str) -> tuple[int, int]:
    if unit_mode == "C":
        return MIN_PLATE_TEMP_C, MAX_PLATE_TEMP_C
    if unit_mode == "F":
        return MIN_PLATE_TEMP_F, MAX_PLATE_TEMP_F
    return MIN_TEMP_RAW, 0xAFC8


def _ramp_range_for_unit(unit_mode: str) -> tuple[int, int]:
    if unit_mode == "C":
        return 0, MAX_RAMP_C
    if unit_mode == "F":
        return 0, MAX_RAMP_F
    return 0, MAX_RAMP_RAW


def _stir_range_for_unit(unit_mode: str) -> tuple[int, int]:
    if unit_mode == "raw":
        return 0, MAX_STIR_RAW
    return 0, MAX_STIR_RPM


class HotplateGuiApp:
    def __init__(self) -> None:
        self.root = tk.Tk()
        self.root.title(BASE_TITLE)
        self.root.geometry("1560x980")
        self.root.protocol("WM_DELETE_WINDOW", self.on_close)
        self.style = ttk.Style(self.root)

        self.executor = ThreadPoolExecutor(max_workers=1, thread_name_prefix="lhs-hotplate")
        self.client: Optional[LHSHotplate] = None
        self.pending_poll: Optional[Future] = None
        self.current_program: Optional[HotplateProgram] = None
        self.program_start: float = 0.0
        self.program_cursor: int = 0
        self.program_active_index: Optional[int] = None
        self.jobs: list[ScheduledJob] = []
        self.history_start = time.monotonic()
        self.latest_snapshot: Optional[SnapshotFrame] = None
        self.capture_path: Optional[Path] = None
        self.capture_active = False
        self.baudrate = BAUDRATE
        self.disconnected_warning_active = False
        self.watchdog_warning_active = False
        self.warning_flash_on = False
        self.graph_auto_follow = True
        self.watchdog_enabled = True
        self.mode_history: list[tuple[float, Optional[str]]] = []
        self.target_history_c: dict[str, list[tuple[float, float]]] = {"plate": [], "probe": []}

        self.plate_history_c: list[tuple[float, float]] = []
        self.probe_history_c: list[tuple[float, float]] = []
        self.plate_history_raw: list[tuple[float, float]] = []
        self.probe_history_raw: list[tuple[float, float]] = []
        self.stir_history_rpm: list[tuple[float, float]] = []
        self.stir_history_raw: list[tuple[float, float]] = []

        self.port_var = tk.StringVar()
        self.connection_var = tk.StringVar(value="Disconnected")
        self.feedback_var = tk.StringVar(value="Ready")
        self.capture_var = tk.StringVar(value="Capture off")
        self.baud_var = tk.StringVar(value=f"Baud {self.baudrate}")
        self.dark_mode_var = tk.BooleanVar(value=False)
        self.control_unit_var = tk.StringVar(value=f"{DEG}C")
        self.program_unit_var = tk.StringVar(value=f"{DEG}C")
        self.temp_target_mode_var = tk.StringVar(value="plate")
        self.show_probe_trace_var = tk.BooleanVar(value=False)
        self.watchdog_enabled_var = tk.BooleanVar(value=True)
        self.graph_view_var = tk.DoubleVar(value=0.0)
        self.graph_view_label_var = tk.StringVar(value="History: 0 to 300 s (live)")

        self.plate_temp_var = tk.StringVar(value="--")
        self.probe_temp_var = tk.StringVar(value="--")
        self.stir_var = tk.StringVar(value="--")
        self.setpoint_var = tk.StringVar(value="--")
        self.ramp_var = tk.StringVar(value="--")
        self.mode_var = tk.StringVar(value="--")
        self.status_var = tk.StringVar(value="No data")
        self.status_bits_var = tk.StringVar(value=self._build_status_bits_text(None))

        self.live_plate_label_var = tk.StringVar()
        self.live_probe_label_var = tk.StringVar()
        self.live_stir_label_var = tk.StringVar()
        self.live_setpoint_label_var = tk.StringVar()
        self.live_ramp_label_var = tk.StringVar()
        self.live_mode_label_var = tk.StringVar(value="Mode bits")
        self.live_status_label_var = tk.StringVar(value="Status summary")

        self.plate_target_var = tk.IntVar(value=100)
        self.plate_delay_var = tk.StringVar(value="0")
        self.plate_off_var = tk.StringVar(value="0")
        self.stir_target_var = tk.IntVar(value=300)
        self.stir_delay_var = tk.StringVar(value="0")
        self.stir_off_var = tk.StringVar(value="0")
        self.ramp_target_var = tk.IntVar(value=10)

        self.plate_range_min_var = tk.StringVar()
        self.plate_range_max_var = tk.StringVar()
        self.stir_range_min_var = tk.StringVar()
        self.stir_range_max_var = tk.StringVar()

        self.temp_control_title_var = tk.StringVar()
        self.temp_send_button_var = tk.StringVar()
        self.stir_control_title_var = tk.StringVar()
        self.ramp_control_title_var = tk.StringVar()
        self.plate_delay_label_var = tk.StringVar(value="Delay on (s)")
        self.plate_off_label_var = tk.StringVar(value="Off after (s)")
        self.stir_delay_label_var = tk.StringVar(value="Delay on (s)")
        self.stir_off_label_var = tk.StringVar(value="Off after (s)")

        self.program_name_var = tk.StringVar(value="untitled_program")
        self.step_offset_var = tk.StringVar(value="0")
        self.step_plate_var = tk.StringVar(value="")
        self.step_probe_var = tk.StringVar(value="")
        self.step_stir_var = tk.StringVar(value="")
        self.step_ramp_var = tk.StringVar(value="")
        self.step_comment_var = tk.StringVar(value="")
        self.program_status_var = tk.StringVar(value="No program running")

        self.program_offset_label_var = tk.StringVar(value="Offset (s)")
        self.program_plate_label_var = tk.StringVar()
        self.program_probe_label_var = tk.StringVar()
        self.program_stir_label_var = tk.StringVar()
        self.program_ramp_label_var = tk.StringVar()
        self.program_comment_label_var = tk.StringVar(value="Comment")

        self.repl_input_var = tk.StringVar()

        self._build_ui()
        self._apply_theme()
        self._update_control_units()
        self._update_program_units()
        self.refresh_ports()
        self.notebook.bind("<<NotebookTabChanged>>", self._on_tab_changed)
        self.root.after(150, self._set_initial_sashes)
        self.root.after(900, self._set_initial_sashes)
        self.root.after(1800, self._set_initial_sashes)
        self.root.after(600, self._poll_snapshot)
        self.root.after(250, self._process_jobs)
        self.root.after(500, self._flash_disconnected_warning)

    def _build_ui(self) -> None:
        main = ttk.Frame(self.root, padding=10)
        main.pack(fill="both", expand=True)

        connection = ttk.LabelFrame(main, text="Connection")
        connection.pack(fill="x")
        connection.columnconfigure(10, weight=1)
        self.port_menu = ttk.OptionMenu(connection, self.port_var, "")
        self.port_menu.configure(width=18)
        self.port_menu.grid(row=0, column=0, padx=6, pady=6, sticky="w")
        ttk.Button(connection, text="Refresh Ports", command=self.refresh_ports).grid(row=0, column=1, padx=6, pady=6)
        ttk.Button(connection, text="Connect", command=self.connect).grid(row=0, column=2, padx=6, pady=6)
        ttk.Button(connection, text="Disconnect", command=self.disconnect).grid(row=0, column=3, padx=6, pady=6)
        ttk.Button(connection, text="Verify", command=self.verify_interface).grid(row=0, column=4, padx=6, pady=6)
        ttk.Label(connection, textvariable=self.connection_var).grid(row=0, column=5, padx=12, pady=6, sticky="w")
        ttk.Label(connection, textvariable=self.baud_var).grid(row=0, column=6, padx=6, pady=6, sticky="w")
        ttk.Button(connection, text="Start Capture", command=self.start_capture).grid(row=0, column=7, padx=6, pady=6)
        ttk.Button(connection, text="Stop Capture", command=self.stop_capture).grid(row=0, column=8, padx=6, pady=6)
        ttk.Checkbutton(connection, text="Dark Mode", variable=self.dark_mode_var, command=self._apply_theme).grid(row=0, column=9, padx=6, pady=6)
        self.disconnect_warning_label = tk.Label(
            connection,
            text="warning - plate disconnected",
            font=("Segoe UI", 9, "bold"),
            padx=10,
            pady=4,
        )
        self.disconnect_warning_label.grid(row=0, column=11, padx=(10, 6), pady=6, sticky="e")
        self.disconnect_warning_label.grid_remove()
        self.watchdog_warning_label = tk.Label(
            connection,
            text="warning - thermal runaway watchdog triggered",
            font=("Segoe UI", 9, "bold"),
            padx=10,
            pady=4,
            cursor="hand2",
        )
        self.watchdog_warning_label.grid(row=1, column=11, padx=(10, 6), pady=(0, 6), sticky="e")
        self.watchdog_warning_label.bind("<Button-1>", self._clear_watchdog_warning)
        self.watchdog_warning_label.grid_remove()
        ttk.Label(connection, textvariable=self.capture_var).grid(row=1, column=0, columnspan=4, padx=6, pady=(0, 6), sticky="w")
        ttk.Label(connection, textvariable=self.feedback_var).grid(row=1, column=4, columnspan=8, padx=6, pady=(0, 6), sticky="w")

        self.notebook = ttk.Notebook(main)
        self.notebook.pack(fill="both", expand=True, pady=(10, 0))

        control_tab = ttk.Frame(self.notebook, padding=10)
        program_tab = ttk.Frame(self.notebook, padding=10)
        repl_tab = ttk.Frame(self.notebook, padding=10)
        self.notebook.add(control_tab, text="Control")
        self.notebook.add(program_tab, text="Programs")
        self.notebook.add(repl_tab, text="REPL")

        self._build_control_tab(control_tab)
        self._build_program_tab(program_tab)
        self._build_repl_tab(repl_tab)

    def _build_control_tab(self, parent: ttk.Frame) -> None:
        unit_row = ttk.Frame(parent)
        unit_row.pack(fill="x", pady=(0, 8))
        ttk.Label(unit_row, text="Unit").pack(side="left")
        self.control_units_menu = ttk.OptionMenu(unit_row, self.control_unit_var, self.control_unit_var.get(), *UNIT_CHOICES, command=lambda _value=None: self._update_control_units())
        self.control_units_menu.configure(width=8)
        self.control_units_menu.pack(side="left", padx=(6, 0))

        self.control_pane = ttk.Panedwindow(parent, orient="vertical")
        self.control_pane.pack(fill="both", expand=True)

        top_row = ttk.Panedwindow(self.control_pane, orient="horizontal")
        self.control_pane.add(top_row, weight=3)

        live = ttk.LabelFrame(top_row, text="Live Readout", padding=8)
        top_row.add(live, weight=2)

        live_rows = [
            (self.live_plate_label_var, self.plate_temp_var),
            (self.live_probe_label_var, self.probe_temp_var),
            (self.live_stir_label_var, self.stir_var),
            (self.live_setpoint_label_var, self.setpoint_var),
            (self.live_ramp_label_var, self.ramp_var),
            (self.live_mode_label_var, self.mode_var),
            (self.live_status_label_var, self.status_var),
        ]
        for index, (label_var, value_var) in enumerate(live_rows):
            ttk.Label(live, textvariable=label_var).grid(row=index, column=0, sticky="w", padx=(0, 12), pady=3)
            ttk.Label(live, textvariable=value_var).grid(row=index, column=1, sticky="w", pady=3)

        ttk.Separator(live, orient="horizontal").grid(row=len(live_rows), column=0, columnspan=2, sticky="ew", pady=(8, 8))
        ttk.Label(live, text="F frame bytes / bit view").grid(row=len(live_rows) + 1, column=0, columnspan=2, sticky="w", pady=(0, 4))
        self.status_bits_text = tk.Text(live, height=18, wrap="none", font=("Consolas", 9), borderwidth=0, highlightthickness=0)
        self.status_bits_text.grid(row=len(live_rows) + 2, column=0, columnspan=2, sticky="nsew")
        self.status_bits_text.insert("1.0", self.status_bits_var.get())
        self.status_bits_text.configure(state="disabled")
        live.columnconfigure(1, weight=1)
        live.rowconfigure(len(live_rows) + 2, weight=1)

        controls = ttk.LabelFrame(top_row, text="Manual Control", padding=8)
        top_row.add(controls, weight=3)

        temp_frame = ttk.LabelFrame(controls, text="", padding=8)
        self.temp_frame = temp_frame
        temp_frame.pack(fill="x", pady=(0, 10))
        target_mode_row = ttk.Frame(temp_frame)
        target_mode_row.grid(row=0, column=0, columnspan=6, sticky="w", pady=(0, 8))
        ttk.Label(target_mode_row, text="Target").pack(side="left")
        for value, label in TEMP_TARGET_CHOICES:
            ttk.Radiobutton(
                target_mode_row,
                text=label,
                value=value,
                variable=self.temp_target_mode_var,
                command=self._update_temp_target_labels,
            ).pack(side="left", padx=(8, 0))
        self.plate_scale = tk.Scale(temp_frame, from_=0, to=400, orient="horizontal", variable=self.plate_target_var, resolution=1, length=520, showvalue=False)
        self.plate_scale.grid(row=1, column=0, columnspan=6, sticky="ew")
        ttk.Label(temp_frame, textvariable=self.plate_range_min_var).grid(row=2, column=0, sticky="w")
        ttk.Label(temp_frame, textvariable=self.plate_range_max_var).grid(row=2, column=5, sticky="e")
        temp_entry_row = ttk.Frame(temp_frame)
        temp_entry_row.grid(row=3, column=0, columnspan=6, sticky="w", pady=(8, 0))
        ttk.Entry(temp_entry_row, textvariable=self.plate_target_var, width=8).pack(side="left")
        ttk.Label(temp_entry_row, textvariable=self.plate_delay_label_var).pack(side="left", padx=(8, 4))
        ttk.Entry(temp_entry_row, textvariable=self.plate_delay_var, width=7).pack(side="left")
        ttk.Label(temp_entry_row, textvariable=self.plate_off_label_var).pack(side="left", padx=(8, 4))
        ttk.Entry(temp_entry_row, textvariable=self.plate_off_var, width=7).pack(side="left")
        temp_button_row = ttk.Frame(temp_frame)
        temp_button_row.grid(row=4, column=0, columnspan=6, sticky="w", pady=(8, 0))
        ttk.Button(temp_button_row, textvariable=self.temp_send_button_var, command=self.send_plate_target).pack(side="left")
        ttk.Button(temp_button_row, text="Heater Off (C/e)", command=self.turn_heater_off).pack(side="left", padx=(8, 0))
        temp_frame.columnconfigure(0, weight=1)

        stir_frame = ttk.LabelFrame(controls, text="", padding=8)
        self.stir_frame = stir_frame
        stir_frame.pack(fill="x", pady=(0, 10))
        self.stir_scale = tk.Scale(stir_frame, from_=0, to=1500, orient="horizontal", variable=self.stir_target_var, resolution=1, length=520, showvalue=False)
        self.stir_scale.grid(row=0, column=0, columnspan=6, sticky="ew")
        ttk.Label(stir_frame, textvariable=self.stir_range_min_var).grid(row=1, column=0, sticky="w")
        ttk.Label(stir_frame, textvariable=self.stir_range_max_var).grid(row=1, column=5, sticky="e")
        stir_entry_row = ttk.Frame(stir_frame)
        stir_entry_row.grid(row=2, column=0, columnspan=6, sticky="w", pady=(8, 0))
        ttk.Entry(stir_entry_row, textvariable=self.stir_target_var, width=8).pack(side="left")
        ttk.Label(stir_entry_row, textvariable=self.stir_delay_label_var).pack(side="left", padx=(8, 4))
        ttk.Entry(stir_entry_row, textvariable=self.stir_delay_var, width=7).pack(side="left")
        ttk.Label(stir_entry_row, textvariable=self.stir_off_label_var).pack(side="left", padx=(8, 4))
        ttk.Entry(stir_entry_row, textvariable=self.stir_off_var, width=7).pack(side="left")
        stir_button_row = ttk.Frame(stir_frame)
        stir_button_row.grid(row=3, column=0, columnspan=6, sticky="w", pady=(8, 0))
        ttk.Button(stir_button_row, text="Send Stir Target", command=self.send_stir_target).pack(side="left")
        ttk.Button(stir_button_row, text="Stir Off", command=lambda: self._submit_serial(lambda client: client.set_stir_rpm(0), "Set stir target to 0")).pack(side="left", padx=(8, 0))
        stir_frame.columnconfigure(0, weight=1)

        ramp_frame = ttk.LabelFrame(controls, text="", padding=8)
        self.ramp_frame = ramp_frame
        ramp_frame.pack(fill="x")
        ramp_row = ttk.Frame(ramp_frame)
        ramp_row.pack(fill="x")
        ttk.Entry(ramp_row, textvariable=self.ramp_target_var, width=8).pack(side="left")
        self.ramp_units_label = ttk.Label(ramp_row, text="")
        self.ramp_units_label.pack(side="left", padx=(8, 12))
        ttk.Button(ramp_row, text="Send Ramp", command=self.send_ramp_target).pack(side="left")

        graphs_container = ttk.Frame(self.control_pane)
        self.control_pane.add(graphs_container, weight=2)

        graph_toolbar = ttk.Frame(graphs_container)
        graph_toolbar.pack(fill="x", pady=(0, 6))
        ttk.Button(graph_toolbar, text="Clear", command=self.clear_graph_history).pack(side="left")
        ttk.Checkbutton(graph_toolbar, text="Show Probe Trace", variable=self.show_probe_trace_var, command=self._refresh_plots).pack(side="left", padx=(12, 0))
        ttk.Checkbutton(graph_toolbar, text="Thermal Watchdog", variable=self.watchdog_enabled_var, command=self._on_watchdog_toggle).pack(side="left", padx=(12, 0))
        ttk.Label(graph_toolbar, textvariable=self.graph_view_label_var).pack(side="left", padx=(14, 10))
        self.graph_view_scale = tk.Scale(
            graph_toolbar,
            from_=0,
            to=0,
            orient="horizontal",
            variable=self.graph_view_var,
            resolution=1,
            length=340,
            showvalue=False,
            command=self._on_graph_view_changed,
            state="disabled",
        )
        self.graph_view_scale.pack(side="left", fill="x", expand=True)
        self.graph_view_scale.bind("<ButtonPress-1>", lambda _event: setattr(self, "graph_auto_follow", False))

        self.graphs_pane = ttk.Panedwindow(graphs_container, orient="vertical")
        self.graphs_pane.pack(fill="both", expand=True)

        temp_plot_frame = ttk.Frame(self.graphs_pane)
        self.temp_plot = PlotCanvas(temp_plot_frame, title="Temperature History", y_label=f"{DEG}C", height=260)
        self.temp_plot.pack(fill="both", expand=True)
        self.temp_plot.bind("<Configure>", lambda _event: self.temp_plot.redraw())
        self.graphs_pane.add(temp_plot_frame, weight=1)

        stir_plot_frame = ttk.Frame(self.graphs_pane)
        self.stir_plot = PlotCanvas(stir_plot_frame, title="Stir History", y_label="RPM", height=260)
        self.stir_plot.pack(fill="both", expand=True)
        self.stir_plot.bind("<Configure>", lambda _event: self.stir_plot.redraw())
        self.graphs_pane.add(stir_plot_frame, weight=1)

    def _build_program_tab(self, parent: ttk.Frame) -> None:
        top = ttk.Frame(parent)
        top.pack(fill="x")
        ttk.Label(top, text="Program name").grid(row=0, column=0, padx=6, pady=6, sticky="w")
        ttk.Entry(top, textvariable=self.program_name_var, width=28).grid(row=0, column=1, padx=6, pady=6, sticky="w")
        ttk.Label(top, text="Unit").grid(row=0, column=2, padx=(18, 6), pady=6, sticky="w")
        self.program_units_menu = ttk.OptionMenu(top, self.program_unit_var, self.program_unit_var.get(), *UNIT_CHOICES, command=lambda _value=None: self._update_program_units())
        self.program_units_menu.configure(width=8)
        self.program_units_menu.grid(row=0, column=3, padx=6, pady=6, sticky="w")
        ttk.Button(top, text="Load CSV", command=self.load_program_csv).grid(row=0, column=4, padx=6, pady=6)
        ttk.Button(top, text="Save CSV", command=self.save_program_csv).grid(row=0, column=5, padx=6, pady=6)
        ttk.Button(top, text="Load Sample", command=self.load_sample_program).grid(row=0, column=6, padx=6, pady=6)
        ttk.Button(top, text="Run Program", command=self.run_program).grid(row=0, column=7, padx=6, pady=6)
        ttk.Button(top, text="Stop Program", command=self.stop_program).grid(row=0, column=8, padx=6, pady=6)
        ttk.Label(top, textvariable=self.program_status_var).grid(row=0, column=9, padx=12, pady=6, sticky="w")

        editor = ttk.LabelFrame(parent, text="Step Editor", padding=8)
        editor.pack(fill="x", pady=(10, 10))
        fields = [
            (self.program_offset_label_var, self.step_offset_var, 12),
            (self.program_plate_label_var, self.step_plate_var, 12),
            (self.program_probe_label_var, self.step_probe_var, 12),
            (self.program_stir_label_var, self.step_stir_var, 12),
            (self.program_ramp_label_var, self.step_ramp_var, 12),
            (self.program_comment_label_var, self.step_comment_var, 28),
        ]
        for column, (label_var, variable, width) in enumerate(fields):
            ttk.Label(editor, textvariable=label_var).grid(row=0, column=column, padx=4, pady=4, sticky="w")
            ttk.Entry(editor, textvariable=variable, width=width).grid(row=1, column=column, padx=4, pady=4, sticky="w")
        ttk.Button(editor, text="Add Step", command=self.add_program_step).grid(row=1, column=len(fields), padx=6, pady=4)
        ttk.Button(editor, text="Update Selected", command=self.update_program_step).grid(row=1, column=len(fields) + 1, padx=6, pady=4)
        ttk.Button(editor, text="Remove Selected", command=self.remove_program_step).grid(row=1, column=len(fields) + 2, padx=6, pady=4)
        ttk.Button(editor, text="Clear All", command=self.clear_all_program_steps).grid(row=1, column=len(fields) + 3, padx=6, pady=4)

        columns = ("offset_s", "plate_c", "probe_c", "stir_rpm", "ramp_c_per_hour", "comment")
        self.program_tree = ttk.Treeview(parent, columns=columns, show="headings", height=18)
        self.program_tree.tag_configure("active", background="#DBEAFE", foreground="#111827")
        for column in columns:
            self.program_tree.heading(column, text=column)
            self.program_tree.column(column, width=120 if column != "comment" else 280, stretch=column == "comment")
        self.program_tree.pack(fill="both", expand=True)
        self.program_tree.bind("<<TreeviewSelect>>", self._on_program_select)

    def _build_repl_tab(self, parent: ttk.Frame) -> None:
        pane = ttk.Panedwindow(parent, orient="vertical")
        pane.pack(fill="both", expand=True)

        help_frame = ttk.Frame(pane)
        ttk.Label(help_frame, text="Quick Help", font=("Segoe UI", 10, "bold")).pack(anchor="w", pady=(0, 6))
        help_text_wrap = ttk.Frame(help_frame)
        help_text_wrap.pack(fill="both", expand=True)
        self.help_text = tk.Text(help_text_wrap, height=20, wrap="word", borderwidth=0, highlightthickness=0)
        help_scroll = ttk.Scrollbar(help_text_wrap, orient="vertical", command=self.help_text.yview, style="Vertical.TScrollbar")
        self.help_text.configure(yscrollcommand=help_scroll.set)
        self.help_text.pack(side="left", fill="both", expand=True)
        help_scroll.pack(side="right", fill="y")
        self.help_text.vbar = help_scroll  # type: ignore[attr-defined]
        self.help_text.insert("1.0", command_help_text())
        self.help_text.configure(state="disabled")
        pane.add(help_frame, weight=2)

        repl_frame = ttk.Frame(pane)
        repl_frame.rowconfigure(1, weight=1)
        repl_frame.columnconfigure(0, weight=1)
        ttk.Label(repl_frame, text="REPL", font=("Segoe UI", 10, "bold")).grid(row=0, column=0, sticky="w", pady=(0, 6))
        repl_text_wrap = ttk.Frame(repl_frame)
        repl_text_wrap.grid(row=1, column=0, sticky="nsew")
        repl_text_wrap.rowconfigure(0, weight=1)
        repl_text_wrap.columnconfigure(0, weight=1)
        self.repl_output = tk.Text(repl_text_wrap, height=20, wrap="word", borderwidth=0, highlightthickness=0)
        repl_scroll = ttk.Scrollbar(repl_text_wrap, orient="vertical", command=self.repl_output.yview, style="Vertical.TScrollbar")
        self.repl_output.configure(yscrollcommand=repl_scroll.set)
        self.repl_output.grid(row=0, column=0, sticky="nsew")
        repl_scroll.grid(row=0, column=1, sticky="ns")
        self.repl_output.vbar = repl_scroll  # type: ignore[attr-defined]
        entry_row = ttk.Frame(repl_frame, height=42)
        entry_row.grid(row=2, column=0, sticky="ew", pady=(8, 0))
        entry_row.grid_propagate(False)
        entry_row.columnconfigure(0, weight=1)
        entry_row.rowconfigure(0, minsize=32)
        self.repl_entry = ttk.Entry(entry_row, textvariable=self.repl_input_var)
        self.repl_entry.grid(row=0, column=0, sticky="nsew")
        self.repl_entry.bind("<Return>", self._on_repl_enter)
        ttk.Button(entry_row, text="Send", command=self.send_repl_command).grid(row=0, column=1, padx=(8, 0), sticky="ns")
        pane.add(repl_frame, weight=3)
        self.repl_pane = pane

    def _set_initial_sashes(self) -> None:
        self.root.update_idletasks()
        try:
            self.control_pane.sashpos(0, 480)
        except Exception:
            pass
        try:
            total = self.graphs_pane.winfo_height() or 520
            self.graphs_pane.sashpos(0, int(total / 2))
        except Exception:
            pass
        try:
            self.repl_pane.sashpos(0, 560)
        except Exception:
            pass

    def _on_tab_changed(self, _event=None) -> None:
        selected = self.notebook.tab(self.notebook.select(), "text")
        if selected == "REPL":
            self.root.after(50, self._set_initial_sashes)

    def _on_repl_enter(self, _event=None) -> str:
        self.send_repl_command()
        return "break"

    def _theme_palette(self) -> dict[str, str]:
        if self.dark_mode_var.get():
            return {
                "bg": "#111827",
                "panel": "#172033",
                "panel_alt": "#0F172A",
                "fg": "#E5E7EB",
                "muted": "#94A3B8",
                "accent": "#38BDF8",
                "entry_bg": "#0B1220",
                "button_bg": "#2563EB",
                "button_fg": "#F8FAFC",
                "border": "#334155",
                "select_bg": "#1D4ED8",
                "select_fg": "#F8FAFC",
                "scale_trough": "#475569",
                "plot_bg": "#132033",
                "plot_border": "#4B5D74",
                "plot_grid": "#3A4A60",
                "plot_axis": "#B7C5D8",
                "plot_title": "#F8FAFC",
                "scroll_bg": "#203047",
                "warning_bg_a": "#DC2626",
                "warning_bg_b": "#991B1B",
                "warning_fg": "#FFF7ED",
                "hover_bg": "#1E40AF",
                "program_active_bg": "#1E3A8A",
                "program_active_fg": "#EFF6FF",
            }
        return {
            "bg": "#F3F6FA",
            "panel": "#FFFFFF",
            "panel_alt": "#E7EEF6",
            "fg": "#111827",
            "muted": "#475569",
            "accent": "#2563EB",
            "entry_bg": "#FFFFFF",
            "button_bg": "#E7EEF6",
            "button_fg": "#0F172A",
            "border": "#C6D2E1",
            "select_bg": "#BFDBFE",
            "select_fg": "#111827",
            "scale_trough": "#C9D5E5",
            "plot_bg": "#FFFFFF",
            "plot_border": "#CFD9E5",
            "plot_grid": "#E4EBF3",
            "plot_axis": "#445469",
            "plot_title": "#111827",
            "scroll_bg": "#D6E0EC",
            "warning_bg_a": "#EF4444",
            "warning_bg_b": "#B91C1C",
            "warning_fg": "#FFFFFF",
            "hover_bg": "#DCEBFF",
            "program_active_bg": "#DBEAFE",
            "program_active_fg": "#111827",
        }

    def _apply_theme(self) -> None:
        colors = self._theme_palette()
        self.style.theme_use("clam")
        self.root.configure(background=colors["bg"])
        self.root.option_add("*TCombobox*Listbox.background", colors["entry_bg"])
        self.root.option_add("*TCombobox*Listbox.foreground", colors["fg"])
        self.root.option_add("*TCombobox*Listbox.selectBackground", colors["select_bg"])
        self.root.option_add("*TCombobox*Listbox.selectForeground", colors["select_fg"])
        self.root.option_add("*TCombobox*Listbox.font", "Segoe UI 9")
        self.style.configure(".", background=colors["bg"], foreground=colors["fg"])
        self.style.configure("TFrame", background=colors["bg"])
        self.style.configure("TLabelframe", background=colors["bg"], bordercolor=colors["border"])
        self.style.configure("TLabelframe.Label", background=colors["bg"], foreground=colors["fg"])
        self.style.configure("TLabel", background=colors["bg"], foreground=colors["fg"])
        self.style.configure("TButton", background=colors["button_bg"], foreground=colors["button_fg"], bordercolor=colors["border"], focuscolor=colors["bg"])
        self.style.map("TButton", background=[("active", colors["accent"])], foreground=[("active", colors["button_fg"])])
        self.style.configure("TEntry", fieldbackground=colors["entry_bg"], foreground=colors["fg"], bordercolor=colors["border"], insertcolor=colors["fg"])
        self.style.configure("TCombobox", fieldbackground=colors["entry_bg"], foreground=colors["fg"], background=colors["panel"], bordercolor=colors["border"], arrowcolor=colors["fg"])
        self.style.map(
            "TCombobox",
            fieldbackground=[("readonly", colors["entry_bg"])],
            foreground=[("readonly", colors["fg"])],
            background=[("active", colors["hover_bg"]), ("readonly", colors["panel"])],
            selectbackground=[("readonly", colors["select_bg"])],
            selectforeground=[("readonly", colors["select_fg"])],
        )
        self.style.configure("TNotebook", background=colors["bg"], borderwidth=0)
        self.style.configure("TNotebook.Tab", background=colors["panel_alt"], foreground=colors["fg"], padding=(12, 7))
        self.style.map("TNotebook.Tab", background=[("selected", colors["panel"]), ("active", colors["panel_alt"])], foreground=[("selected", colors["fg"])])
        self.style.configure("Treeview", background=colors["entry_bg"], fieldbackground=colors["entry_bg"], foreground=colors["fg"], bordercolor=colors["border"], rowheight=24)
        self.style.map("Treeview", background=[("selected", colors["select_bg"])], foreground=[("selected", colors["select_fg"])])
        self.style.configure("Treeview.Heading", background=colors["panel_alt"], foreground=colors["fg"], bordercolor=colors["border"])
        self.program_tree.tag_configure("active", background=colors["program_active_bg"], foreground=colors["program_active_fg"])
        self.style.configure("TMenubutton", background=colors["panel"], foreground=colors["fg"], bordercolor=colors["border"], arrowcolor=colors["fg"], relief="flat")
        self.style.map("TMenubutton", background=[("active", colors["hover_bg"])], foreground=[("active", colors["fg"])])
        self.style.configure("Vertical.TScrollbar", background=colors["scroll_bg"], troughcolor=colors["panel_alt"], bordercolor=colors["border"], arrowcolor=colors["fg"], darkcolor=colors["scroll_bg"], lightcolor=colors["scroll_bg"])
        self.style.map("Vertical.TScrollbar", background=[("active", colors["hover_bg"])])
        self.style.configure("TCheckbutton", background=colors["bg"], foreground=colors["fg"])
        self.style.map("TCheckbutton", background=[("active", colors["hover_bg"])], foreground=[("active", colors["fg"])])
        self.style.configure("TRadiobutton", background=colors["bg"], foreground=colors["fg"])
        self.style.map("TRadiobutton", background=[("active", colors["hover_bg"])], foreground=[("active", colors["fg"])])
        self.style.configure("TPanedwindow", background=colors["bg"])
        self.root.option_add("*Menu.background", colors["entry_bg"])
        self.root.option_add("*Menu.foreground", colors["fg"])
        self.root.option_add("*Menu.activeBackground", colors["hover_bg"])
        self.root.option_add("*Menu.activeForeground", colors["fg"])
        self._apply_theme_to_tk_widgets(self.root, colors)
        self.temp_plot.set_theme(colors)
        self.stir_plot.set_theme(colors)
        for text_widget in (self.help_text, self.repl_output):
            if hasattr(text_widget, "vbar"):
                text_widget.vbar.configure(style="Vertical.TScrollbar")
        self._apply_window_chrome(colors)
        self._render_warning_labels()

    def _apply_window_chrome(self, colors: dict[str, str]) -> None:
        try:
            hwnd = resolve_toplevel_hwnd(self.root)
            dwmapi = ctypes.windll.dwmapi
        except Exception:
            return
        DWMWA_USE_IMMERSIVE_DARK_MODE = 20
        DWMWA_USE_IMMERSIVE_DARK_MODE_OLD = 19
        DWMWA_CAPTION_COLOR = 35
        DWMWA_TEXT_COLOR = 36

        def _rgb_to_colorref(hex_color: str) -> int:
            value = hex_color.lstrip("#")
            red = int(value[0:2], 16)
            green = int(value[2:4], 16)
            blue = int(value[4:6], 16)
            return red | (green << 8) | (blue << 16)

        dark_enabled = ctypes.c_int(1 if self.dark_mode_var.get() else 0)
        for attr in (DWMWA_USE_IMMERSIVE_DARK_MODE, DWMWA_USE_IMMERSIVE_DARK_MODE_OLD):
            try:
                dwmapi.DwmSetWindowAttribute(hwnd, attr, ctypes.byref(dark_enabled), ctypes.sizeof(dark_enabled))
            except Exception:
                pass

        caption_color = ctypes.c_uint(_rgb_to_colorref(colors["panel_alt"] if self.dark_mode_var.get() else colors["panel"]))
        text_color = ctypes.c_uint(_rgb_to_colorref(colors["fg"]))
        for attr, value in ((DWMWA_CAPTION_COLOR, caption_color), (DWMWA_TEXT_COLOR, text_color)):
            try:
                dwmapi.DwmSetWindowAttribute(hwnd, attr, ctypes.byref(value), ctypes.sizeof(value))
            except Exception:
                pass

    def _apply_theme_to_tk_widgets(self, widget: tk.Misc, colors: dict[str, str]) -> None:
        for child in widget.winfo_children():
            if isinstance(child, tk.Scale):
                child.configure(
                    bg=colors["bg"],
                    fg=colors["fg"],
                    troughcolor=colors["scale_trough"],
                    activebackground=colors["accent"],
                    highlightbackground=colors["bg"],
                    highlightcolor=colors["accent"],
                )
            elif isinstance(child, tk.Scrollbar) and child.winfo_class() == "Scrollbar":
                child.configure(
                    background=colors["scroll_bg"],
                    troughcolor=colors["bg"],
                    activebackground=colors["accent"],
                    highlightbackground=colors["bg"],
                    borderwidth=0,
                )
            elif isinstance(child, tk.Text):
                child.configure(
                    background=colors["entry_bg"],
                    foreground=colors["fg"],
                    insertbackground=colors["fg"],
                    selectbackground=colors["select_bg"],
                    selectforeground=colors["select_fg"],
                    highlightbackground=colors["bg"],
                )
            elif isinstance(child, tk.Canvas) and not isinstance(child, PlotCanvas):
                child.configure(background=colors["bg"], highlightbackground=colors["bg"])
            self._apply_theme_to_tk_widgets(child, colors)

    def _set_feedback(self, message: str) -> None:
        self.feedback_var.set(message)

    def _render_warning_labels(self) -> None:
        colors = self._theme_palette()
        active_bg = colors["warning_bg_a"] if self.warning_flash_on else colors["warning_bg_b"]
        for label, active in (
            (self.disconnect_warning_label, self.disconnected_warning_active),
            (self.watchdog_warning_label, self.watchdog_warning_active),
        ):
            if active:
                label.configure(background=active_bg, foreground=colors["warning_fg"])
                label.grid()
            else:
                label.grid_remove()

    def _flash_disconnected_warning(self) -> None:
        if self.disconnected_warning_active or self.watchdog_warning_active:
            self.warning_flash_on = not self.warning_flash_on
            self._render_warning_labels()
        else:
            self.warning_flash_on = False
            self._render_warning_labels()
        self.root.after(500, self._flash_disconnected_warning)

    def _set_disconnect_warning(self, active: bool) -> None:
        self.disconnected_warning_active = active
        if not active and not self.watchdog_warning_active:
            self.warning_flash_on = False
        self._render_warning_labels()

    def _set_watchdog_warning(self, active: bool) -> None:
        self.watchdog_warning_active = active
        if not active and not self.disconnected_warning_active:
            self.warning_flash_on = False
        self._render_warning_labels()

    def _clear_watchdog_warning(self, _event=None) -> None:
        if not self.watchdog_warning_active:
            return
        self._set_watchdog_warning(False)
        self._set_feedback("Thermal watchdog warning reset.")
        self.log("Thermal runaway watchdog warning reset by user.")

    def log(self, message: str) -> None:
        timestamp = time.strftime("%H:%M:%S")
        self.repl_output.insert("end", f"[{timestamp}] {message}\n")
        self.repl_output.see("end")

    def _capture_event(self, event_type: str, **payload) -> None:
        if not self.capture_active or self.capture_path is None:
            return
        record = {
            "timestamp": datetime.now().isoformat(timespec="seconds"),
            "type": event_type,
            "port": self.port_var.get().strip() or None,
            "baudrate": self.baudrate,
            **payload,
        }
        try:
            with self.capture_path.open("a", encoding="utf-8") as handle:
                handle.write(json.dumps(record, default=str) + "\n")
        except Exception as exc:
            failed_path = self.capture_path
            self.capture_active = False
            self.capture_path = None
            self.capture_var.set("Capture off")
            self._set_feedback(f"Capture write failed: {exc}")
            self.log(f"Capture stopped after a write failure to {failed_path}: {exc}")

    def start_capture(self) -> None:
        initial_name = f"lhs_capture_{datetime.now():%Y%m%d_%H%M%S}.jsonl"
        path = filedialog.asksaveasfilename(
            title="Start capture log",
            defaultextension=".jsonl",
            initialfile=initial_name,
            filetypes=[("JSON Lines", "*.jsonl"), ("All files", "*.*")],
        )
        if not path:
            return
        capture_path = Path(path)
        capture_path.write_text("", encoding="utf-8")
        self.capture_path = capture_path
        self.capture_active = True
        self.capture_var.set(f"Capturing to {capture_path.name}")
        self._set_feedback(f"Capture started: {capture_path.name}")
        self.log(f"Capture started: {capture_path}")
        self._capture_event("capture_started", connection=self.connection_var.get())

    def stop_capture(self) -> None:
        if not self.capture_active or self.capture_path is None:
            self._set_feedback("Capture is not running.")
            self.log("Capture is not running.")
            return
        capture_path = self.capture_path
        self._capture_event("capture_stopped")
        self.capture_active = False
        self.capture_path = None
        self.capture_var.set("Capture off")
        self._set_feedback(f"Capture saved to {capture_path.name}")
        self.log(f"Capture stopped: {capture_path}")

    def refresh_ports(self) -> None:
        rows = available_ports()
        devices = [row["device"] for row in rows]
        menu = self.port_menu["menu"]
        menu.delete(0, "end")
        for device in devices:
            menu.add_command(label=device, command=tk._setit(self.port_var, device))
        if devices and self.port_var.get() not in devices:
            self.port_var.set(devices[0])
        elif not devices:
            self.port_var.set("")

    def set_baudrate(self, baudrate: int) -> str:
        if baudrate <= 0:
            raise ValueError("baud rate must be a positive integer")
        reconnect_port = self.client.port if self.client is not None else self.port_var.get().strip() or None
        was_connected = self.client is not None
        if self.client is not None:
            self.client.close()
            self.client = None
        self.baudrate = baudrate
        self.baud_var.set(f"Baud {self.baudrate}")
        if was_connected and reconnect_port:
            self.client = LHSHotplate(reconnect_port, baudrate=self.baudrate)
            self.connection_var.set(f"Connected to {reconnect_port} @ {self.baudrate} baud")
            self._set_feedback(f"Reconnected to {reconnect_port} @ {self.baudrate} baud")
            self.log(f"Reconnected to {reconnect_port} @ {self.baudrate} baud.")
            self._set_disconnect_warning(False)
            return f"Reconnected to {reconnect_port} @ {self.baudrate} baud."
        self._set_feedback(f"Baud rate set to {self.baudrate}")
        return f"Baud rate set to {self.baudrate}."

    def connect(self) -> None:
        port = self.port_var.get().strip()
        if not port:
            messagebox.showerror("Connect", "Choose a COM port first.")
            return
        try:
            self.disconnect()
            self.client = LHSHotplate(port, baudrate=self.baudrate)
            self.history_start = time.monotonic()
            self.plate_history_c.clear()
            self.probe_history_c.clear()
            self.plate_history_raw.clear()
            self.probe_history_raw.clear()
            self.stir_history_rpm.clear()
            self.stir_history_raw.clear()
            self.mode_history.clear()
            self.target_history_c = {"plate": [], "probe": []}
            self.graph_view_var.set(0.0)
            self.graph_auto_follow = True
            self.connection_var.set(f"Connected to {port} @ {self.baudrate} baud")
            self._set_feedback(f"Connected to {port} @ {self.baudrate} baud")
            self.log(f"Connected to {port} @ {self.baudrate} baud.")
            self._set_disconnect_warning(False)
        except Exception as exc:
            self._set_feedback(f"Connect failed: {exc}")
            messagebox.showerror("Connect", str(exc))

    def disconnect(self) -> None:
        if self.client is not None:
            self.client.close()
        self.client = None
        self.connection_var.set("Disconnected")
        self._set_feedback("Disconnected")
        self._set_disconnect_warning(False)

    def verify_interface(self) -> None:
        self._set_feedback("Running interface verification...")
        self._submit_serial(lambda client: client.verify_interface(), "Verify interface", callback=self._on_verify_result)

    def _on_verify_result(self, result: VerificationResult) -> None:
        self._set_feedback(result.summary)
        self.log(result.summary)
        self.log(f"F reply: {result.f_reply.hex(' ').upper()}")
        self.log(f"s reply: {result.s_reply.hex(' ').upper()}")
        if result.status == "ok":
            messagebox.showinfo("Verify Interface", result.summary)
        elif result.status == "likely_inverted":
            messagebox.showwarning("Verify Interface", result.summary)
        else:
            messagebox.showerror("Verify Interface", result.summary)

    def _capture_serial_result(self, description: str, result: object) -> None:
        if isinstance(result, TransactionResult):
            payload = {
                "description": description,
                "tx_hex": result.tx_hex,
                "rx_hex": result.rx_hex,
                "rx_ascii": result.rx_ascii,
                "elapsed_s": round(result.elapsed_s, 6),
            }
            if result.snapshot is not None:
                payload["snapshot"] = result.snapshot.to_dict()
            self._capture_event("serial_command", **payload)
            return
        if isinstance(result, VerificationResult):
            self._capture_event(
                "verify",
                description=description,
                status=result.status,
                summary=result.summary,
                f_reply_hex=result.f_reply.hex(" ").upper(),
                s_reply_hex=result.s_reply.hex(" ").upper(),
            )
            return
        self._capture_event("serial_command", description=description, result=repr(result))

    def _log_serial_success(self, description: str, result: object) -> None:
        if isinstance(result, TransactionResult):
            if result.rx:
                self.log(f"{description} complete. RX: {result.rx_hex}")
            else:
                self.log(f"{description} complete.")
            return
        self.log(f"{description} complete.")

    def _submit_serial(
        self,
        func: Callable[[LHSHotplate], object],
        description: str,
        *,
        callback: Optional[Callable[[object], None]] = None,
    ) -> None:
        if self.client is None:
            self._set_feedback("No port is open.")
            self.log("No port is open.")
            return

        def worker() -> object:
            assert self.client is not None
            return func(self.client)

        future = self.executor.submit(worker)

        def on_done(done: Future) -> None:
            try:
                result = done.result()
            except Exception as exc:
                self.root.after(0, lambda: self._set_feedback(f"{description} failed: {exc}"))
                self.root.after(0, lambda: self.log(f"{description} failed: {exc}"))
                self.root.after(0, lambda: self._capture_event("serial_error", description=description, error=str(exc)))
                return
            self.root.after(0, lambda: self._capture_serial_result(description, result))
            if callback is not None:
                self.root.after(0, lambda: callback(result))
            else:
                self.root.after(0, lambda: self._set_feedback(f"{description} complete."))
                self.root.after(0, lambda: self._log_serial_success(description, result))

        future.add_done_callback(on_done)

    def _record_mode(self, mode: Optional[str], timestamp: float) -> None:
        if not self.mode_history or self.mode_history[-1][1] != mode:
            self.mode_history.append((timestamp, mode))
        cutoff = timestamp - 30.0
        self.mode_history = [(ts, value) for ts, value in self.mode_history if ts >= cutoff]

    def _record_target(self, mode: str, target_c: float, timestamp: float) -> None:
        history = self.target_history_c[mode]
        if not history or abs(history[-1][1] - target_c) > 0.01:
            history.append((timestamp, target_c))
        cutoff = timestamp - 30.0
        self.target_history_c[mode] = [(ts, value) for ts, value in history if ts >= cutoff]

    def _targets_not_decreased_recently(self, now: float, window_s: float) -> bool:
        cutoff = now - window_s
        for mode in ("plate", "probe"):
            recent = [(ts, value) for ts, value in self.target_history_c[mode] if ts >= cutoff]
            if len(recent) < 2:
                continue
            previous = recent[0][1]
            for _, value in recent[1:]:
                if value < previous - 0.01:
                    return False
                previous = value
        return True

    def _mode_stable_recently(self, mode: str, now: float, window_s: float) -> bool:
        cutoff = now - window_s
        recent = [(ts, value) for ts, value in self.mode_history if ts >= cutoff]
        if not recent:
            return False
        return all(value == mode for _, value in recent)

    def _series_delta(self, series: list[tuple[float, float]], now: float, lookback_s: float) -> Optional[float]:
        if len(series) < 2:
            return None
        cutoff = now - lookback_s
        earlier: Optional[tuple[float, float]] = None
        for point in reversed(series):
            earlier = point
            if point[0] <= cutoff:
                break
        if earlier is None:
            return None
        return series[-1][1] - earlier[1]

    def _on_watchdog_toggle(self) -> None:
        if self.watchdog_enabled_var.get():
            self.watchdog_enabled = True
            self._set_feedback("Thermal watchdog enabled.")
            return
        warning_text = (
            "Disabling the thermal watchdog removes the automatic heater-off safeguard.\n\n"
            "This can allow uncontrolled heating if the plate or probe feedback becomes unsafe.\n\n"
            "Are you sure?"
        )
        if messagebox.askyesno("Disable Thermal Watchdog", warning_text, icon="warning"):
            self.watchdog_enabled = False
            self._set_feedback("Thermal watchdog disabled.")
            self.log("Thermal watchdog disabled by user.")
        else:
            self.watchdog_enabled_var.set(True)
            self.watchdog_enabled = True

    def _trigger_watchdog(self, mode: str, measured_c: float, target_c: float) -> None:
        if self.watchdog_warning_active:
            return
        self._set_watchdog_warning(True)
        self._set_feedback("warning - thermal runaway watchdog triggered")
        self.log(
            f"Thermal runaway watchdog triggered for {mode}: measured {measured_c:.1f} {DEG}C, "
            f"target {target_c:.1f} {DEG}C. Sending heater-off command."
        )
        self._submit_serial(lambda client: client.clear_modes(), "Thermal runaway watchdog heater off")

    def _evaluate_watchdog(self, snapshot: SnapshotFrame, elapsed: float) -> None:
        mode: Optional[str] = None
        if snapshot.probe_mode_active:
            mode = "probe"
        elif snapshot.plate_mode_active:
            mode = "plate"
        self._record_mode(mode, elapsed)
        if mode is None:
            return

        target_c = temp_c_from_raw(snapshot.active_setpoint_raw)
        measured_c = snapshot.probe_temp_c if mode == "probe" else snapshot.plate_temp_c
        self._record_target(mode, target_c, elapsed)

        if not self.watchdog_enabled:
            return
        if self.watchdog_warning_active:
            return
        if not self._watchdog_heater_active(snapshot, mode, target_c, measured_c):
            return
        if measured_c <= target_c + 5.0:
            return
        if not self._targets_not_decreased_recently(elapsed, 10.0):
            return
        if not self._mode_stable_recently(mode, elapsed, 10.0):
            return
        series = self.probe_history_c if mode == "probe" else self.plate_history_c
        delta = self._series_delta(series, elapsed, 5.0)
        if delta is None or delta < 0.5:
            return
        self._trigger_watchdog(mode, measured_c, target_c)

    def _watchdog_heater_active(self, snapshot: SnapshotFrame, mode: str, target_c: float, measured_c: float) -> bool:
        if mode == "probe":
            if not snapshot.probe_mode_active:
                return False
        else:
            if not snapshot.plate_mode_active:
                return False
        if target_c <= PROBE_MISSING_C:
            return False
        if math.isnan(measured_c) or math.isnan(target_c):
            return False
        return True

    def _update_temp_target_labels(self) -> None:
        unit_mode = _normalize_unit_mode(self.control_unit_var.get())
        mode = self.temp_target_mode_var.get()
        prefix = "Probe" if mode == "probe" else "Plate"
        self.temp_control_title_var.set(f"{prefix} Temperature Control ({_temp_unit_label(unit_mode)})")
        self.temp_send_button_var.set(f"Send {prefix} Target")
        self.temp_frame.configure(text=self.temp_control_title_var.get())

    def _send_plate_target_now(self, target: int) -> None:
        unit_mode = _normalize_unit_mode(self.control_unit_var.get())
        mode = self.temp_target_mode_var.get()
        prefix = "probe" if mode == "probe" else "plate"
        target_c = float(_temp_value_to_canonical(target, unit_mode))
        self._record_target(mode, target_c, time.monotonic() - self.history_start)
        if unit_mode == "C":
            if mode == "probe":
                self._submit_serial(lambda client: client.set_probe_temp_c(target), f"Set {prefix} target {target} {DEG}C")
            else:
                self._submit_serial(lambda client: client.set_plate_temp_c(target), f"Set {prefix} target {target} {DEG}C")
        elif unit_mode == "F":
            if mode == "probe":
                self._submit_serial(lambda client: client.set_probe_temp_f(target), f"Set {prefix} target {target} {DEG}F")
            else:
                self._submit_serial(lambda client: client.set_plate_temp_f(target), f"Set {prefix} target {target} {DEG}F")
        else:
            if mode == "probe":
                self._submit_serial(lambda client: client.set_probe_temp_raw(target), f"Set {prefix} target raw 0x{target:04X}")
            else:
                self._submit_serial(lambda client: client.set_plate_temp_raw(target), f"Set {prefix} target raw 0x{target:04X}")

    def send_plate_target(self) -> None:
        target = int(self.plate_target_var.get())
        delay = float(self.plate_delay_var.get() or 0)
        off_after = float(self.plate_off_var.get() or 0)
        unit_label = _temp_unit_label(_normalize_unit_mode(self.control_unit_var.get()))
        prefix = self.temp_target_mode_var.get()
        self._schedule_or_run(delay, f"{prefix} target {target} {unit_label}", lambda: self._send_plate_target_now(target))
        if off_after > 0:
            self._schedule_job(delay + off_after, "heater off via C/e", self.turn_heater_off)

    def _send_stir_target_now(self, target: int) -> None:
        unit_mode = _normalize_unit_mode(self.control_unit_var.get())
        if unit_mode == "raw":
            self._submit_serial(lambda client: client.set_stir_raw(target), f"Set stir target raw {target}")
        else:
            rounded = int(round(target / 10.0) * 10)
            self.stir_target_var.set(rounded)
            self._submit_serial(lambda client: client.set_stir_rpm(rounded), f"Set stir target {rounded} RPM")

    def send_stir_target(self) -> None:
        target = int(self.stir_target_var.get())
        delay = float(self.stir_delay_var.get() or 0)
        off_after = float(self.stir_off_var.get() or 0)
        unit_label = _stir_unit_label(_normalize_unit_mode(self.control_unit_var.get()))
        self._schedule_or_run(delay, f"stir target {target} {unit_label}", lambda: self._send_stir_target_now(target))
        if off_after > 0:
            self._schedule_job(delay + off_after, "stir off", lambda: self._submit_serial(lambda client: client.set_stir_rpm(0), "Set stir target to 0"))

    def send_ramp_target(self) -> None:
        target = int(self.ramp_target_var.get())
        unit_mode = _normalize_unit_mode(self.control_unit_var.get())
        if unit_mode == "C":
            self._submit_serial(lambda client: client.set_ramp_c(target), f"Set ramp {target} {DEG}C/hour")
        elif unit_mode == "F":
            self._submit_serial(lambda client: client.set_ramp_f(target), f"Set ramp {target} {DEG}F/hour")
        else:
            self._submit_serial(lambda client: client.set_ramp_raw(target), f"Set ramp raw 0x{target:04X}")

    def clear_modes(self) -> None:
        self._submit_serial(lambda client: client.clear_modes(), "Clear target modes")

    def turn_heater_off(self) -> None:
        self._submit_serial(lambda client: client.clear_modes(), "Heater off via immediate C/e command")

    def _schedule_or_run(self, delay_s: float, description: str, action: Callable[[], None]) -> None:
        if delay_s <= 0:
            action()
            return
        self._schedule_job(delay_s, description, action)

    def _schedule_job(self, delay_s: float, description: str, action: Callable[[], None]) -> None:
        job = ScheduledJob(time.monotonic() + delay_s, description, action)
        heapq.heappush(self.jobs, job)
        self.log(f"Scheduled {description} in {delay_s:g} s.")

    def _process_jobs(self) -> None:
        now = time.monotonic()
        while self.jobs and self.jobs[0].due_at <= now:
            job = heapq.heappop(self.jobs)
            self.log(f"Running scheduled job: {job.description}")
            job.action()
        self._process_program()
        self.root.after(250, self._process_jobs)

    def _poll_snapshot(self) -> None:
        if self.client is None:
            self.root.after(800, self._poll_snapshot)
            return
        if self.pending_poll is None or self.pending_poll.done():
            self.pending_poll = self.executor.submit(self.client.snapshot)
            self.pending_poll.add_done_callback(self._queue_snapshot_result)
        self.root.after(1000, self._poll_snapshot)

    def _queue_snapshot_result(self, done: Future) -> None:
        try:
            if self.root.winfo_exists():
                self.root.after(0, lambda: self._on_snapshot_future(done))
        except RuntimeError:
            pass

    def _on_snapshot_future(self, future: Future) -> None:
        try:
            result = future.result()
        except Exception as exc:
            self.log(f"Snapshot poll failed: {exc}")
            if self.client is not None:
                self._set_disconnect_warning(True)
            return
        snapshot = result.snapshot
        if snapshot is None:
            self.log("Snapshot poll failed: no F-frame payload returned.")
            if self.client is not None:
                self._set_disconnect_warning(True)
            return
        self._set_disconnect_warning(False)
        self._update_snapshot(snapshot)

    def _build_status_bits_text(self, snapshot: Optional[SnapshotFrame]) -> str:
        label_width = 9
        bits_header = f"{'MSB':<12}{'LSB':>3}"
        header = [
            f"{'':>{label_width}}   {'hex':>4} {'dec':>5}   {bits_header}   {'significance':<12}",
        ]
        if snapshot is None:
            return "\n".join(header + ["Waiting for snapshot data..."])
        lines: list[str] = []
        for (label, significance), value in zip(FRAME_BYTE_LABELS, snapshot.frame_bytes):
            bits = " ".join(str((value >> bit) & 1) for bit in range(7, -1, -1))
            lines.append(f"{label:>{label_width}} = 0x{value:02X} {value:5d}   {bits}   {significance}")
        return "\n".join(header + lines)

    def _update_status_table_widget(self) -> None:
        self.status_bits_text.configure(state="normal")
        self.status_bits_text.delete("1.0", "end")
        lines = self.status_bits_var.get().splitlines()
        self.status_bits_text.tag_configure("header", spacing3=4)
        if lines:
            self.status_bits_text.insert("end", lines[0] + "\n", "header")
            for line in lines[1:]:
                self.status_bits_text.insert("end", line + "\n")
        self.status_bits_text.configure(state="disabled")

    def _graph_visible_range(self) -> tuple[Optional[float], Optional[float]]:
        if not self.plate_history_c:
            return None, None
        max_elapsed = max(self.plate_history_c[-1][0], self.stir_history_rpm[-1][0] if self.stir_history_rpm else 0.0)
        if max_elapsed <= ROLLING_WINDOW_S:
            return None, None
        return self.graph_view_var.get(), ROLLING_WINDOW_S

    def _update_graph_view_controls(self) -> None:
        max_elapsed = 0.0
        if self.plate_history_c:
            max_elapsed = max(max_elapsed, self.plate_history_c[-1][0])
        if self.stir_history_rpm:
            max_elapsed = max(max_elapsed, self.stir_history_rpm[-1][0])
        max_start = max(0.0, max_elapsed - ROLLING_WINDOW_S)
        if max_start <= 0:
            self.graph_view_var.set(0.0)
            self.graph_view_scale.configure(from_=0, to=0, state="disabled")
            self.graph_view_label_var.set(f"History: 0 to {int(max(ROLLING_WINDOW_S, max_elapsed or ROLLING_WINDOW_S))} s (live)")
            self.graph_auto_follow = True
            self.temp_plot.set_window(None, None)
            self.stir_plot.set_window(None, None)
            return

        if self.graph_auto_follow:
            self.graph_view_var.set(max_start)
        else:
            self.graph_view_var.set(max(0.0, min(self.graph_view_var.get(), max_start)))
        view_start = self.graph_view_var.get()
        view_end = view_start + ROLLING_WINDOW_S
        self.graph_view_scale.configure(from_=0, to=max_start, state="normal")
        self.graph_view_label_var.set(f"History: {int(round(view_start))} to {int(round(view_end))} s")
        self.temp_plot.set_window(view_start, ROLLING_WINDOW_S)
        self.stir_plot.set_window(view_start, ROLLING_WINDOW_S)

    def _on_graph_view_changed(self, _value: str) -> None:
        max_elapsed = 0.0
        if self.plate_history_c:
            max_elapsed = max(max_elapsed, self.plate_history_c[-1][0])
        if self.stir_history_rpm:
            max_elapsed = max(max_elapsed, self.stir_history_rpm[-1][0])
        max_start = max(0.0, max_elapsed - ROLLING_WINDOW_S)
        current = self.graph_view_var.get()
        self.graph_auto_follow = abs(current - max_start) < 1.0
        self._update_graph_view_controls()
        self._refresh_plots()

    def clear_graph_history(self) -> None:
        self.history_start = time.monotonic()
        self.plate_history_c.clear()
        self.probe_history_c.clear()
        self.plate_history_raw.clear()
        self.probe_history_raw.clear()
        self.stir_history_rpm.clear()
        self.stir_history_raw.clear()
        self.mode_history.clear()
        self.target_history_c = {"plate": [], "probe": []}
        self.graph_view_var.set(0.0)
        self.graph_auto_follow = True
        self._set_feedback("Graph history cleared.")
        self.log("Graph history cleared and time reset to zero.")
        self._refresh_plots()

    def _update_snapshot(self, snapshot: SnapshotFrame) -> None:
        self.latest_snapshot = snapshot
        unit_mode = _normalize_unit_mode(self.control_unit_var.get())
        self.plate_temp_var.set(f"{_format_display_number(_temp_value_from_raw(snapshot.plate_temp_raw, unit_mode))} {_temp_unit_label(unit_mode)}")
        self.probe_temp_var.set(f"{_format_display_number(_temp_value_from_raw(snapshot.probe_temp_raw, unit_mode))} {_temp_unit_label(unit_mode)}")
        self.stir_var.set(f"{_format_display_number(_stir_value_from_raw(snapshot.stir_measured_b3, unit_mode))} {_stir_unit_label(unit_mode)}")
        self.setpoint_var.set(f"{_format_display_number(_temp_value_from_raw(snapshot.active_setpoint_raw, unit_mode))} {_temp_unit_label(unit_mode)}")
        self.ramp_var.set(f"{_format_display_number(_ramp_value_from_raw(snapshot.ramp_raw, unit_mode))} {_ramp_unit_label(unit_mode)}")

        modes: list[str] = []
        if snapshot.probe_mode_active:
            modes.append("probe")
        if snapshot.plate_mode_active:
            modes.append("plate")
        self.mode_var.set(", ".join(modes) if modes else "none")
        self.status_var.set(f"0x{snapshot.status_b1:02X}")
        self.status_bits_var.set(self._build_status_bits_text(snapshot))
        self._update_status_table_widget()

        elapsed = time.monotonic() - self.history_start
        self.plate_history_c.append((elapsed, snapshot.plate_temp_c))
        self.probe_history_c.append((elapsed, snapshot.probe_temp_c))
        self.plate_history_raw.append((elapsed, float(snapshot.plate_temp_raw)))
        self.probe_history_raw.append((elapsed, float(snapshot.probe_temp_raw)))
        self.stir_history_rpm.append((elapsed, float(snapshot.stir_measured_rpm)))
        self.stir_history_raw.append((elapsed, float(snapshot.stir_measured_b3)))

        if abs(snapshot.probe_temp_c - PROBE_MISSING_C) > 0.2:
            self.show_probe_trace_var.set(True)

        self._capture_event("snapshot", elapsed_s=round(elapsed, 3), snapshot=snapshot.to_dict())
        self._evaluate_watchdog(snapshot, elapsed)
        self._update_graph_view_controls()
        self._refresh_plots()

    def _refresh_plots(self) -> None:
        unit_mode = _normalize_unit_mode(self.control_unit_var.get())
        if unit_mode == "raw":
            plate_series = self.plate_history_raw
            probe_series = self.probe_history_raw
            stir_series = self.stir_history_raw
            temp_y = "raw"
            stir_y = "raw"
        elif unit_mode == "F":
            plate_series = [(x, temp_f_from_raw(int(y_raw))) for (x, y_raw) in self.plate_history_raw]
            probe_series = [(x, temp_f_from_raw(int(y_raw))) for (x, y_raw) in self.probe_history_raw]
            stir_series = self.stir_history_rpm
            temp_y = f"{DEG}F"
            stir_y = "RPM"
        else:
            plate_series = self.plate_history_c
            probe_series = self.probe_history_c
            stir_series = self.stir_history_rpm
            temp_y = f"{DEG}C"
            stir_y = "RPM"

        self.temp_plot.set_labels(title="Temperature History", y_label=temp_y)
        self.stir_plot.set_labels(title="Stir History", y_label=stir_y)
        self.temp_plot.set_window(*self._graph_visible_range())
        self.stir_plot.set_window(*self._graph_visible_range())

        temp_series: list[tuple[str, list[tuple[float, float]], str]] = [("plate", plate_series, "#F97316")]
        if self.show_probe_trace_var.get():
            temp_series.append(("probe", probe_series, "#0EA5E9"))
        self.temp_plot.set_series(temp_series)
        self.stir_plot.set_series([("stir", stir_series, "#84CC16")])

    def _update_control_units(self) -> None:
        unit_mode = _normalize_unit_mode(self.control_unit_var.get())
        self.live_plate_label_var.set("Plate temperature")
        self.live_probe_label_var.set("Probe temperature")
        self.live_stir_label_var.set("Measured stir")
        self.live_setpoint_label_var.set("Active setpoint")
        self.live_ramp_label_var.set("Ramp")
        self.stir_control_title_var.set(f"Stir Control ({_stir_unit_label(unit_mode)})")
        self.ramp_control_title_var.set(f"Ramp ({_ramp_unit_label(unit_mode)})")
        self.stir_frame.configure(text=self.stir_control_title_var.get())
        self.ramp_frame.configure(text=self.ramp_control_title_var.get())
        self.ramp_units_label.configure(text=_ramp_unit_label(unit_mode))
        self._update_temp_target_labels()

        plate_min, plate_max = _temp_range_for_unit(unit_mode)
        stir_min, stir_max = _stir_range_for_unit(unit_mode)
        ramp_min, ramp_max = _ramp_range_for_unit(unit_mode)
        self.plate_scale.configure(from_=plate_min, to=plate_max, resolution=1)
        self.stir_scale.configure(from_=stir_min, to=stir_max, resolution=1)
        self.plate_range_min_var.set(str(plate_min))
        self.plate_range_max_var.set(str(plate_max))
        self.stir_range_min_var.set(str(stir_min))
        self.stir_range_max_var.set(str(stir_max))

        self.plate_target_var.set(max(plate_min, min(plate_max, self.plate_target_var.get())))
        self.stir_target_var.set(max(stir_min, min(stir_max, self.stir_target_var.get())))
        self.ramp_target_var.set(max(ramp_min, min(ramp_max, self.ramp_target_var.get())))

        if self.latest_snapshot is not None:
            self._update_snapshot(self.latest_snapshot)
        else:
            self._refresh_plots()

    def _program_value_to_display(self, kind: str, value: Optional[int]) -> str:
        if value is None:
            return ""
        unit_mode = _normalize_unit_mode(self.program_unit_var.get())
        if kind in {"plate", "probe"}:
            return _format_display_number(_temp_value_from_canonical(value, unit_mode))
        if kind == "stir":
            return _format_display_number(_stir_value_from_canonical(value, unit_mode))
        if kind == "ramp":
            return _format_display_number(_ramp_value_from_canonical(value, unit_mode))
        return str(value)

    def _update_program_units(self) -> None:
        unit_mode = _normalize_unit_mode(self.program_unit_var.get())
        self.program_plate_label_var.set(f"Plate {_temp_unit_label(unit_mode)}")
        self.program_probe_label_var.set(f"Probe {_temp_unit_label(unit_mode)}")
        self.program_stir_label_var.set(f"Stir {_stir_unit_label(unit_mode)}")
        self.program_ramp_label_var.set(f"Ramp {_ramp_unit_label(unit_mode)}")
        self.program_tree.heading("offset_s", text="offset_s")
        self.program_tree.heading("plate_c", text=f"plate_{unit_mode.lower()}")
        self.program_tree.heading("probe_c", text=f"probe_{unit_mode.lower()}")
        self.program_tree.heading("stir_rpm", text="stir_raw" if unit_mode == "raw" else "stir_rpm")
        self.program_tree.heading("ramp_c_per_hour", text="ramp_raw" if unit_mode == "raw" else f"ramp_{unit_mode.lower()}_per_hour")
        self.program_tree.heading("comment", text="comment")
        self._refresh_program_tree()
        self._on_program_select()

    def add_program_step(self) -> None:
        program = self._current_program()
        step = self._step_from_editor()
        program.add_step(step)
        self._refresh_program_tree()

    def update_program_step(self) -> None:
        program = self._current_program()
        selection = self.program_tree.selection()
        if not selection:
            return
        index = self.program_tree.index(selection[0])
        program.steps[index] = self._step_from_editor()
        program.steps.sort(key=lambda item: item.offset_s)
        self._refresh_program_tree()

    def remove_program_step(self) -> None:
        program = self._current_program()
        selection = self.program_tree.selection()
        if not selection:
            return
        index = self.program_tree.index(selection[0])
        program.remove_step(index)
        self._refresh_program_tree()

    def clear_all_program_steps(self) -> None:
        program = self._current_program()
        if not program.steps:
            return
        if not messagebox.askyesno("Clear All Steps", "Remove every program step from the current program?"):
            return
        program.steps.clear()
        self.program_active_index = None
        self._refresh_program_tree()
        self.log("Cleared all program steps.")

    def _current_program(self) -> HotplateProgram:
        if self.current_program is None:
            self.current_program = HotplateProgram(name=self.program_name_var.get().strip() or "untitled_program")
        self.current_program.name = self.program_name_var.get().strip() or self.current_program.name
        return self.current_program

    def _step_from_editor(self) -> ProgramStep:
        unit_mode = _normalize_unit_mode(self.program_unit_var.get())
        plate_text = self.step_plate_var.get().strip()
        probe_text = self.step_probe_var.get().strip()
        stir_text = self.step_stir_var.get().strip()
        ramp_text = self.step_ramp_var.get().strip()
        return ProgramStep(
            offset_s=float(self.step_offset_var.get() or 0),
            plate_c=None if not plate_text else _temp_value_to_canonical(int(plate_text, 0), unit_mode),
            probe_c=None if not probe_text else _temp_value_to_canonical(int(probe_text, 0), unit_mode),
            stir_rpm=None if not stir_text else _stir_value_to_canonical(int(stir_text, 0), unit_mode),
            ramp_c_per_hour=None if not ramp_text else _ramp_value_to_canonical(int(ramp_text, 0), unit_mode),
            comment=self.step_comment_var.get().strip(),
        )

    def _refresh_program_tree(self) -> None:
        self.program_tree.delete(*self.program_tree.get_children())
        program = self._current_program()
        for index, step in enumerate(program.normalized_steps()):
            item_id = self.program_tree.insert(
                "",
                "end",
                values=(
                    f"{step.offset_s:g}",
                    self._program_value_to_display("plate", step.plate_c),
                    self._program_value_to_display("probe", step.probe_c),
                    self._program_value_to_display("stir", step.stir_rpm),
                    self._program_value_to_display("ramp", step.ramp_c_per_hour),
                    step.comment,
                ),
            )
            if self.program_active_index == index:
                self.program_tree.item(item_id, tags=("active",))

    def _on_program_select(self, _event=None) -> None:
        selection = self.program_tree.selection()
        if not selection:
            return
        index = self.program_tree.index(selection[0])
        step = self._current_program().normalized_steps()[index]
        self.step_offset_var.set(f"{step.offset_s:g}")
        self.step_plate_var.set(self._program_value_to_display("plate", step.plate_c))
        self.step_probe_var.set(self._program_value_to_display("probe", step.probe_c))
        self.step_stir_var.set(self._program_value_to_display("stir", step.stir_rpm))
        self.step_ramp_var.set(self._program_value_to_display("ramp", step.ramp_c_per_hour))
        self.step_comment_var.set(step.comment)

    def load_sample_program(self) -> None:
        self.current_program = sample_program()
        self.program_name_var.set(self.current_program.name)
        self.program_active_index = None
        self._refresh_program_tree()
        self.log("Loaded sample program.")

    def load_program_csv(self) -> None:
        path = filedialog.askopenfilename(title="Load program CSV", filetypes=[("CSV files", "*.csv"), ("All files", "*.*")])
        if not path:
            return
        self.current_program = HotplateProgram.load_csv(path)
        self.program_name_var.set(self.current_program.name)
        self.program_active_index = None
        self._refresh_program_tree()
        self.log(f"Loaded program from {path}.")

    def save_program_csv(self) -> None:
        program = self._current_program()
        path = filedialog.asksaveasfilename(
            title="Save program CSV",
            defaultextension=".csv",
            initialfile=f"{program.name}.csv",
            filetypes=[("CSV files", "*.csv"), ("All files", "*.*")],
        )
        if not path:
            return
        program.save_csv(path)
        self.log(f"Saved program to {path}.")

    def run_program(self) -> None:
        program = self._current_program()
        self.program_start = time.monotonic()
        self.program_cursor = 0
        self.program_active_index = None
        self._refresh_program_tree()
        self.program_status_var.set(f"Running {program.name}")
        self.log(f"Started program {program.name}.")

    def stop_program(self) -> None:
        self.program_start = 0.0
        self.program_cursor = 0
        self.program_active_index = None
        self._refresh_program_tree()
        self.program_status_var.set("No program running")
        self.log("Stopped program.")

    def _process_program(self) -> None:
        if self.program_start <= 0 or self.current_program is None:
            return
        normalized_steps = self.current_program.normalized_steps()
        elapsed = time.monotonic() - self.program_start
        due_steps, next_cursor = self.current_program.due_steps(elapsed, self.program_cursor)
        if not due_steps:
            if self.program_cursor >= len(normalized_steps):
                self.program_status_var.set("Program complete")
                self.program_start = 0.0
                self.program_active_index = len(normalized_steps) - 1 if normalized_steps else None
                self._refresh_program_tree()
            return
        self.program_cursor = next_cursor
        self.program_active_index = next_cursor - 1
        self._refresh_program_tree()
        for step in due_steps:
            self.log(f"Applying program step at t={step.offset_s:g}s.")
            if step.plate_c is not None:
                self._record_target("plate", float(step.plate_c), time.monotonic() - self.history_start)
                self._submit_serial(lambda client, value=step.plate_c: client.set_plate_temp_c(value), f"Program set plate {step.plate_c} {DEG}C")
            if step.probe_c is not None:
                self._record_target("probe", float(step.probe_c), time.monotonic() - self.history_start)
                self._submit_serial(lambda client, value=step.probe_c: client.set_probe_temp_c(value), f"Program set probe {step.probe_c} {DEG}C")
            if step.stir_rpm is not None:
                self._submit_serial(lambda client, value=step.stir_rpm: client.set_stir_rpm(value), f"Program set stir {step.stir_rpm} RPM")
            if step.ramp_c_per_hour is not None:
                self._submit_serial(lambda client, value=step.ramp_c_per_hour: client.set_ramp_c(value), f"Program set ramp {step.ramp_c_per_hour} {DEG}C/hour")

    def send_repl_command(self) -> None:
        line = self.repl_input_var.get().strip()
        if not line:
            return
        self.log(f"> {line}")
        self.repl_input_var.set("")

        def worker() -> str:
            current_port = self.client.port if self.client is not None else (self.port_var.get().strip() or None)
            return execute_command_text(
                line,
                client=self.client,
                current_port=current_port,
                opener=None,
                current_baudrate=self.baudrate,
                baud_setter=self.set_baudrate,
            )

        future = self.executor.submit(worker)
        future.add_done_callback(lambda done, submitted=line: self.root.after(0, lambda: self._on_repl_result(done, submitted)))

    def _on_repl_result(self, future: Future, command: str) -> None:
        try:
            output = future.result()
        except EOFError:
            output = "Quit/exit is not supported inside the GUI REPL."
        except Exception as exc:
            output = str(exc)
        self._capture_event("repl_command", command=command, output=output)
        self._set_feedback(f"REPL command complete: {command}")
        self.log(output)

    def on_close(self) -> None:
        try:
            self.disconnect()
        finally:
            self.executor.shutdown(wait=False, cancel_futures=True)
            self.root.destroy()

    def run(self) -> None:
        self.root.mainloop()


def main() -> int:
    app = HotplateGuiApp()
    app.run()
    return 0


__all__ = ["HotplateGuiApp", "main"]
