"""Read Ruby Marshal 4.8 as data, keeping offsets for lossless string updates."""

from __future__ import annotations

from dataclasses import dataclass, field


@dataclass(eq=False)
class Value:
    kind: bytes
    data: object = None
    name: str = ""
    attrs: dict[str, Value] = field(default_factory=dict)
    span: tuple[int, int] | None = None
    encoding: str = ""
    encoding_flag: int | None = None
    links: int = 0

    def text(self, *, legacy_utf8: bool = False) -> str | None:
        if self.kind != b'"' or self.links or self.encoding not in ("", "ascii", "utf8"):
            return None
        try:
            return self.data.decode("utf-8" if self.encoding == "utf8" or (legacy_utf8 and not self.encoding) else "ascii")
        except UnicodeError:
            return None


def packed_length(size: int) -> bytes:
    if size == 0:
        return b"\x00"
    if size < 123:
        return bytes([size + 5])
    width = (size.bit_length() + 7) // 8
    return bytes([width]) + size.to_bytes(width, "little")


class Reader:
    def __init__(self, raw: bytes):
        self.raw = raw
        self.pos = 0
        self.nodes = 0
        self.symbols: list[str] = []
        self.objects: list[Value] = []

    def take(self, count: int) -> bytes:
        if count < 0 or self.pos + count > len(self.raw):
            raise ValueError("Arquivo Marshal truncado.")
        start = self.pos
        self.pos += count
        return self.raw[start:self.pos]

    def integer(self) -> int:
        n = int.from_bytes(self.take(1), signed=True)
        if -4 <= n <= 4:
            value = int.from_bytes(self.take(abs(n)), "little")
            return value - (1 << (-n * 8)) if n < 0 else value
        return n - 5 if n > 0 else n + 5

    def count(self) -> int:
        count = self.integer()
        if not 0 <= count <= len(self.raw) - self.pos:
            raise ValueError("Quantidade inválida em Ruby Marshal.")
        return count

    def symbol(self) -> str:
        tag = self.take(1)
        if tag == b":":
            value = self.take(self.count()).decode("utf-8", errors="surrogateescape")
            self.symbols.append(value)
            return value
        if tag == b";":
            index = self.integer()
            if 0 <= index < len(self.symbols):
                return self.symbols[index]
        raise ValueError("Símbolo Ruby Marshal inválido.")

    def read(self, depth: int = 0) -> Value:
        self.nodes += 1
        if depth > 120 or self.nodes > 1_000_000:
            raise ValueError("Estrutura Ruby Marshal grande ou profunda demais.")
        start = self.pos
        tag = self.take(1)
        if tag in (b":", b";"):
            self.pos = start
            return Value(tag, self.symbol())
        if tag in (b"0", b"T", b"F"):
            return Value(tag, {b"0": None, b"T": True, b"F": False}[tag])
        if tag == b"i":
            return Value(tag, self.integer())
        if tag == b"@":
            index = self.integer()
            if not 0 <= index < len(self.objects):
                raise ValueError("Referência Ruby Marshal inválida.")
            value = self.objects[index]
            value.links += 1
            return value
        if tag == b"I":
            value = self.read(depth + 1)
            for _ in range(self.count()):
                name = self.symbol()
                flag_pos = self.pos
                attr = self.read(depth + 1)
                if value.kind == b'"':
                    if name == "E" and attr.kind in (b"T", b"F"):
                        value.encoding = "utf8" if attr.data else "ascii"
                        value.encoding_flag = flag_pos
                    elif name == "encoding":
                        value.encoding = "other"
            return value
        value = Value(tag)
        if tag not in (b'"', b"[", b"{", b"}", b"o", b"S", b"u", b"U", b"f", b"l", b"c", b"m", b"M", b"/"):
            raise ValueError(f"Tipo Ruby Marshal não suportado: {tag!r}.")
        self.objects.append(value)
        if tag == b'"':
            begin = self.pos
            value.data = self.take(self.count())
            value.span = (begin, self.pos)
        elif tag == b"[":
            value.data = [self.read(depth + 1) for _ in range(self.count())]
        elif tag in (b"{", b"}"):
            value.data = [(self.read(depth + 1), self.read(depth + 1)) for _ in range(self.count())]
            if tag == b"}":
                self.read(depth + 1)
        elif tag in (b"o", b"S"):
            value.name = self.symbol()
            for _ in range(self.count()):
                key = self.symbol()
                value.attrs[key] = self.read(depth + 1)
        elif tag in (b"u", b"U"):
            value.name = self.symbol()
            value.data = self.take(self.count()) if tag == b"u" else self.read(depth + 1)
        elif tag == b"l":
            self.take(1)
            self.take(self.count() * 2)
        else:
            self.take(self.count())
            if tag == b"/":
                self.take(1)
        return value

    def parse(self) -> Value:
        if self.take(2) != b"\x04\x08":
            raise ValueError("Versão Ruby Marshal inesperada (esperada: 4.8).")
        result = self.read()
        if self.pos != len(self.raw):
            raise ValueError("O arquivo contém dados extras após o bloco Ruby Marshal.")
        return result


def replace_strings(raw: bytes, replacements: list[tuple[Value, str]], *, legacy_utf8: bool = False) -> bytes:
    edits: list[tuple[int, int, bytes]] = []
    for value, text in replacements:
        if value.span is None or value.text(legacy_utf8=legacy_utf8) is None:
            raise ValueError("A string não pode ser alterada com segurança.")
        if value.encoding != "utf8" and not text.isascii() and not (legacy_utf8 and not value.encoding):
            if value.encoding_flag is None:
                raise ValueError("O texto usa codificação sem identificação; use caracteres ASCII nesta linha.")
            edits.append((value.encoding_flag, value.encoding_flag + 1, b"T"))
        begin, end = value.span
        data = text.encode("utf-8")
        edits.append((begin, end, packed_length(len(data)) + data))
    parts = []
    previous = 0
    for begin, end, data in sorted(edits):
        if begin < previous:
            raise ValueError("Alterações sobrepostas em Ruby Marshal.")
        parts.extend((raw[previous:begin], data))
        previous = end
    parts.append(raw[previous:])
    return b"".join(parts)
