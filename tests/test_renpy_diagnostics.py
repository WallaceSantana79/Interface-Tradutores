import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from translator_core.renpy_diagnostics import (
    CONSOLE_NAME, console_state, lint_invocation, lint_reports_folder, set_console,
)
from translator_core.renpy_prepare import LauncherCandidate


class RenpyDiagnosticsTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.project = self.root / "Meu jogo"
        (self.project / "game").mkdir(parents=True)
        (self.project / "renpy").mkdir()
        self.helper = self.project / "game" / CONSOLE_NAME

    def test_console_toggles_only_managed_files(self):
        external = self.helper.with_name("unren-console.rpy")
        external.write_text("original", encoding="ascii")
        self.assertEqual(console_state(self.project), "off")
        set_console(self.project, True)
        self.assertEqual(console_state(self.project), "on")
        self.assertIn(b"config.console = True", self.helper.read_bytes())
        self.assertNotIn(b"config.developer", self.helper.read_bytes())
        compiled = self.helper.with_suffix(".rpyc")
        compiled.touch()
        set_console(self.project, False)
        self.assertFalse(self.helper.exists())
        self.assertFalse(compiled.exists())
        self.assertEqual(external.read_text(encoding="ascii"), "original")

    def test_console_does_not_overwrite_manual_or_orphan_helpers(self):
        self.helper.write_bytes(b"# custom")
        self.assertEqual(console_state(self.project), "external")
        for enabled in (True, False):
            with self.assertRaises(ValueError):
                set_console(self.project, enabled)
        self.assertEqual(self.helper.read_bytes(), b"# custom")
        self.helper.unlink()
        compiled = self.helper.with_suffix(".rpyc")
        compiled.write_bytes(b"external bytecode")
        with self.assertRaises(ValueError):
            set_console(self.project, True)
        self.assertEqual(compiled.read_bytes(), b"external bytecode")

    def test_lint_uses_console_interpreter_for_renpy_7_and_8(self):
        for version, layout in (("7.4.11", "windows-x86_64"), ("8.5.3", "py3-windows-x86_64")):
            with self.subTest(version=version), patch("translator_core.renpy_diagnostics.sys.platform", "win32"):
                sdk = self.root / f"renpy-{version}-sdk"
                python = sdk / "lib" / layout / "python.exe"
                python.parent.mkdir(parents=True)
                python.touch()
                (sdk / "renpy.py").touch()
                candidate = LauncherCandidate(version, tuple(map(int, version.split("."))), sdk / "renpy.exe")
                report = self.root / "lint report.txt"
                exe, args = lint_invocation(candidate, self.project, report)
                self.assertEqual(exe, python)
                self.assertEqual(args, [str(sdk / "renpy.py"), str(self.project.resolve()), "lint", str(report)])

    def test_report_history_is_scoped_to_exact_project_path(self):
        workspace = self.root / "workspace"
        self.assertNotEqual(lint_reports_folder(workspace, self.project),
                            lint_reports_folder(workspace, self.root / "Outra pasta" / self.project.name))
