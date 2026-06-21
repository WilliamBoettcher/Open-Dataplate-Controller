from __future__ import annotations

import csv
from dataclasses import dataclass, field
from pathlib import Path
from typing import Iterable, Optional


CSV_COLUMNS = [
    "offset_s",
    "plate_c",
    "probe_c",
    "stir_rpm",
    "ramp_c_per_hour",
    "comment",
]


def _parse_optional_int(value: str) -> Optional[int]:
    stripped = value.strip()
    if not stripped:
        return None
    return int(stripped, 0)


@dataclass(order=True)
class ProgramStep:
    offset_s: float
    plate_c: Optional[int] = None
    probe_c: Optional[int] = None
    stir_rpm: Optional[int] = None
    ramp_c_per_hour: Optional[int] = None
    comment: str = ""

    def to_csv_row(self) -> dict[str, str]:
        return {
            "offset_s": f"{self.offset_s:g}",
            "plate_c": "" if self.plate_c is None else str(self.plate_c),
            "probe_c": "" if self.probe_c is None else str(self.probe_c),
            "stir_rpm": "" if self.stir_rpm is None else str(self.stir_rpm),
            "ramp_c_per_hour": "" if self.ramp_c_per_hour is None else str(self.ramp_c_per_hour),
            "comment": self.comment,
        }


@dataclass
class HotplateProgram:
    name: str
    steps: list[ProgramStep] = field(default_factory=list)

    def normalized_steps(self) -> list[ProgramStep]:
        return sorted(self.steps, key=lambda step: step.offset_s)

    def add_step(self, step: ProgramStep) -> None:
        self.steps.append(step)
        self.steps.sort(key=lambda item: item.offset_s)

    def remove_step(self, index: int) -> None:
        del self.steps[index]

    def due_steps(self, elapsed_s: float, cursor: int) -> tuple[list[ProgramStep], int]:
        ordered = self.normalized_steps()
        due: list[ProgramStep] = []
        next_cursor = cursor
        while next_cursor < len(ordered) and ordered[next_cursor].offset_s <= elapsed_s:
            due.append(ordered[next_cursor])
            next_cursor += 1
        return due, next_cursor

    def save_csv(self, path: str | Path) -> None:
        target = Path(path)
        with target.open("w", newline="", encoding="utf-8") as handle:
            writer = csv.DictWriter(handle, fieldnames=CSV_COLUMNS)
            writer.writeheader()
            for step in self.normalized_steps():
                writer.writerow(step.to_csv_row())

    @classmethod
    def load_csv(cls, path: str | Path, *, name: Optional[str] = None) -> "HotplateProgram":
        source = Path(path)
        steps: list[ProgramStep] = []
        with source.open("r", newline="", encoding="utf-8") as handle:
            reader = csv.DictReader(handle)
            for row in reader:
                steps.append(
                    ProgramStep(
                        offset_s=float(row.get("offset_s", "0") or 0),
                        plate_c=_parse_optional_int(row.get("plate_c", "")),
                        probe_c=_parse_optional_int(row.get("probe_c", "")),
                        stir_rpm=_parse_optional_int(row.get("stir_rpm", "")),
                        ramp_c_per_hour=_parse_optional_int(row.get("ramp_c_per_hour", "")),
                        comment=(row.get("comment", "") or "").strip(),
                    )
                )
        return cls(name=name or source.stem, steps=sorted(steps, key=lambda step: step.offset_s))


def sample_program() -> HotplateProgram:
    return HotplateProgram(
        name="sample_program",
        steps=[
            ProgramStep(offset_s=0, plate_c=50, stir_rpm=200, ramp_c_per_hour=10, comment="Warm start"),
            ProgramStep(offset_s=300, plate_c=100, stir_rpm=500, comment="Increase heat and stirring"),
            ProgramStep(offset_s=900, plate_c=25, stir_rpm=0, comment="Cool down"),
        ],
    )


def steps_to_rows(steps: Iterable[ProgramStep]) -> list[dict[str, str]]:
    return [step.to_csv_row() for step in steps]


__all__ = [
    "CSV_COLUMNS",
    "HotplateProgram",
    "ProgramStep",
    "sample_program",
    "steps_to_rows",
]
