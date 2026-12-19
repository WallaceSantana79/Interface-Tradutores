"""Opt-in editing of known display literals and a removable RGSS helper."""

from __future__ import annotations

import re
import zlib
from pathlib import Path

from .vxace_marshal import Reader, packed_length


_VOCAB = frozenset("""
ShopBuy ShopSell ShopCancel Possession ExpTotal ExpNext SaveMessage LoadMessage File
PartyName Emerge Preemptive Surprise EscapeStart EscapeFailure Victory Defeat ObtainExp ObtainGold
ObtainItem LevelUp ObtainSkill DoAttack DoGuard DoEscape DoWait UseItem CriticalToEnemy CriticalToActor
ActorDamage ActorRecovery ActorGain ActorLoss ActorDrain ActorNoDamage ActorNoHit ActorEvasion
EnemyDamage EnemyRecovery EnemyGain EnemyLoss EnemyDrain EnemyNoDamage EnemyNoHit EnemyEvasion
Evasion MagicEvasion MagicReflection CounterAttack Substitute BuffAdd DebuffAdd BuffRemove ActionFailure
""".split())
_LITERAL = r'''(?:"(?:[^"\\\r\n]|\\["\\])*"|'(?:[^'\\\r\n]|\\['\\])*')'''
_ASSIGN = re.compile(r"^[ \t]*(\w+)[ \t]*=[ \t]*(" + _LITERAL.rstrip() + r")[ \t]*(?:#.*)?$")
_XP_TITLE = re.compile(
    r"(?m)^([ \t]*s1[ \t]*=[ \t]*" + _LITERAL.rstrip() + r"[ \t]*(?:#.*)?\r?\n)"
    r"([ \t]*s2[ \t]*=[ \t]*" + _LITERAL.rstrip() + r"[ \t]*(?:#.*)?\r?\n)"
    r"([ \t]*s3[ \t]*=[ \t]*" + _LITERAL.rstrip() + r"[ \t]*(?:#.*)?\r?\n)"
    r"[ \t]*@command_window[ \t]*=[ \t]*Window_Command\.new\(\s*\d+\s*,\s*\[\s*s1\s*,\s*s2\s*,\s*s3\s*\]\s*\)"
)
_OVERLAY_START = "# BEGIN InterfaceTradutores RGSS overlay\n"
_OVERLAY_END = "# END InterfaceTradutores RGSS overlay\n"
_LIMIT = 4 * 1024 * 1024


def _sections(raw: bytes):
    root = Reader(raw).parse()
    if root.kind != b"[":
        raise ValueError("O arquivo de scripts não contém uma lista RGSS.")
    result = {}
    for row in root.data:
        if row.kind != b"[" or len(row.data) != 3:
            raise ValueError("Seção de script RGSS inválida.")
        _, title, payload = row.data
        if title.kind != b'"' or payload.kind != b'"' or payload.links:
            continue
        try:
            name = title.data.decode("utf-8")
        except UnicodeError:
            continue
        result.setdefault(name, []).append(payload)
    return result


def _decompress(value):
    if len(value.data) > _LIMIT:
        raise ValueError("Seção de script grande demais.")
    try:
        stream = zlib.decompressobj()
        source = stream.decompress(value.data, _LIMIT + 1)
        if len(source) > _LIMIT or not stream.eof or stream.unused_data:
            raise ValueError("Compressão RGSS não reconhecida.")
        return source.decode("utf-8")
    except (zlib.error, UnicodeError) as exc:
        raise ValueError("Seção não é um script UTF-8 compatível.") from exc


def _decode(literal: str) -> str:
    return re.sub(r"\\(.)", r"\1", literal[1:-1])


def _encode(text: str, quote: str) -> str:
    escaped = text.replace("\\", "\\\\").replace(quote, "\\" + quote)
    if quote == '"':
        escaped = escaped.replace("#{", r"\#{").replace("#$", r"\#$").replace("#@", r"\#@")
    return quote + escaped + quote


def _plain(literal: str) -> bool:
    return not re.search(r"#(?:\{|\$|@)", literal) and bool(_decode(literal).strip())


def _vocab(source: str):
    active = False
    offset = 0
    names = set()
    for line in source.splitlines(keepends=True):
        trimmed = line.strip()
        if not active and trimmed == "module Vocab":
            active = True
        elif not trimmed or trimmed.startswith("#"):
            pass
        elif active:
            match = _ASSIGN.fullmatch(line.rstrip("\r\n"))
            if not match:
                break
            key, literal = match.groups()
            if _plain(literal) and key in _VOCAB and key not in names:
                names.add(key)
                yield key, offset + match.start(2), offset + match.end(2), literal
        else:
            break
        offset += len(line)


def _title(source: str):
    matches = list(_XP_TITLE.finditer(source))
    if len(matches) != 1:
        return
    match = matches[0]
    head = source[:match.start()]
    if not re.search(r"(?m)^class Scene_Title\s*(?:<[^\r\n]+)?\s*$", head):
        return
    for group in range(1, 4):
        line = _ASSIGN.fullmatch(match[group].rstrip("\r\n"))
        key, literal = line.groups()
        if _plain(literal):
            yield key, match.start(group) + line.start(2), match.start(group) + line.end(2), literal


def edit_targets(raw: bytes, *, xp: bool):
    changes = {}
    targets = []
    sections = _sections(raw)
    included, skipped = [], []
    for name in ("Vocab", "Scene_Title") if xp else ("Vocab",):
        found = sections.get(name, ())
        if len(found) != 1:
            continue
        value = found[0]
        try:
            source = _decompress(value)
        except ValueError:
            continue
        rows = list((_vocab if name == "Vocab" else _title)(source))
        if not rows:
            continue
        included.append(name)
        edits = []
        changes[name] = (value, source, edits)
        for key, begin, end, literal in rows:
            def apply(text, edits=edits, begin=begin, end=end, quote=literal[0]):
                if re.search(r"#(?:\{|\$|@)", text):
                    raise ValueError("Interpolação Ruby não é permitida em rótulos.")
                if any(ord(c) < 32 for c in text):
                    raise ValueError("O rótulo Ruby precisa ficar em uma linha.")
                edits.append((begin, end, _encode(text, quote)))

            targets.append((name, key, _decode(literal), apply))
    skipped = [name for name in sections if name and name not in included and name != "Main"]
    return changes, targets, included, skipped


def _replace(raw, changes):
    edits = []
    for value, source in changes:
        if value.span is None or value.links:
            raise ValueError("A seção do script é compartilhada e não pode ser alterada.")
        packed = zlib.compress(source.encode("utf-8"))
        begin, end = value.span
        edits.append((begin, end, packed_length(len(packed)) + packed))
    parts, offset = [], 0
    for begin, end, payload in sorted(edits):
        parts.extend((raw[offset:begin], payload))
        offset = end
    result = b"".join(parts) + raw[offset:]
    Reader(result).parse()
    return result


def serialize(raw, changes):
    sources = []
    for value, source, edits in changes.values():
        if not edits:
            continue
        for begin, end, replacement in sorted(edits, reverse=True):
            source = source[:begin] + replacement + source[end:]
        sources.append((value, source))
    return _replace(raw, sources)


def _overlay(version):
    method = {"XP": "refresh", "VX": "new_page", "VX Ace": "reset_font_settings"}[version]
    return _OVERLAY_START + """if defined?(Window_Message) && defined?(Window_Base) &&
    Window_Message.method_defined?(:METHOD) &&
    !Window_Message.method_defined?(:itrgss_update)
  class Window_Message
    alias itrgss_update update
    alias itrgss_dispose dispose
    alias itrgss_font_hook METHOD

    def METHOD(*args)
      itrgss_apply_font if XP_STYLE
      result = itrgss_font_hook(*args)
      itrgss_apply_font unless XP_STYLE
      result
    end

    def itrgss_apply_font
      if self.contents && !self.contents.disposed? && @itrgss_font
        self.contents.font.size = @itrgss_font
      end
    end

    def update
      itrgss_update
      if Input.trigger?(Input::F6)
        if @itrgss_panel
          @itrgss_panel.dispose
          @itrgss_panel = nil
        else
          @itrgss_panel = Window_Base.new(0, 0, 320, 64)
          @itrgss_panel.contents = Bitmap.new(288, 32) if !@itrgss_panel.contents
          @itrgss_panel.z = 9999
          itrgss_draw_panel
        end
      end
      if @itrgss_panel && Input.trigger?(Input::F7)
        @itrgss_font = {nil => 18, 18 => 20, 20 => 22, 22 => nil}[@itrgss_font]
        if @itrgss_font
          itrgss_apply_font
        elsif self.contents && !self.contents.disposed?
          self.contents.font.size = Font.default_size
        end
        itrgss_draw_panel
      end
    end

    def itrgss_draw_panel
      @itrgss_panel.contents.clear
      @itrgss_panel.contents.font.size = 16
      @itrgss_panel.contents.draw_text(0, 0, 288, 24, "F6: fechar | F7: fonte " +
        (@itrgss_font || "padrao").to_s)
    end

    def dispose
      @itrgss_panel.dispose if @itrgss_panel && !@itrgss_panel.disposed?
      itrgss_dispose
    end
  end
end
""".replace("METHOD", method).replace("XP_STYLE", "true" if version == "XP" else "false") + _OVERLAY_END


def update_overlay(raw: bytes, version: str, *, enable: bool) -> bytes:
    main = _sections(raw).get("Main", ())
    if len(main) != 1:
        raise ValueError("Não foi possível identificar uma seção Main única.")
    source = _decompress(main[0])
    managed = _overlay(version)
    # Ruby honors a magic encoding comment only on the first or second line.
    prefix = re.match(r"(?:\ufeff)?(?:\#![^\n]*\n)?(?:[ \t]*#[^\n]*(?:coding|encoding)[:=][^\n]*\n)?", source)[0]
    body = source[len(prefix):]
    if body.startswith(managed):
        return raw if enable else _replace(raw, [(main[0], prefix + body[len(managed):])])
    if _OVERLAY_START.strip() in source or _OVERLAY_END.strip() in source:
        raise ValueError("O overlay existente foi modificado e será preservado.")
    return _replace(raw, [(main[0], prefix + managed + body)]) if enable else raw
