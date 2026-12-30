"""Conservative, read-only discovery of RPG Maker display fields from plugin headers."""

from __future__ import annotations

import hashlib
import json
import re
from dataclasses import dataclass, field
from pathlib import Path

from .title_policy import is_game_title_key


_NAME = re.compile(r"[\w .()-]+(?:/[\w .()-]+)*")
_HEADER = re.compile(r"/\*(?::|~struct~([^:*\r\n]+):)([^\S\r\n]*[\r\n].*?)\*/", re.S)
_TAG = re.compile(r"^[ \t]*(?:\*[ \t]*)?@(\w+)(?:[ \t]+([^\r\n]*))?\r?$", re.M)
_STRUCT = re.compile(r"struct<([^<>]+)>(\[\])?")
_TEXT_TYPES = {"string", "text", "multiline_string", "note"}
_DISPLAY_NAMES = {
    "text", "message", "body", "caption", "label", "description", "helptext", "tooltip",
    "tooltiptext", "dialogue", "dialoguetext", "hint", "hinttext", "prompt", "prompttext",
    "notification", "notificationtext", "displaytext", "messagetext", "heading", "buttontext",
    "messages", "lines", "captions", "choices", "choicetext", "pages",
}
_NON_DISPLAY_COMMANDS = {"script", "eval", "execute", "run", "store", "flag", "switch", "variable",
                         "load", "register", "record", "archive", "save", "hash", "id", "key"}
_DISPLAY_COMMAND_START = re.compile(r"^(show|display|say|toast|notify|open|set|change|update|gab)$")
_DISPLAY_DOC = re.compile(r"\b(?:show(?:n|s)?|display(?:ed|s)?|present(?:ed|s)?|draw(?:n|s)?)\b.{0,120}\b(?:text|window|screen|message|label|picture|caption)\b", re.I)
_DISPLAY_PARAM = re.compile(r"(?:escape|esc|cancel|confirm|back|close|exit|open|ok|save|load|menu|button|option)text$|optionname$")
_UNSAFE_VALUE = re.compile(r"^\s*(?:[\[{]|\w+://|[A-Za-z]:[\\/])|(?:^|[\\/])[\w .-]+\.(?:png|webp|json|js|ogg|m4a|wav|glb|ttf)$", re.I)


@dataclass
class PluginSchema:
    params: dict[str, str] = field(default_factory=dict)
    commands: dict[str, dict[str, str]] = field(default_factory=dict)
    structs: dict[str, dict[str, str]] = field(default_factory=dict)
    described_commands: set[str] = field(default_factory=set)


def _words(name: str) -> list[str]:
    return re.findall(r"[a-z]+", re.sub(r"(?<=[a-z])(?=[A-Z])", " ", name).lower())


def _display_value(value: str) -> bool:
    return bool(value.strip()) and not _UNSAFE_VALUE.search(value) and re.search(r"[^\W\d_]", value) is not None


def _parse(headers) -> PluginSchema:
    result = PluginSchema()
    for struct_name, body in headers:
        fields = result.structs.setdefault(struct_name.strip(), {}) if struct_name else result.params
        key = command = None
        for tag, value in _TAG.findall(body):
            value = value.strip()
            if tag == "command" and not struct_name:
                command = value
                fields = result.commands.setdefault(value, {})
                key = None
            elif tag == "desc" and command and key is None and _DISPLAY_DOC.search(value):
                result.described_commands.add(command)
            elif tag in {"arg", "param"}:
                key = value
                # RPG Maker text arguments without a type default to strings.
                fields.setdefault(key, "string")
            elif tag == "type" and key is not None:
                fields[key] = value
    return result


class Schemas:
    def __init__(self, data_dir: Path, expected: dict | None = None):
        self.root = data_dir.parent / "js" / "plugins"
        self.expected = expected
        self.hashes: dict[str, str | None] = {}
        self.schemas: dict[str, PluginSchema] = {}

    def load(self, name: str) -> PluginSchema:
        if not isinstance(name, str) or not _NAME.fullmatch(name) or any(p.strip() in {"", ".", ".."} for p in name.split("/")):
            return PluginSchema()
        if self.expected is not None and name not in self.expected:
            return PluginSchema()
        if name not in self.schemas:
            raw = b""
            path = self.root / (name + ".js")
            try:
                if (not path.is_symlink() and not self.root.is_symlink()
                        and self.root.resolve().is_relative_to(self.root.parent.parent.resolve())
                        and path.resolve().is_relative_to(self.root.resolve()) and path.is_file()):
                    with path.open("rb") as stream:
                        raw = stream.read(128 * 1024)
            except OSError:
                pass
            # Hash the declarations rather than the JS body, which can contain translated labels.
            headers = _HEADER.findall(raw.decode("utf-8-sig", errors="replace"))
            digest = hashlib.sha256(json.dumps(headers, ensure_ascii=False).encode("utf-8")).hexdigest() if headers else None
            if self.expected is not None and self.expected[name] != digest:
                raise ValueError(f"O esquema do plugin {name} mudou desde a exportação. Exporte novamente.")
            self.hashes[name] = digest
            self.schemas[name] = _parse(headers)
        return self.schemas[name]

    def verify(self) -> None:
        for name in self.expected or ():
            self.load(name)
            if name not in self.hashes:
                raise ValueError("Plano de esquemas de plugin inválido. Exporte novamente.")

    def event(self, name: str, command: str, args: dict):
        if not isinstance(command, str):
            return
        words = _words(command)
        if not words or _NON_DISPLAY_COMMANDS.intersection(words):
            return
        schema = self.load(name)
        if not _DISPLAY_COMMAND_START.fullmatch(words[0]) and command not in schema.described_commands:
            return
        fields = schema.commands.get(command, {})
        yield from _fields(args, fields, schema, (), 0)

    def parameters(self, name: str, args: dict):
        schema = self.load(name)
        yield from _fields(args, schema.params, schema, (), 0)


def _fields(obj, fields, schema, path, depth):
    if not isinstance(obj, dict) or depth > 4:
        return
    for key, typ in fields.items():
        value = obj.get(key)
        plain_key = key.partition(":")[0]
        if not isinstance(value, str) or not value.strip() or is_game_title_key(plain_key):
            continue
        normalized = "".join(_words(plain_key))
        relevant = normalized in _DISPLAY_NAMES or _DISPLAY_PARAM.search(normalized) is not None
        loc = (*path, key)

        def set_field(text, obj=obj, key=key):
            obj[key] = text

        yield from _value(value, typ, relevant, schema, loc, depth, set_field)


def _value(value, typ, relevant, schema, path, depth, setter):
    if depth > 4:
        return
    struct = _STRUCT.fullmatch(typ)
    array = typ.endswith("[]")
    if not array and not struct and typ != "note":
        if relevant and typ in _TEXT_TYPES and isinstance(value, str) and _display_value(value):
            yield value, setter, path
        return
    if not struct and (not relevant or typ.removesuffix("[]") not in _TEXT_TYPES):
        return
    try:
        obj = json.loads(value)
    except (ValueError, RecursionError):
        if typ == "note" and relevant and _display_value(value):
            yield value, setter, path
        return
    if array and isinstance(obj, list):
        for index, entry in enumerate(obj):
            if not isinstance(entry, str):
                continue

            def set_entry(text, index=index):
                obj[index] = text
                setter(json.dumps(obj, ensure_ascii=False, separators=(",", ":")))

            yield from _value(entry, typ[:-2], relevant, schema, (*path, index), depth + 1, set_entry)
    elif struct and isinstance(obj, dict):
        for source, update, loc in _fields(obj, schema.structs.get(struct[1], {}), schema, path, depth + 1):
            def set_nested(text, update=update):
                update(text)
                setter(json.dumps(obj, ensure_ascii=False, separators=(",", ":")))

            yield source, set_nested, loc
    elif typ == "note" and isinstance(obj, str) and _display_value(obj):
        yield obj, lambda text: setter(json.dumps(text, ensure_ascii=False)), path
