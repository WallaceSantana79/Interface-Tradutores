import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from translator_core.renpy_language_menu import apply_menu_patches, find_menu_patches
from translator_core.renpy_review import restore_backup


_MENU = """screen welcome():
    modal True
    vbox:
        hbox:
            xalign 0.5
            textbutton "English" action [Language(None), Return(True)] style "primary"
            textbutton "Español" action [Language("spanish"), Return(True)] style "primary"
        hbox:
            xalign 0.5
            textbutton "Français" text_font "Font.ttf" action [Language("french"), Return(True)] style "primary"
    key "game_menu" action NullAction()

screen preferences():
    vbox:
        textbutton "English" action Language(None) selected (_preferences.language is None) style "pref"
        textbutton "Español" action Language("spanish") selected (_preferences.language == "spanish") style "pref"

label splashscreen:
    call screen welcome
    call screen notice
    return
"""


class RenpyLanguageMenuTests(unittest.TestCase):
    def setUp(self):
        work = tempfile.TemporaryDirectory()
        self.addCleanup(work.cleanup)
        self.root = Path(work.name)
        self.project = self.root / "project"
        self.game = self.project / "game"
        self.ws = self.root / "workspace"
        self.translation = self.game / "tl/portuguese"
        self.translation.mkdir(parents=True)
        (self.translation / "script.rpy").write_bytes(b'translate portuguese strings:\n')
        self.path = self.game / "screens.rpy"

    def test_updates_two_menus_preserving_original_style_actions_and_encoding(self):
        before = _MENU.replace("\n", "\r\n").encode("utf-8-sig")
        self.path.write_bytes(before)
        patches = find_menu_patches(self.project, "portuguese")
        patch_item, = patches
        self.assertEqual(patch_item.screens, ("welcome", "preferences"))
        self.assertTrue(patch_item.patched.startswith(b"\xef\xbb\xbf"))
        displayed = patch_item.patched.decode("utf-8-sig")
        self.assertIn('textbutton "Português" action [Language("portuguese"), Return(True)] style "primary"\r\n', displayed)
        self.assertIn('action Language("portuguese") selected (_preferences.language == "portuguese") style "pref"', displayed)
        self.assertEqual(b"".join(line for line in patch_item.patched.splitlines(keepends=True)
                                  if 'textbutton "Português"'.encode() not in line), before)
        self.assertEqual(self.path.read_bytes(), before)
        backup = apply_menu_patches(self.project, self.ws, patches)
        self.assertEqual(find_menu_patches(self.project, "portuguese"), [])
        restore_backup(self.ws, self.project, backup)
        self.assertEqual(self.path.read_bytes(), before)

    def test_does_not_touch_complex_actions_duplicate_screens_or_translation_files(self):
        custom = _MENU.replace('Language("french"), Return(True)', 'Language("french"), Function(extra), Return(True)')
        self.path.write_text(custom, encoding="utf-8")
        (self.game / "override.rpy").write_text("screen preferences():\n    null\n", encoding="utf-8")
        (self.translation / "script.rpy").write_text(_MENU, encoding="utf-8")
        self.assertEqual(find_menu_patches(self.project, "portuguese"), [])

    def test_cancel_on_stale_source_and_rollback_if_replacement_fails(self):
        self.path.write_text(_MENU, encoding="utf-8")
        two = self.game / "more.rpy"
        second = _MENU.replace("welcome", "welcome_other").replace("preferences", "preferences_other").replace("splashscreen", "splashscreen_other")
        two.write_text(second, encoding="utf-8")
        patches = find_menu_patches(self.project, "portuguese")
        two.write_text(second + "# updated", encoding="utf-8")
        with self.assertRaisesRegex(ValueError, "mudou"):
            apply_menu_patches(self.project, self.ws, patches)
        two.write_text(second, encoding="utf-8")
        replace = os.replace

        def fail_final(src, target):
            if target == self.path:
                raise OSError("falha simulada")
            replace(src, target)

        with patch("translator_core.renpy_language_menu.os.replace", side_effect=fail_final):
            with self.assertRaisesRegex(OSError, "falha simulada"):
                apply_menu_patches(self.project, self.ws, patches)
        self.assertEqual(self.path.read_text(encoding="utf-8"), _MENU)
        self.assertEqual(two.read_text(encoding="utf-8"), second)

    def test_missing_language_and_compiled_only_menus_are_not_patched(self):
        self.path.with_suffix(".rpyc").touch()
        self.assertEqual(find_menu_patches(self.project, "portuguese"), [])
        with self.assertRaisesRegex(ValueError, "Não há"):
            find_menu_patches(self.project, "unknown")
