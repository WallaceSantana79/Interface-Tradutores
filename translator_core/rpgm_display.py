"""Read and replace selected display slots in known RPG Maker plugin layouts."""

import json
import re


STORED_DOCUMENT = "InterfaceTradutoresText"
DOCUMENT_PLUGIN = "js/plugins/ze/ui/ui-examine-file.js"
_DOCUMENT_READER = "this.text=i.text(e.Text)"
_LOCALIZED_READER = f"this.text=i.text(e.{STORED_DOCUMENT}??e.Text)"
_STRING = r'"(?:[^"\\\r\n]|\\.)*"'
_DECODER = json.JSONDecoder()

# These rules name whole structures or specific display call sites, not English phrases.
_RULES = {
    "js/plugins/ze/ui/ui-title-screen.js": (
        (r'\{key:"(?:new|continue|gallery|exit|Normal|Easy)",label:(' + _STRING + r')', 1),
        (r'\{key:"(?:Normal|Easy)",label:' + _STRING + r',details:(\[' + _STRING + r'(?:,' + _STRING + r')*\])\}', 1),
        (r'\.menuLabel\(\w+,(' + _STRING + r'),\d+,\d+,', 1),
        (r'\bZEChapterSplash\.show\(\{chapter:(' + _STRING + r'),title:(' + _STRING + r')\}\)', 2),
    ),
    "js/plugins/menu.js": (
        (r'\{key:"(?:items|notepad|map|gallery|options|skipIntro)",[^{};]{0,170}?,text:(' + _STRING + r')', 1),
    ),
    "js/plugins/ze/ui/ui-save-menu.js": (
        (r',a=(\[' + _STRING + r',' + _STRING + r'\]),r=a\.map\(', 1),
        (r'\?(' + _STRING + r'):(' + _STRING + r')\+number\(', 2),
        (r'\bthis\.message=(' + _STRING + r'),this\.sprite', 1),
        (r'\bthis\.load\?(' + _STRING + r'):(' + _STRING + r'),320,370,', 2),
        (r'\bthis\.load\?(' + _STRING + r'):(' + _STRING + r'):this\.load\?', 2),
        (r'\blabel\(this\.load\?(' + _STRING + r')\+name\(this\.id\)\+"\?":(' + _STRING + r')\+name\(this\.id\)\+"\?"', 2),
        (r'\bthis\.fromTitle\?' + _STRING + r':"\?"\):(' + _STRING + r'):o\?' + _STRING + r'\+name\(this\.id\)\+"\?":(' + _STRING + r')\+name\(this\.id\)', 2),
        (r'\|\|(' + _STRING + r');\$item\.draw_rule', 1),
        (r'\bt\?\[(' + _STRING + r'),t\]:e\.split', 1),
        (r'\blabel\([^,;]{0,160}\?this\.load\?(' + _STRING + r'):(' + _STRING + r'):(' + _STRING + r'),t\.x', 3),
    ),
    "js/plugins/ze/ui/ui-gameover.js": (
        (r'\bZETutorial\?\.show\?\.\(\d+,\d+,\d+,(' + _STRING + r')\)', 1),
    ),
    DOCUMENT_PLUGIN: (
        (r'\bthis\.heading=\w+\?(' + _STRING + r'):\w+\?', 1),
    ),
    "js/plugins/ze/ui/ui-chapter-splash.js": (
        (r'Object\.freeze\(\{chapter:(' + _STRING + r'),title:(' + _STRING + r'),sound:', 2),
    ),
    "js/plugins/gallery.js": (
        (r'\bconst\s+\w+="zeGallery",\w+=(\[' + _STRING + r'(?:,' + _STRING + r')*\])', 1),
        (r'\.\s*drawSFont(?:Center)?\(\w+,(' + _STRING + r')(?=,|\+)', 1),
    ),
}


def display_files():
    return tuple(_RULES)


def enable_document_display(script: str) -> str:
    if script.count(_LOCALIZED_READER) == 1 and _DOCUMENT_READER not in script:
        return script
    if script.count(_DOCUMENT_READER) != 1 or _LOCALIZED_READER in script:
        raise ValueError("Leitor de documentos incompatível. Os identificadores não podem ser preservados nesta versão.")
    return script.replace(_DOCUMENT_READER, _LOCALIZED_READER, 1)


def document_display_enabled(script: str) -> bool:
    return _LOCALIZED_READER in script and enable_document_display(script) == script


def literal_slots(script: str, rules):
    slots = {}
    for pattern, groups in rules:
        for match in re.finditer(pattern, script):
            for i in range(1, groups + 1):
                start, end = match.span(i)
                try:
                    value = json.loads(script[start:end])
                except ValueError:
                    continue
                if isinstance(value, str):
                    slots[start, end] = value
                elif isinstance(value, list):
                    for part in re.finditer(_STRING, script[start:end]):
                        slots[start + part.start(), start + part.end()] = _DECODER.decode(part[0])
    return [(start, end, value) for (start, end), value in sorted(slots.items()) if value.strip()]


def plugin_slots(name: str, script: str):
    return literal_slots(script, _RULES.get(name, ()))


_EVENT_RULES = (
    (r'\bZETutorial\.show\(\s*-?\d+,\s*-?\d+,\s*\d+,\s*(' + _STRING + r')\s*\)', 1),
    (r'\bZEChapterSplash\.show\(\{\s*chapter:\s*(' + _STRING + r'),\s*title:\s*(' + _STRING + r')\s*\}\)', 2),
)


def event_slots(script: str):
    # Only complete, standalone calls. Never search arbitrary event code for strings.
    return literal_slots(script, [
        (r"\A\s*(?:window\.)?" + pattern + r"\s*;?\s*\Z", groups)
        for pattern, groups in _EVENT_RULES
    ])


def replace_literals(script: str, edits: dict[tuple[int, int], str]) -> str:
    for (start, end), value in sorted(edits.items(), reverse=True):
        encoded = json.dumps(value, ensure_ascii=False).replace("\u2028", r"\u2028").replace("\u2029", r"\u2029")
        script = script[:start] + encoded + script[end:]
    return script
