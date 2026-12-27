from __future__ import annotations

import hashlib
import io
import json
import os
import re
import shutil
import struct
import tempfile
from dataclasses import dataclass
from pathlib import Path

from . import godot_memory
from .models import JobResult

TRANSLATIONS_FILENAME = "godot_translations.txt"
PLAN_FILENAME = "godot_export_plan.json"
REVIEW_FILENAME = "godot_review.txt"
EXPORT_REPORT = "godot_export_report.json"
IMPORT_REPORT = "godot_import_report.json"
_HEADER = struct.Struct('<4s5I2Q')
_ENTRY = struct.Struct('<QQ16sI')
_BLOCK = re.compile(r'^=== (ARQUIVO_\d+) ===$', re.M)
_FORMAT = re.compile(r'%[-+0#]*\d*(?:\.\d+)?[sdifxXo%c]|\{[^{}\r\n]+\}|\[/?[a-zA-Z][^\]\r\n]*\]')
_MAX_PACK = 256 * 1024 * 1024
_MAX_SCRIPT = 8 * 1024 * 1024
_MENU = ("New Game", "Continue", "Load Game", "Settings", "Exit")
_CONTINUE = "Click / Enter to continue   \u25b8"
_COLLECTOR_011 = '03d3789d1dbeb3a3258688f9b70300952aa7d6e7fb31ef3c6c0fbea9d201513c'
# Only audited display literals in this exact package; never select by English-like spelling.
_COLLECTOR_TEXT = {
    'menu.gdc': (*range(10, 21), 89, 91, 131, 134, 137, 140, 143, 146, 150, 152, 154, 160, 164, 172, 183,
                 190, 191, 192, 204, 205, 212, 214, 242, 244, 245, 247, 248, 249, 250, 253),
    'contact.gdc': (*range(4, 12), 122, 124, 138, 139),
    'controls.gdc': (*range(15, 30), 46, 47, 71, 73, 74, 75, 81, 85, 89, 94, 95, 96, 97, 100, 102),
    'kitney.gdc': (*range(0, 36, 2), 294, 297, 304, 307, 311, 314, 317, 319, 328, 331, 336, 344, 378, 380),
    'story.gdc': (2, *range(5, 92, 2), 94, 96, 98, 100, 102, 104, 106, 108),
    'upgrades.gdc': (*range(5, 10), 55, 57, 59, 60, 61),
    'school_story.gdc': (*range(57, 75),),
}
_COLLECTOR_MORE_TEXT = {
    'intermission.gdc': (29, 30, 31, 32, 33, 34, 94, 99, 132, 140, 145, 156, 161, 168, 170, 186),
    'inn.gdc': (19, 23, 25, 27, *range(30, 34), *range(35, 48), 50, 53, 55, 57, 60, 71, 72, 73, 78,
                *range(80, 88), 89, 92, 93, 94, 95, 115, 205, 215, 229, 232, 234, 243, 245, 247,
                257, 261, 262, 263, 264, *range(268, 272), *range(273, 287), *range(288, 292), 300, 303, 307),
    'estate.gdc': (150, 194, 196, 198, 200, 202, 244, *range(245, 270, 2), 279, 284, 286, 290, 300, 330, 332, 337, 367),
    'prison.gdc': (40, 41, 42, 44, 45, 46, 121, *range(130, 140), 163, 165, 239, 242, 250, 260, 290),
    'school.gdc': (145, 146, 174, 180, 181, 183, 184, 186, 187, 189, 190, 191, 194, 201, 203, 204, 205, 207,
                   220, 221, 223, 228, 229, 234, 242, 249, 258, *range(261, 270), 285, 336, 343, 346,
                   347, 351, 354, 355, 358, 371, 386, 397, 398),
    'basement.gdc': (66, 67, 80, 81, 83, 84, 92, 94, 132, 133, *range(135, 139), *range(140, 144),
                     191, 192, 197, 219, 222, 223, 232),
}
_COLLECTOR_QUEST_TEXT = {
    'prison_story.gdc': (1, *range(3, 7), *range(8, 65)),
    'prison_events.gdc': tuple(range(10)),
    'janitor_story.gdc': (1, *range(3, 7), 9, 11, 12, 13, 15, 16, 17, 18, 19, 21, 22),
    'janitor.gdc': (29, 36, 85, 88, 100, 103, 104),
    'favor_story.gdc': (1, *range(3, 31), 32, 33),
    'favor.gdc': (19, 20, 21, 22, 78, 82, 83, 84, 93, 97, 110, 113, 148, 151, 154, 155, 156, 158, 166, 167),
    'valerie.gdc': (*range(1, 6), *range(7, 12), *range(13, 17), *range(18, 22), *range(23, 28),
                    *range(29, 33), *range(34, 38), *range(39, 43), *range(44, 48), *range(49, 53), 54, 55),
    'basement.gdc': (55, 56, 57, 58, 68, 90, 104, 105, 131, 134, 139, 188, 193, 194, 195, 196, 199, 229, 248),
    'struggle.gdc': (41,),
}
_DIALOGUE_TABLES = {
    'school_story.gdc': {'ARRIVAL', 'FINAL', 'CARDS'},
    'janitor_story.gdc': {'LOSS'},
    'favor_story.gdc': {'LOSS'},
}
_DISPLAY_TERMS = {
    ('intermission.gdc', 29, 'Easy'): 'Fácil',
    ('intermission.gdc', 30, 'Normal'): 'Normal',
    ('intermission.gdc', 31, 'Nightmare'): 'Pesadelo',
    ('intermission.gdc', 94, 'Back'): 'Voltar',
    ('intermission.gdc', 99, 'Difficulty'): 'Dificuldade',
    ('intermission.gdc', 168, 'DIFFICULTY'): 'DIFICULDADE',
    ('inn.gdc', 33, 'Back'): 'Voltar',
    ('inn.gdc', 229, 'Difficulty'): 'Dificuldade',
    ('menu.gdc', 20, 'Back'): 'Voltar',
    ('controls.gdc', 95, 'Back'): 'Voltar',
}


def find_pack(project: Path) -> Path:
    candidates = [p for p in project.glob('*.pck') if p.is_file() and not p.is_symlink()
                  and p.with_suffix('.exe').is_file() and not p.with_suffix('.exe').is_symlink()]
    if len(candidates) != 1:
        raise ValueError('Selecione uma pasta com um par .exe/.pck Godot de mesmo nome.')
    return candidates[0]


def describe(project: Path) -> str:
    pack = find_pack(project)
    with pack.open('rb') as stream:
        data = stream.read(_HEADER.size)
    if len(data) != _HEADER.size:
        raise ValueError('Cabeçalho PCK incompleto.')
    magic, version, major, minor, patch, flags, _, _ = _HEADER.unpack(data)
    if magic != b'GDPC':
        raise ValueError('O arquivo .pck não é um pacote Godot reconhecido.')
    if version != 4 or flags != 2:
        raise ValueError('O piloto suporta somente PCK separado no formato 4, sem criptografia ou patches.')
    return f'{major}.{minor}.{patch}'


def _digest(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _checksum(data: bytes) -> bytes:
    return hashlib.md5(data, usedforsecurity=False).digest()


def _read_pack(path: Path):
    with path.open('rb') as stream:
        raw = stream.read(_MAX_PACK + 1)
    if not _HEADER.size <= len(raw) <= _MAX_PACK:
        raise ValueError('Tamanho de pacote fora do limite do piloto Godot.')
    magic, fmt, major, _, _, flags, base, pos = _HEADER.unpack_from(raw)
    if (magic, fmt, major, flags) != (b'GDPC', 4, 4, 2) or not _HEADER.size <= base <= pos <= len(raw) - 4:
        raise ValueError('PCK incompatível com o piloto Godot.')
    header = raw[:base]
    data_end = pos
    count, = struct.unpack_from('<I', raw, pos)
    pos += 4
    files = {}
    for _ in range(count):
        length, = struct.unpack_from('<I', raw, pos)
        pos += 4
        if not 0 < length <= 4096 or pos + length + _ENTRY.size > len(raw):
            raise ValueError('Diretório do PCK inválido.')
        name = raw[pos:pos + length].rstrip(b'\0').decode('utf-8')
        pos += length
        offset, size, digest, member_flags = _ENTRY.unpack_from(raw, pos)
        pos += _ENTRY.size
        start = base + offset
        if member_flags or name in files or not base <= start <= start + size <= data_end:
            raise ValueError('O PCK contém um recurso protegido ou fora do formato suportado.')
        payload = raw[start:start + size]
        if _checksum(payload) != digest:
            raise ValueError('A verificação de integridade do PCK falhou.')
        files[name] = payload
    return header, files, _digest(raw)


def _write_pack(path: Path, header: bytes, files: dict[str, bytes]):
    directory = bytearray(struct.pack('<I', len(files)))
    with path.open('wb') as stream:
        stream.write(header)
        for name, data in files.items():
            encoded = name.encode('utf-8')
            encoded += b'\0' * (-len(encoded) % 4)
            directory += struct.pack('<I', len(encoded)) + encoded
            directory += _ENTRY.pack(stream.tell() - len(header), len(data), _checksum(data), 0)
            stream.write(data)
            stream.write(b'\0' * (-stream.tell() % 16))
        pos = stream.tell()
        stream.write(directory)
        stream.seek(32)
        stream.write(struct.pack('<Q', pos))


@dataclass(frozen=True)
class Script:
    data: bytes
    strings: dict[int, tuple[int, int, str]]
    english: list[tuple[int, int]]
    lines: dict[int, int]
    identifiers: list[str]
    tokens: list[tuple[int, int, int]]

    @classmethod
    def read(cls, raw: bytes):
        magic, version, size = struct.unpack_from('<4sII', raw)
        if (magic, version) != (b'GDSC', 101) or max(size, len(raw)) > _MAX_SCRIPT:
            raise ValueError('Script compilado fora do formato testado (GDScript 101).')
        if size:
            from compression import zstd

            with zstd.ZstdFile(io.BytesIO(raw[12:]), 'rb') as stream:
                data = stream.read(size + 1)
            if len(data) != size:
                raise ValueError('Tamanho do script descompactado incompatível.')
        else:
            data = raw[12:]
        ni, nc, nl, nt = struct.unpack_from('<4I', data)
        if max(ni, nc, nl, nt) > len(data):
            raise ValueError('Contagem de tokens do script inválida.')
        pos = 16
        ids = []
        for _ in range(ni):
            length, = struct.unpack_from('<I', data, pos)
            pos += 4
            end = pos + 4 * length
            ids.append(bytes(b ^ 0xb6 for b in data[pos:end]).decode('utf-32-le'))
            pos = end
        strings = {}
        for index in range(nc):
            start = pos
            kind, = struct.unpack_from('<I', data, pos)
            pos += 4
            if kind == 0:
                continue
            if kind == 1:
                pos += 4
            elif kind & 0xff in (2, 3):
                pos += 8 if kind & 65536 else 4
            elif kind in (4, 21, 22):
                length, = struct.unpack_from('<I', data, pos)
                pos += 4
                end = pos + ((length + 3) & ~3)
                if kind == 4:
                    strings[index] = (start, end, data[pos:pos + length].decode('utf-8'))
                pos = end
            else:
                raise ValueError(f'Tipo de constante Godot não suportado: {kind}.')
        pos += 16 * nl
        tokens = []
        for _ in range(nt):
            width = 4 if data[pos] & 128 else 1
            value = int.from_bytes(data[pos:pos + width], 'little')
            line, = struct.unpack_from('<I', data, pos + width)
            tokens.append((value & 127, value >> 8, line))
            pos += width + 4
        if pos != len(data):
            raise ValueError('Estrutura do script compilado inválida.')
        english = []
        for i in range(len(tokens) - 3):
            if (tokens[i][0] != 57 or tokens[i + 1][0] != 2 or ids[tokens[i + 1][1]] != 'EN'
                    or [t[0] for t in tokens[i + 2:i + 4]] != [28, 73]):
                continue
            j = i + 4
            selected = []
            while j < len(tokens) and tokens[j][0] == 3 and tokens[j][1] in strings:
                selected.append((tokens[j][1], tokens[j][2]))
                j += 1
                if j == len(tokens) or tokens[j][0] != 79:
                    break
                j += 1
            if j < len(tokens) and tokens[j][0] == 74 and not english:
                english = selected
            else:
                raise ValueError('Tabela EN ambígua ou não suportada.')
        lines = {}
        for kind, index, line in tokens:
            if kind == 3 and index in strings:
                lines.setdefault(index, line)
        return cls(data, strings, english, lines, ids, tokens)

    def replace(self, translations: dict[int, str]) -> bytes:
        data = bytearray(self.data)
        for index in sorted(translations, key=lambda i: self.strings[i][0], reverse=True):
            start, end, _ = self.strings[index]
            value = translations[index].encode('utf-8')
            data[start:end] = struct.pack('<II', 4, len(value)) + value + b'\0' * (-len(value) % 4)
        return struct.pack('<4sII', b'GDSC', 101, 0) + data


def _text_entry(value: str, *, protect_layout=False, protect_edges=False):
    tokens = []

    def protect(match):
        tokens.append(match[0])
        return f'[PLACEHOLDER_{len(tokens) - 1}]'

    pattern = r'\r\n|[\r\n\t]|' + _FORMAT.pattern
    if protect_layout:
        pattern += r'|\|'
    if protect_edges:
        pattern += r'|\A +| +\Z'
    protected = re.sub(pattern, protect, value)
    return {'source': value, 'protected': protected, 'tokens': tokens}


def _display_literal(value: str, *, collector=False) -> bool:
    text = value.strip()
    return (bool(re.search(r'[^\W\d_]', _FORMAT.sub('', text)))
            and not re.search(r'(?i)(?:res|user|https?)://|[\\/]|^\w+\.(?:gd|png|cfg|sav|tscn)$', text)
            and not re.fullmatch(r'[A-Za-z]', text)
            and not (collector and ('the collector' in text.casefold() or text in {'Simon', 'ROXANNE', '●  Valerie'}))
            and not re.fullmatch(r'[A-Z][A-Z0-9]*_[A-Z0-9_]+', text))


def _structured_slots(script: Script, name: str, *, collector=False):
    tokens = script.tokens
    identifiers = script.identifiers
    uses = {}
    safe = {}

    def ident(token):
        return identifiers[token[1]] if token[0] in (1, 2) and token[1] < len(identifiers) else ''

    def mark(i, context):
        kind, index, _ = tokens[i]
        if kind == 3 and index in script.strings:
            safe[i] = context

    for i, (kind, index, _) in enumerate(tokens):
        if kind == 3 and index in script.strings:
            uses.setdefault(index, []).append(i)
        if (collector and name == 'dialogue_skip.gdc' and kind == 28 and i > 0 and i + 1 < len(tokens)
                and ident(tokens[i - 1]) == 'text'):
            mark(i + 1, 'display')
        if kind != 77 or not 0 < i < len(tokens) - 2:
            continue
        method = ident(tokens[i - 1])
        if collector and method in {'txt', 'label', 'centered', 'say_msg'} and tokens[i + 2][0] in (79, 78):
            mark(i + 1, 'display')
        elif collector and method == 'local' and tokens[i + 2][0] == 79:
            mark(i + 1, 'display')

    if collector:
        for i in range(len(tokens) - 4):
            if (tokens[i][0] != 57 or ident(tokens[i + 1]) not in _DIALOGUE_TABLES.get(name, ())
                    or tokens[i + 2][0] != 28):
                continue
            # Arrays nested in a dialogue table: use the second field of a pair,
            # never the speaker or the dictionary key. A flat LOSS array is all text.
            flat = name == 'favor_story.gdc' and ident(tokens[i + 1]) == 'LOSS'
            depth = 0
            for j in range(i + 3, len(tokens)):
                kind = tokens[j][0]
                if kind in (73, 75):
                    depth += 1
                elif kind in (74, 76):
                    depth -= 1
                    if depth <= 0:
                        break
                elif flat and depth == 1 and kind == 3:
                    mark(j, 'dialogue')
                elif (not flat and depth >= 2 and kind == 3 and j >= i + 6
                      and [token[0] for token in tokens[j - 3:j]] == [73, 3, 79]
                      and tokens[j + 1][0] == 74):
                    mark(j, 'dialogue')
                elif (name == 'school_story.gdc' and depth == 2 and kind == 3 and j >= i + 8
                      and [token[0] for token in tokens[j - 5:j]] == [73, 3, 79, 3, 79]
                      and tokens[j + 1][0] == 74):
                    mark(j, 'dialogue')

    result = []
    for index, occurrences in uses.items():
        if not all(i in safe for i in occurrences):
            continue
        if _display_literal(script.strings[index][2], collector=collector):
            context = 'dialogue' if all(safe[i] == 'dialogue' for i in occurrences) else 'display'
            result.append((index, script.lines[index], context))
    return result


def _collect(files, digest=None, *, profile=5):
    groups = {}
    for name in ('menu.gdc', 'intro.gdc'):
        if name not in files:
            raise ValueError('Este piloto exige um menu e prólogo com o formato testado no The Collector.')
        script = Script.read(files[name])
        values = [script.strings[index][2] for index, _ in script.english]
        if (name == 'menu.gdc' and tuple(values) != _MENU) or (name == 'intro.gdc' and len(values) != 6):
            raise ValueError(f'Tabela inglesa fora do perfil testado: {name}.')
        selected = list(script.english)
        if name == 'intro.gdc':
            selected.extend((index, None) for index, (_, _, value) in script.strings.items() if value == _CONTINUE)
        groups[name] = [{'index': index, 'line': line, **_text_entry(script.strings[index][2])} for index, line in selected]
    if digest == _COLLECTOR_011:
        profile_resources = _COLLECTOR_TEXT | (_COLLECTOR_MORE_TEXT if profile >= 3 else {})
        for name, indices in profile_resources.items():
            script = Script.read(files[name])
            groups.setdefault(name, []).extend(
                {'index': index, 'line': script.lines[index], **_text_entry(script.strings[index][2], protect_layout=name == 'estate.gdc')}
                for index in indices
            )
        if profile >= 4:
            for name, indices in _COLLECTOR_QUEST_TEXT.items():
                script = Script.read(files[name])
                groups.setdefault(name, []).extend(
                    {'index': index, 'line': script.lines[index], **_text_entry(script.strings[index][2], protect_layout=True)}
                    for index in indices
                )
    if profile >= 5 and digest == _COLLECTOR_011:
        for name, raw in files.items():
            if not name.endswith('.gdc'):
                continue
            try:
                script = Script.read(raw)
            except (ValueError, IndexError, struct.error):
                continue
            known = {row['index'] for row in groups.get(name, ())}
            for index, line, context in _structured_slots(script, name, collector=digest == _COLLECTOR_011):
                if index not in known:
                    groups.setdefault(name, []).append({
                        'index': index, 'line': line, 'context': context,
                        **_text_entry(script.strings[index][2], protect_layout=True, protect_edges=True),
                    })
    return groups


def _save_json(path: Path, value):
    path.write_text(json.dumps(value, ensure_ascii=False, indent=2), encoding='utf-8')


def pending_indices(file):
    reused = file.get('reused', {})
    return [i for i in range(len(file['rows'])) if str(i) not in reused]


def _export_text(plan):
    return render_translation({key: [file['rows'][i]['protected'] for i in pending_indices(file)]
                               for key, file in plan['files'].items()})


def _export_report(plan, files):
    resources = {file['path']: file for file in plan['files'].values()}
    rows = []
    for name, file in resources.items():
        reused = len(file.get('reused', {}))
        rows.append({'path': name, 'total': len(file['rows']), 'reused': reused, 'new': len(file['rows']) - reused,
                     'structural': sum('context' in row for row in file['rows'])})
    return {**{key: sum(row[key] for row in rows) for key in ('total', 'reused', 'new')},
            'files': rows, 'untouched_scripts': sorted(name for name in files if name.endswith('.gdc') and name not in resources),
            'unsupported_assets': {ext: sum(name.endswith(ext) for name in files)
                                   for ext in ('.scn', '.tscn', '.ctex', '.png', '.translation', '.po', '.csv')},
            'project': plan['project'], 'digest': plan['digest']}


def exportar_godot(project: Path, workspace: Path, *, use_translation_memory=True) -> JobResult:
    try:
        pack = find_pack(project)
        _, files, digest = _read_pack(pack)
        groups = _collect(files, digest)
        plan = {'project': str(project.resolve()), 'pack': pack.name, 'digest': digest, 'profile': 5,
                'files': {f'ARQUIVO_{i:03d}': {'path': name, 'rows': rows} for i, (name, rows) in enumerate(groups.items())}}
        warnings = []
        path = godot_memory.memory_path(project, pack) if use_translation_memory else None
        plan['use_translation_memory'] = bool(path)
        if path:
            try:
                memory = godot_memory.load(path)
            except (OSError, ValueError, RecursionError):
                memory = {}
                plan['use_translation_memory'] = False
                warnings.append('A memória Godot não pôde ser lida. Exporte sem reaproveitar ou confira a memória no gerenciador.')
            for file in plan['files'].values():
                reused = {}
                for i, row in enumerate(file['rows']):
                    value = godot_memory.match(memory, file['path'], row)
                    if value is None:
                        continue
                    try:
                        validate_row(row, value)
                    except ValueError:
                        continue
                    reused[str(i)] = value
                if reused:
                    file['reused'] = reused
        elif use_translation_memory:
            warnings.append('Memória desativada para este pacote: o nome do executável não identifica o jogo.')
        workspace.mkdir(parents=True, exist_ok=True)
        txt = workspace / TRANSLATIONS_FILENAME
        txt.write_text(_export_text(plan), encoding='utf-8-sig')
        _save_json(workspace / PLAN_FILENAME, plan)
        report = _export_report(plan, files)
        _save_json(workspace / EXPORT_REPORT, report)
        return JobResult(True, f'Godot experimental: {report["total"]} textos reconhecidos em {len(groups)} recursos.',
                         warnings=warnings, generated_files=[str(txt)], report=report)
    except (OSError, ValueError, struct.error, IndexError) as exc:
        return JobResult(False, f'Não foi possível exportar Godot: {exc}')


def read_plan(project: Path, workspace: Path):
    plan = json.loads((workspace / PLAN_FILENAME).read_bytes())
    if plan['project'] != str(project.resolve()):
        raise ValueError('A exportação Godot é de outro projeto.')
    return plan


def validate_row(row, translated: str) -> str:
    expected = [f'[PLACEHOLDER_{i}]' for i in range(len(row['tokens']))]
    code = re.compile(r'\[PLACEHOLDER_(\d+)\]')
    if (not translated.strip() or '=== ' in translated or any(ord(c) < 32 or c in '\x7f\x85\u2028\u2029' for c in translated)
            or [match[0] for match in code.finditer(translated)] != expected or _FORMAT.search(code.sub('', translated))):
        raise ValueError('Use uma linha não vazia e preserve todos os marcadores do original na mesma ordem.')
    return code.sub(lambda match: row['tokens'][int(match[1])], translated)


def _display_translation(plan, resource, row, value, automatic):
    key = (resource, row['index'], row['source'])
    if key == ('menu.gdc', 4, 'Exit') and value.strip().casefold() in {'saia', 'saia.', 'sair.'}:
        return 'Sair'
    if automatic and plan.get('digest') == _COLLECTOR_011:
        return _DISPLAY_TERMS.get(key, value)
    return value


def read_translation(plan, text, *, automatic=False, full=False):
    text = text.replace('\r\n', '\n').replace('\r', '\n')
    matches = list(_BLOCK.finditer(text))
    if not matches or text[:matches[0].start()].strip() or [m[1] for m in matches] != list(plan['files']):
        raise ValueError('Os blocos do TXT não correspondem à exportação Godot.')
    output = {}
    for index, match in enumerate(matches):
        end = matches[index + 1].start() if index + 1 < len(matches) else len(text)
        lines = [line for line in text[match.end():end].split('\n') if line.strip()]
        file = plan['files'][match[1]]
        indices = list(range(len(file['rows']))) if full else pending_indices(file)
        if len(lines) != len(indices):
            raise ValueError(f"{file['path']}: {len(lines)} linhas no TXT, {len(indices)} esperadas.")
        values = {int(i): value for i, value in file.get('reused', {}).items()}
        values.update((i, _display_translation(plan, file['path'], file['rows'][i], value, automatic))
                      for i, value in zip(indices, lines, strict=True))
        output[match[1]] = [values[i] for i in range(len(file['rows']))]
    return output


def read_translation_file(plan, txt: Path):
    return read_translation(plan, txt.read_text(encoding='utf-8-sig'), full=txt.name == REVIEW_FILENAME)


def pending_lines(plan, lines):
    return {key: [lines[key][i] for i in pending_indices(file)] for key, file in plan['files'].items()}


def memory_only(plan):
    return bool(plan['files']) and all(not pending_indices(file) for file in plan['files'].values())


def render_translation(lines):
    return ''.join(f'=== {key} ===\n' + '\n\n'.join(group) + '\n\n' for key, group in lines.items())


def save_review(workspace: Path, lines):
    with tempfile.NamedTemporaryFile(dir=workspace, delete=False) as stream:
        tmp = Path(stream.name)
    try:
        tmp.write_text(render_translation(lines), encoding='utf-8-sig')
        os.replace(tmp, workspace / REVIEW_FILENAME)
    finally:
        tmp.unlink(missing_ok=True)


def seed_memory_from_copy(project: Path, copy: Path) -> int:
    """Recover a previously applied translation, not a draft in the workspace."""
    plan = read_plan(project, copy)
    pack = find_pack(project)
    if plan['pack'] != pack.name or not (path := godot_memory.memory_path(project, pack)):
        raise ValueError('Não foi possível identificar a memória deste jogo.')
    _, files, digest = _read_pack(pack)
    profile = plan.get('profile', 1)
    if profile not in (1, 2, 3, 4, 5) or plan['digest'] != digest:
        raise ValueError('Selecione a versão original usada para gerar esta cópia.')
    expected = _collect(files, digest if profile >= 2 else None, profile=profile)
    if {file['path']: file['rows'] for file in plan['files'].values()} != expected:
        raise ValueError('A referência da cópia não corresponde ao pacote original.')
    lines = read_translation(plan, (copy / REVIEW_FILENAME).read_text(encoding='utf-8-sig'), full=True)
    applied = validate_translation(plan, lines)
    _, copied, _ = _read_pack(copy / pack.name)
    for name, values in applied.items():
        script = Script.read(copied[name])
        if any(script.strings[index][2] != text for index, text in values.items()):
            raise ValueError('A referência não corresponde aos textos aplicados na cópia.')
    for file in plan['files'].values():
        file.pop('reused', None)
    return godot_memory.update(path, plan, lines, title=pack.stem)


def validate_translation(plan, lines):
    return {file['path']: {row['index']: validate_row(row, value) for row, value in zip(file['rows'], lines[key], strict=True)}
            for key, file in plan['files'].items()}


def translated_root(project: Path, workspace: Path) -> Path:
    return workspace / 'copias' / f'{project.name}-{_digest(str(project.resolve()).encode())[:10]}'


def latest_copy(project: Path, workspace: Path) -> Path | None:
    root = translated_root(project, workspace)
    try:
        return max((p for p in root.glob('ptbr-*') if (p / PLAN_FILENAME).is_file()),
                   key=lambda p: p.stat().st_mtime_ns, default=None)
    except OSError:
        return None


def importar_godot(project: Path, workspace: Path, txt: Path) -> JobResult:
    try:
        plan = read_plan(project, workspace)
        lines = read_translation_file(plan, txt)
        translations = validate_translation(plan, lines)
        pack = find_pack(project)
        header, files, digest = _read_pack(pack)
        if plan['pack'] != pack.name or plan['digest'] != digest:
            raise ValueError('O pacote original mudou. Exporte novamente.')
        profile = plan.get('profile', 1)
        if profile not in (1, 2, 3, 4, 5):
            raise ValueError('Versão do plano Godot não suportada.')
        expected = _collect(files, digest if profile >= 2 else None, profile=profile)
        if {file['path']: file['rows'] for file in plan['files'].values()} != expected:
            raise ValueError('O plano não corresponde às entradas originais do pacote.')
        report_rows = [
            {'path': file['path'], 'applied': len(file['rows']),
             'reused': sum(lines[key][int(i)] == value for i, value in file.get('reused', {}).items()),
             'changed': sum(value != row['source'] for value, row in zip(translations[file['path']].values(), file['rows'], strict=True))}
            for key, file in plan['files'].items()
        ]
        report = {**{key: sum(row[key] for row in report_rows) for key in ('applied', 'reused', 'changed')},
                  'files': report_rows, 'warnings': []}
        for name, replacements in translations.items():
            files[name] = Script.read(files[name]).replace(replacements)
        root = translated_root(project, workspace)
        root.mkdir(parents=True, exist_ok=True)
        with tempfile.TemporaryDirectory(dir=root, prefix='staging-') as temporary:
            pending = Path(temporary) / 'copy'
            pending.mkdir()
            for name in ('README.txt', 'Licenses'):
                source = project / name
                if source.is_dir() and not source.is_symlink():
                    shutil.copytree(source, pending / name, symlinks=True)
                elif source.is_file() and not source.is_symlink():
                    shutil.copy2(source, pending / name)
            executable = pack.with_suffix('.exe')
            shutil.copy2(executable, pending / executable.name)
            _write_pack(pending / pack.name, header, files)
            if _read_pack(pending / pack.name)[1] != files:
                raise ValueError('A cópia do PCK não passou na verificação.')
            (pending / REVIEW_FILENAME).write_text(render_translation(lines), encoding='utf-8-sig')
            _save_json(pending / PLAN_FILENAME, plan)
            target = root / ('ptbr-' + Path(temporary).name.removeprefix('staging-'))
            report['copy'] = str(target)
            _save_json(pending / IMPORT_REPORT, report)
            pending.rename(target)
        if plan.get('use_translation_memory') and (path := godot_memory.memory_path(project, pack)):
            try:
                report['saved'] = godot_memory.update(path, plan, lines, title=pack.stem)
            except (OSError, ValueError, TypeError, AttributeError, RecursionError) as exc:
                report['warnings'].append(f'Cópia criada, mas a memória não pôde ser atualizada: {exc}')
        try:
            _save_json(target / IMPORT_REPORT, report)
        except OSError as exc:
            report['warnings'].append(f'Não foi possível atualizar o relatório: {exc}')
        return JobResult(True, f'Cópia Godot criada sem alterar o original:\n{target}',
                         warnings=report['warnings'], generated_files=[str(target / executable.name)], report=report)
    except (OSError, ValueError, KeyError, TypeError, struct.error, IndexError) as exc:
        return JobResult(False, f'Não foi possível importar Godot: {exc}')
