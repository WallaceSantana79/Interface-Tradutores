from __future__ import annotations

import hashlib
import sys
from pathlib import Path

from .renpy_mods import renpy_game_folder
from .renpy_prepare import LauncherCandidate


CONSOLE_NAME = "zz_interface_tradutores_console.rpy"
CONSOLE_SCRIPT = b"# Managed by Interface Tradutores: diagnostic console.\ninit 999 python:\n    config.console = True\n"


def _linked(path: Path) -> bool:
    return path.is_symlink() or (hasattr(path, "is_junction") and path.is_junction())


def console_state(project: Path) -> str:
    target = renpy_game_folder(project) / CONSOLE_NAME
    compiled = target.with_suffix(".rpyc")
    if _linked(target) or _linked(compiled) or (compiled.exists() and not compiled.is_file()):
        return "external"
    if target.exists():
        return "on" if target.is_file() and target.read_bytes() == CONSOLE_SCRIPT else "external"
    return "external" if compiled.exists() else "off"


def set_console(project: Path, enabled: bool) -> None:
    target = renpy_game_folder(project) / CONSOLE_NAME
    state = console_state(project)
    if state == "external":
        raise ValueError("Já existe um auxiliar de console não gerenciado; ele será preservado.")
    if enabled and state == "off":
        with target.open("xb") as stream:
            stream.write(CONSOLE_SCRIPT)
    elif not enabled and state == "on":
        target.with_suffix(".rpyc").unlink(missing_ok=True)
        target.unlink()


def lint_reports_folder(workspace: Path, project: Path) -> Path:
    identity = str(project.resolve())
    if sys.platform == "win32":
        identity = identity.casefold()
    return workspace / "lint" / hashlib.sha256(identity.encode("utf-8")).hexdigest()


def lint_invocation(launcher: LauncherCandidate, project: Path, report: Path) -> tuple[Path, list[str]]:
    sdk = launcher.exe_path.parent
    args = [str(project.resolve()), "lint", str(report)]
    if sys.platform == "win32":
        # The SDK's console interpreter lets QProcess wait and capture its output.
        runtime_paths = ("py3-windows-x86_64", "windows-x86_64", "py3-windows-i686", "windows-i686")
        script = sdk / "renpy.py"
        if script.is_file():
            for layout in runtime_paths:
                python = sdk / "lib" / layout / "python.exe"
                if python.is_file():
                    return python, [str(script), *args]
    return launcher.exe_path, args
