import unittest

from translator_core.rpgm_core import _collect_text_targets, _safe_text_targets
from translator_core.title_policy import is_game_title_key


class TitlePolicyTests(unittest.TestCase):
    def test_only_explicit_title_keys_are_protected(self):
        for key in ("gameTitle", "productName", "Config.Window_Title", "application/config/name"):
            self.assertTrue(is_game_title_key(key), key)
        for key in ("questTitle", "name", "title", "description", 12, None):
            self.assertFalse(is_game_title_key(key), key)

    def test_rpgm_system_title_is_not_changed_in_either_mode(self):
        for collect in (_collect_text_targets, lambda data: _safe_text_targets(data, "System.json")):
            system = {"gameTitle": "Original title", "terms": {"commands": ["Save"]}}
            targets = collect(system)
            self.assertNotIn("Original title", [target.protected_text for target in targets])
            for target in targets:
                target.apply("Salvar")
            self.assertEqual(system["gameTitle"], "Original title")
