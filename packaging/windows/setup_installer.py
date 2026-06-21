from __future__ import annotations

import sys
from pathlib import Path

from cx_Freeze import Executable, setup


PROJECT_ROOT = Path(__file__).resolve().parents[2]
SRC_ROOT = PROJECT_ROOT / "src"
if str(SRC_ROOT) not in sys.path:
    sys.path.insert(0, str(SRC_ROOT))

APP_NAME = "LHS-Dataplate-046440-Hotplate-Control-Panel"
VERSION = "0.1.0"

build_exe_options = {
    "packages": ["lhs_hotplate", "serial", "tkinter"],
    "includes": ["tkinter", "serial"],
    "include_msvcr": True,
    "include_files": [
        (str(PROJECT_ROOT / "README.md"), "README.md"),
        (str(PROJECT_ROOT / "LICENSE"), "LICENSE"),
        (str(PROJECT_ROOT / "docs" / "PROTOCOL.md"), "docs/PROTOCOL.md"),
        (str(PROJECT_ROOT / "examples" / "sample_program.csv"), "examples/sample_program.csv"),
    ],
}

bdist_msi_options = {
    "summary_data": {
        "author": "Open-source release prepared from reverse engineering notes",
        "comments": "LHS/Dataplate/046440 hotplate serial control panel",
    },
    "upgrade_code": "{A7E16B53-5A90-4FC4-ABF7-4A5A0A53E6D1}",
    "all_users": False,
    "install_icon": None,
    "initial_target_dir": rf"[LocalAppDataFolder]Programs\{APP_NAME}",
}

executables = [
    Executable(
        script=str(PROJECT_ROOT / "packaging" / "windows" / "gui_entry.py"),
        base="gui",
        target_name=f"{APP_NAME}.exe",
        shortcut_name=APP_NAME,
        shortcut_dir="ProgramMenuFolder",
    )
]

setup(
    name=APP_NAME,
    version=VERSION,
    description="LHS/Dataplate/046440 hotplate serial control panel",
    options={
        "build_exe": build_exe_options,
        "bdist_msi": bdist_msi_options,
    },
    executables=executables,
)
