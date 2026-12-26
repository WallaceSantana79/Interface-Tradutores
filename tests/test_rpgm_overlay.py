from __future__ import annotations

import json
import re
import shutil
import unittest
import uuid
from pathlib import Path
from unittest.mock import patch

from translator_core.orchestrator import exportar, importar
from translator_core.argos_translate import ArgosTranslateConfig, translate_renpy_argos
from translator_core.rpgm_core import (
    OVERLAY_PLUGIN_FILENAME, carregar_dados_globais, carregar_placeholders, detectar_runtime_rpgm,
    detectar_versao_rpgm, inspect_rpgm_plugin_labels, instalar_overlay_rpgm,
)


class RpgmOverlayAndRecursiveTests(unittest.TestCase):
    def setUp(self) -> None:
        base = Path.cwd() / ".tmp_tests"
        base.mkdir(parents=True, exist_ok=True)
        self.root = base / f"overlay_test_{uuid.uuid4().hex}"
        self.root.mkdir(parents=True, exist_ok=True)
        self.workspace = self.root / "workspace"

    def tearDown(self) -> None:
        shutil.rmtree(self.root, ignore_errors=True)

    def test_read_runtime_version_without_starting_the_game_or_requiring_plugins(self) -> None:
        for runtime, relative, version in (
            ("MZ", "js/rmmz_core.js", "1.10.0"),
            ("MV", "www/js/rpg_core.js", "1.6.2"),
        ):
            project = self.root / runtime
            script = project / relative
            script.parent.mkdir(parents=True)
            script.write_text(f"Utils.RPGMAKER_VERSION = '{version}';\n", encoding="utf-8-sig")
            self.assertEqual(detectar_versao_rpgm(project), f"{runtime} {version}")
            self.assertEqual(detectar_versao_rpgm(script.parent.parent / "data"), f"{runtime} {version}")
            script.write_text("// No version found\n", encoding="utf-8")
            self.assertEqual(detectar_versao_rpgm(project), runtime)
        self.assertIsNone(detectar_versao_rpgm(self.root / "unknown"))

    def test_import_changes_plugins_only_when_requested_and_backs_up_config(self) -> None:
        project = self.root / "game"
        data, js = project / "data", project / "js"
        data.mkdir(parents=True)
        js.mkdir()
        (js / "rmmz_core.js").write_text("Utils.RPGMAKER_VERSION = '1.10.0';\n", encoding="utf-8")
        config = js / "plugins.js"
        original = b"var $plugins = [];\n"
        config.write_bytes(original)
        (data / "PluginData.json").write_text('{"headerText":"Hello there"}', encoding="utf-8")
        result = exportar("rpgm", project, self.workspace)
        self.assertTrue(result.success, result.message)
        ws = self.workspace / "rpgm"
        txt = ws / "rpgm_translations.txt"
        txt.write_text(txt.read_text(encoding="utf-8").replace("Hello there", "Ola"), encoding="utf-8")
        plugin = js / "plugins" / OVERLAY_PLUGIN_FILENAME
        result = importar("rpgm", project, self.workspace, txt, criar_backup=True)
        self.assertTrue(result.success, result.message)
        self.assertEqual(config.read_bytes(), original)
        self.assertFalse(plugin.exists())
        result = importar("rpgm", project, self.workspace, txt, criar_backup=True, rpgm_install_overlay=True)
        self.assertTrue(result.success, result.message)
        self.assertTrue(plugin.is_file())
        self.assertIn(OVERLAY_PLUGIN_FILENAME.removesuffix(".js"), config.read_text(encoding="utf-8"))
        backed_up, = (ws / "backups").glob("*/js/plugins.js")
        self.assertEqual(backed_up.read_bytes(), original)

    def test_rpgm_multiline_and_trailing_empty_placeholder_rows_round_trip(self) -> None:
        project = self.root / "multiline"
        project.mkdir()
        actors = project / "Actors.json"
        original = json.dumps([None, {"name": "Hello", "description": "First row\nValue \\V[1]"},
                               {"name": "Still in order"}])
        actors.write_text(original, encoding="utf-8")
        weapons = project / "Weapons.json"
        weapons.write_text('[null, {"name":"Next file"}]', encoding="utf-8")
        self.assertTrue(exportar("rpgm", project, self.workspace).success)
        txt = self.workspace / "rpgm" / "rpgm_translations.txt"
        source = txt.read_text(encoding="utf-8")
        self.assertIn("First row[PLACEHOLDER_0]Value [PLACEHOLDER_1]\nStill in order", source)
        translated = source.replace("Hello", "Ola").replace("First row", "Primeira linha").replace("Value", "Valor")
        for broken in (translated.replace("Still in order\n", ""), translated.replace("[PLACEHOLDER_1]", "")):
            txt.write_text(broken, encoding="utf-8")
            result = importar("rpgm", project, self.workspace, txt, criar_backup=True)
            self.assertFalse(result.success, result.message)
            self.assertEqual(actors.read_text(encoding="utf-8"), original)
        txt.write_text(translated, encoding="utf-8")
        result = importar("rpgm", project, self.workspace, txt, criar_backup=True)
        self.assertTrue(result.success, result.message)
        self.assertFalse(result.warnings)
        data = json.loads(actors.read_text(encoding="utf-8"))
        self.assertEqual(data[1], {"name": "Ola", "description": "Primeira linha\nValor \\V[1]"})
        self.assertEqual(data[2], {"name": "Still in order"})

    def test_safe_rpgm_argos_round_trip_keeps_scripts_and_plugin_parameters(self) -> None:
        project = self.root / "mz"
        data = project / "data"
        data.mkdir(parents=True)
        commands = [
            {"code": 401, "parameters": ["Hello \\V[1]."]},
            {"code": 102, "parameters": [["Yes", "No"], 1, 0]},
            {"code": 402, "parameters": [0, "Yes"]},
            {"code": 355, "parameters": ['doSomething("Do not translate the script")']},
            {"code": 357, "parameters": ["Plugin", "Action", "", {"title": "Plugin title"}]},
        ]
        path = data / "Map001.json"
        path.write_text(json.dumps({"events": [None, {"name": "EV001", "pages": [{"list": commands}]}]}), encoding="utf-8")
        original = path.read_bytes()
        other = self.root / "other"
        shutil.copytree(project, other)
        ws = self.workspace / "rpgm"
        self.assertTrue(exportar("rpgm", project, self.workspace, rpgm_safe_only=True).success)
        txt = ws / "rpgm_translations.txt"
        self.assertEqual(txt.read_text(encoding="utf-8").splitlines(),
                         ["=== ARQUIVO_000 ===", "Hello [PLACEHOLDER_0].", "Yes", "No", "Yes", ""])
        words = {"Hello [PLACEHOLDER_0].": "Ola [PLACEHOLDER_0].", "Yes": "Sim", "No": "Nao"}
        with patch("translator_core.argos_translate._make_translator", return_value=lambda lines: [words[line] for line in lines]):
            result = translate_renpy_argos(ArgosTranslateConfig(txt, self.root / "offline-model"))
        self.assertTrue(result.success, result.message)
        translated = Path(result.generated_files[0])
        wrong_project = importar("rpgm", other, self.workspace, translated, criar_backup=True)
        self.assertFalse(wrong_project.success)
        self.assertEqual((other / "data" / path.name).read_bytes(), original)
        path.write_bytes(original + b"\n")
        changed = importar("rpgm", project, self.workspace, translated, criar_backup=True)
        self.assertFalse(changed.success)
        self.assertEqual(path.read_bytes(), original + b"\n")
        path.write_bytes(original)
        result = importar("rpgm", project, self.workspace, translated, criar_backup=True)
        self.assertTrue(result.success, result.message)
        actual = json.loads(path.read_bytes())["events"][1]["pages"][0]["list"]
        self.assertEqual(actual[0]["parameters"], ["Ola \\V[1]."])
        self.assertEqual(actual[1]["parameters"], [["Sim", "Nao"], 1, 0])
        self.assertEqual(actual[2]["parameters"], [0, "Sim"])
        self.assertEqual(actual[3:], commands[3:])

    def test_plugin_labels_only_change_display_fields_and_require_backup(self) -> None:
        project = self.root / "unrelated-game"
        data_dir, js = project / "data", project / "js"
        data_dir.mkdir(parents=True)
        js.mkdir()
        system = {"gameTitle": "New farm game", "terms": {"commands": [None, "Save"],
                  "messages": {"possession": "Possession %1"}}, "switches": ["Keep me"], "startMapId": 22}
        system_path = data_dir / "System.json"
        system_path.write_text(json.dumps(system), encoding="utf-8")
        config = js / "plugins.js"
        rows = [
            {"name": "DSI-WorldCore", "status": True, "parameters": {
                "monthConfigs:arr_struct": json.dumps([json.dumps({"monthName:str": "Autumn"})]),
                "weatherConfigs:arr_struct": json.dumps([json.dumps({"weatherId:str": "breeze", "weatherName:str": "Autumn breeze"})]),
            }},
            {"name": "DSI-WorldCore-SimpleTimeHudAddon", "status": True, "parameters": {
                "extraInfo:note": json.dumps("Year %year (%weekday)\n\\c[1]Weather:\\c[0] %weather %weatherIcon")}},
            {"name": "VisuMZ_1_ItemsEquipsCore", "status": True, "parameters": {
                "StatusWindow:struct": json.dumps({"LabelSpeed:str": "Speed", "DrawItemData:func": "JS logic"}),
                "Categories:struct": '{"id":"Category: Raw"}'}},
            {"name": "WD_FactionsTraits_Premium", "status": True, "parameters": {"ButtonName": "Relationships", "ID": "Keep"}},
            {"name": "CGMZ_MenuCommandWindow", "status": True, "parameters": {"Commands": json.dumps([
                json.dumps({"Command Name": "Quests", "Command Symbol": "Quests", "JS Command": "openQuests()"})
            ])}},
            {"name": "Unknown", "status": True, "parameters": {"LabelSpeed:str": "Never translate"}},
            {"name": "VisuMZ_3_MessageLog", "status": True, "parameters": {"MainMenu:struct": '{"Name:str":42}'}},
            {"name": "CGMZ_QuestSystem", "status": False, "parameters": {"Quest Tracker Text": "Inactive quest"}},
        ]
        original = "// header\nvar $plugins =\n" + json.dumps(rows) + ";\n"
        config.write_text(original, encoding="utf-8", newline="")
        coverage = inspect_rpgm_plugin_labels(project)
        self.assertIn("CGMZ_MenuCommandWindow", coverage.supported)
        self.assertEqual(coverage.skipped, ("Unknown", "VisuMZ_3_MessageLog"))
        ws = self.workspace / "rpgm"
        txt = ws / "rpgm_translations.txt"
        result = exportar("rpgm", project, self.workspace, rpgm_safe_only=True)
        self.assertTrue(result.success)
        self.assertIn("TXT sem textos de plugins", result.message)
        self.assertNotIn("Relationships", txt.read_text(encoding="utf-8"))
        result = exportar("rpgm", project, self.workspace, rpgm_safe_only=True, rpgm_plugin_labels=True)
        self.assertTrue(result.success, result.message)
        self.assertIn("rótulo(s)", result.message)
        self.assertTrue(any("2 plugin(s)" in warning for warning in result.warnings))
        src = txt.read_text(encoding="utf-8")
        for skipped in ("JS logic", "Category: Raw", "Never translate", "Keep me", "Inactive quest", "New farm game"):
            self.assertNotIn(skipped, src)
        key = next(key for key, name in json.loads((ws / "rpgm_mapa_arquivos.json").read_bytes()).items()
                   if name == "js/plugins.js")
        texts = carregar_dados_globais(txt)
        tags = carregar_placeholders(ws / "rpgm_placeholders.txt")[key]
        hud = next(i for i, row in enumerate(texts[key]) if row.startswith("Year"))
        self.assertEqual(tags[hud], ["%year", "%weekday", "\n", "\\c[1]", "\\c[0]", "%weather", "%weatherIcon"])
        translated = ws / "translated.txt"
        output = src.replace("Possession", "Posse").replace("Save", "Salvar").replace("Year", "Ano") \
            .replace("Weather:", "Clima:").replace("Autumn breeze", "Brisa de outono").replace("Speed", "Velocidade") \
            .replace("Relationships", "Relacoes").replace("Quests", "Missoes")
        translated.write_text(output.replace("Ano [PLACEHOLDER_0]", "Ano %month [PLACEHOLDER_0]"), encoding="utf-8")
        self.assertFalse(importar("rpgm", project, self.workspace, translated, criar_backup=False).success)
        self.assertEqual(json.loads(system_path.read_bytes()), system)
        self.assertEqual(config.read_text(encoding="utf-8"), original)
        translated.write_text(output, encoding="utf-8")
        result = importar("rpgm", project, self.workspace, translated, criar_backup=False)
        self.assertTrue(result.success, result.message)
        backup, = (ws / "backups").glob("*/js/plugins.js")
        self.assertEqual(backup.read_text(encoding="utf-8"), original)
        system["terms"] = {"commands": [None, "Salvar"], "messages": {"possession": "Posse %1"}}
        self.assertEqual(json.loads(system_path.read_bytes()), system)
        saved = config.read_text(encoding="utf-8")
        saved_rows, _ = json.JSONDecoder().raw_decode(saved[saved.index("["):])
        world = saved_rows[0]["parameters"]
        self.assertEqual(world["monthConfigs:arr_struct"], rows[0]["parameters"]["monthConfigs:arr_struct"])
        weather = json.loads(json.loads(world["weatherConfigs:arr_struct"])[0])
        self.assertEqual(weather, {"weatherId:str": "breeze", "weatherName:str": "Brisa de outono"})
        self.assertEqual(json.loads(saved_rows[1]["parameters"]["extraInfo:note"]),
                         "Ano %year (%weekday)\n\\c[1]Clima:\\c[0] %weather %weatherIcon")
        self.assertEqual(json.loads(saved_rows[2]["parameters"]["StatusWindow:struct"]),
                         {"LabelSpeed:str": "Velocidade", "DrawItemData:func": "JS logic"})
        command, = json.loads(saved_rows[4]["parameters"]["Commands"])
        self.assertEqual(json.loads(command),
                         {"Command Name": "Missoes", "Command Symbol": "Quests", "JS Command": "openQuests()"})
        self.assertEqual(saved_rows[-3:], rows[-3:])

    def test_unrecognized_plugin_config_does_not_block_system_export(self) -> None:
        project = self.root / "game"
        data, js = project / "data", project / "js"
        data.mkdir(parents=True)
        js.mkdir()
        config = js / "plugins.js"
        original = 'var $plugins = []; console.log("extra");'
        config.write_text(original, encoding="utf-8")
        (data / "System.json").write_text('{"terms":{"commands":["Save"]}}', encoding="utf-8")
        self.assertTrue(inspect_rpgm_plugin_labels(project).warning)
        result = exportar("rpgm", project, self.workspace, rpgm_safe_only=True, rpgm_plugin_labels=True)
        self.assertTrue(result.success, result.message)
        self.assertTrue(result.warnings)
        self.assertEqual(config.read_text(encoding="utf-8"), original)

    def test_rpgm_recursive_generic_extraction_for_plugin_json(self) -> None:
        project = self.root / "rpgm_plugin_recursive"
        plugin_json = project / "www" / "data" / "PKD_PhoneMenu" / "ShopApp" / "settings.json"
        plugin_json.parent.mkdir(parents=True)
        plugin_json.write_text(
            json.dumps(
                {
                    "ui": {
                        "headerText": "Open Store",
                        "buttons": [
                            {"label": "Buy now"},
                            {"label": "Sell items"},
                        ],
                        "assets": {
                            "icon": "img/system/IconSet.png",
                            "portrait": "img/portraits/Hero.jpg",
                            "effect": "img/effects/Blink.gif",
                            "trailer": "movies/intro.mp4",
                        },
                    },
                    "meta": {"plugin": "PKD_PhoneMenu"},
                },
                ensure_ascii=False,
            ),
            encoding="utf-8",
        )

        export_result = exportar("rpgm", project, self.workspace)
        self.assertTrue(export_result.success, export_result.message)

        translated_path = self.workspace / "rpgm" / "rpgm_translations.txt"
        content = translated_path.read_text(encoding="utf-8")
        self.assertIn("Open Store", content)
        self.assertIn("Buy now", content)
        self.assertIn("Sell items", content)
        self.assertNotIn("img/system/IconSet.png", content)
        self.assertNotIn("img/portraits/Hero.jpg", content)
        self.assertNotIn("img/effects/Blink.gif", content)
        self.assertNotIn("movies/intro.mp4", content)

        translated_path.write_text(
            content.replace("Open Store", "Abrir loja")
            .replace("Buy now", "Comprar agora")
            .replace("Sell items", "Vender itens"),
            encoding="utf-8",
        )

        import_result = importar("rpgm", project, self.workspace, translated_path, criar_backup=False)
        self.assertTrue(import_result.success, import_result.message)

        parsed = json.loads(plugin_json.read_text(encoding="utf-8"))
        self.assertEqual(parsed["ui"]["headerText"], "Abrir loja")
        self.assertEqual(parsed["ui"]["buttons"][0]["label"], "Comprar agora")
        self.assertEqual(parsed["ui"]["buttons"][1]["label"], "Vender itens")
        self.assertEqual(parsed["ui"]["assets"]["icon"], "img/system/IconSet.png")
        self.assertEqual(parsed["ui"]["assets"]["portrait"], "img/portraits/Hero.jpg")
        self.assertEqual(parsed["ui"]["assets"]["effect"], "img/effects/Blink.gif")
        self.assertEqual(parsed["ui"]["assets"]["trailer"], "movies/intro.mp4")

    def test_rpgm_aggressive_filter_skips_map_preset_style_fields(self) -> None:
        project = self.root / "rpgm_aggressive_filter"
        file_path = project / "www" / "data" / "PluginData.json"
        file_path.parent.mkdir(parents=True)
        file_path.write_text(
            json.dumps(
                {
                    "mapPreset": "Debug Room",
                    "debugContainerName": "Village Container",
                    "headerText": "Main Menu",
                    "optionLabel": "Start",
                },
                ensure_ascii=False,
            ),
            encoding="utf-8",
        )

        export_result = exportar("rpgm", project, self.workspace)
        self.assertTrue(export_result.success, export_result.message)

        translated_path = self.workspace / "rpgm" / "rpgm_translations.txt"
        content = translated_path.read_text(encoding="utf-8")
        self.assertIn("Main Menu", content)
        self.assertIn("Start", content)
        self.assertNotIn("Debug Room", content)
        self.assertNotIn("Village Container", content)

    def test_rpgm_legacy_map_ambiguous_filename_generates_warning(self) -> None:
        project = self.root / "rpgm_legacy_ambiguous"
        file_a = project / "www" / "data" / "FolderA" / "config.json"
        file_b = project / "www" / "data" / "FolderB" / "config.json"
        file_a.parent.mkdir(parents=True)
        file_b.parent.mkdir(parents=True)
        file_a.write_text(json.dumps({"title": "Alpha"}, ensure_ascii=False), encoding="utf-8")
        file_b.write_text(json.dumps({"title": "Beta"}, ensure_ascii=False), encoding="utf-8")

        workspace_rpgm = self.workspace / "rpgm"
        workspace_rpgm.mkdir(parents=True)
        (workspace_rpgm / "rpgm_translations.txt").write_text(
            "=== ARQUIVO_000 ===\nTitulo traduzido\n\n",
            encoding="utf-8",
        )
        (workspace_rpgm / "rpgm_placeholders.txt").write_text(
            "=== ARQUIVO_000 ===\n\n\n",
            encoding="utf-8",
        )
        (workspace_rpgm / "rpgm_mapa_arquivos.json").write_text(
            json.dumps({"ARQUIVO_000": "config.json"}, ensure_ascii=False, indent=2),
            encoding="utf-8",
        )

        import_result = importar(
            "rpgm",
            project,
            self.workspace,
            workspace_rpgm / "rpgm_translations.txt",
            criar_backup=False,
        )
        self.assertTrue(import_result.success, import_result.message)
        self.assertTrue(any("ambíguo" in warning for warning in import_result.warnings))

        parsed_a = json.loads(file_a.read_text(encoding="utf-8"))
        parsed_b = json.loads(file_b.read_text(encoding="utf-8"))
        self.assertEqual(parsed_a["title"], "Alpha")
        self.assertEqual(parsed_b["title"], "Beta")

    def test_overlay_installation_is_idempotent_on_mz(self) -> None:
        project = self.root / "rpgm_overlay_mz"
        js_dir = project / "www" / "js"
        plugins_dir = js_dir / "plugins"
        plugins_dir.mkdir(parents=True)
        (js_dir / "rmmz_core.js").write_text("// mz runtime", encoding="utf-8")
        (js_dir / "plugins.js").write_text("var $plugins = [];\n", encoding="utf-8")

        self.assertEqual(detectar_runtime_rpgm(project), "mz")

        ok_first, message_first = instalar_overlay_rpgm(project)
        ok_second, message_second = instalar_overlay_rpgm(project)
        self.assertTrue(ok_first, message_first)
        self.assertTrue(ok_second, message_second)

        plugin_file = plugins_dir / OVERLAY_PLUGIN_FILENAME
        self.assertTrue(plugin_file.exists())
        plugin_source = plugin_file.read_text(encoding="utf-8")
        self.assertNotIn(".trimEnd(", plugin_source)
        self.assertNotIn(".trimStart(", plugin_source)
        self.assertIn("bindOverlayInputGuards", plugin_source)
        self.assertIn("stopPropagation", plugin_source)

        plugins_js = (js_dir / "plugins.js").read_text(encoding="utf-8")
        match = re.search(r"\$plugins\s*=\s*(\[[\s\S]*\])\s*;", plugins_js)
        self.assertIsNotNone(match)
        payload = json.loads(match.group(1) if match else "[]")
        entries = [item for item in payload if item.get("name") == "InterfaceTradutoresOverlay"]
        self.assertEqual(len(entries), 1)
        self.assertTrue(entries[0].get("status"))

    def test_rpgm_generic_extraction_does_not_translate_picture_names_in_events(self) -> None:
        project = self.root / "rpgm_event_picture_name"
        map_path = project / "www" / "data" / "Map001.json"
        map_path.parent.mkdir(parents=True)
        map_path.write_text(
            json.dumps(
                {
                    "events": [
                        None,
                        {
                            "pages": [
                                {
                                    "list": [
                                        {
                                            "code": 231,
                                            "parameters": [1, "Aviso Legal do PC", 0, 0, 0, 100, 100, 255, 0],
                                        },
                                        {
                                            "code": 401,
                                            "parameters": ["Linha de diálogo válida"],
                                        },
                                    ]
                                }
                            ]
                        },
                    ]
                },
                ensure_ascii=False,
            ),
            encoding="utf-8",
        )

        export_result = exportar("rpgm", project, self.workspace)
        self.assertTrue(export_result.success, export_result.message)

        translated_path = self.workspace / "rpgm" / "rpgm_translations.txt"
        content = translated_path.read_text(encoding="utf-8")
        self.assertIn("Linha de diálogo válida", content)
        self.assertNotIn("Aviso Legal do PC", content)

        translated_path.write_text(
            content.replace("Linha de diálogo válida", "Linha traduzida"),
            encoding="utf-8",
        )

        import_result = importar("rpgm", project, self.workspace, translated_path, criar_backup=False)
        self.assertTrue(import_result.success, import_result.message)

        parsed = json.loads(map_path.read_text(encoding="utf-8"))
        commands = parsed["events"][1]["pages"][0]["list"]
        self.assertEqual(commands[0]["parameters"][1], "Aviso Legal do PC")
        self.assertEqual(commands[1]["parameters"][0], "Linha traduzida")

    def test_rpgm_script_phrase_filter_skips_technical_and_keeps_user_text(self) -> None:
        project = self.root / "rpgm_script_filter"
        map_path = project / "www" / "data" / "Map001.json"
        map_path.parent.mkdir(parents=True)
        map_path.write_text(
            json.dumps(
                {
                    "events": [
                        None,
                        {
                            "pages": [
                                {
                                    "list": [
                                        {
                                            "code": 355,
                                            "parameters": [
                                                'this.mapPreset("Debug Room"); $gameMessage.add("Você quer continuar?"); this.cmd("center");'
                                            ],
                                        }
                                    ]
                                }
                            ]
                        },
                    ]
                },
                ensure_ascii=False,
            ),
            encoding="utf-8",
        )

        export_result = exportar("rpgm", project, self.workspace)
        self.assertTrue(export_result.success, export_result.message)

        translated_path = self.workspace / "rpgm" / "rpgm_translations.txt"
        content = translated_path.read_text(encoding="utf-8")
        self.assertIn("Você quer continuar?", content)
        self.assertNotIn("Debug Room", content)
        self.assertNotIn("center", content)

    def test_rpgm_generic_extraction_skips_character_name_asset_fields(self) -> None:
        project = self.root / "rpgm_actor_assets"
        actors_path = project / "data" / "Actors.json"
        actors_path.parent.mkdir(parents=True)
        actors_path.write_text(
            json.dumps(
                [
                    None,
                    {
                        "name": "Truck Driver",
                        "characterName": "!$Truck",
                        "faceName": "Actor1",
                    },
                ],
                ensure_ascii=False,
            ),
            encoding="utf-8",
        )

        export_result = exportar("rpgm", project, self.workspace)
        self.assertTrue(export_result.success, export_result.message)

        translated_path = self.workspace / "rpgm" / "rpgm_translations.txt"
        content = translated_path.read_text(encoding="utf-8")
        self.assertIn("Truck Driver", content)
        self.assertNotIn("!$Truck", content)
        self.assertNotIn("Actor1", content)

        translated_path.write_text(content.replace("Truck Driver", "Motorista"), encoding="utf-8")

        import_result = importar("rpgm", project, self.workspace, translated_path, criar_backup=False)
        self.assertTrue(import_result.success, import_result.message)

        parsed = json.loads(actors_path.read_text(encoding="utf-8"))
        self.assertEqual(parsed[1]["name"], "Motorista")
        self.assertEqual(parsed[1]["characterName"], "!$Truck")
        self.assertEqual(parsed[1]["faceName"], "Actor1")


if __name__ == "__main__":
    unittest.main()
