from dataclasses import dataclass, field
from pathlib import Path

from . import godot_core as core
from .renpy_editor import ReviewDocument, ReviewIssue, ReviewRow


@dataclass(frozen=True)
class GodotRow(ReviewRow):
    location: str = ''


@dataclass
class GodotDocument(ReviewDocument):
    plan: dict = field(default_factory=dict)
    lines: dict[str, list[str]] = field(default_factory=dict)
    entries: list[tuple[str, int]] = field(default_factory=list)
    archived: bool = False

    def warnings(self, drafts=None):
        drafts = drafts or {}
        return [issue for index, row in enumerate(self.rows)
                for issue in row_issues(row, index, drafts.get(index, row.translation))]


def validate_edit(row, text):
    core.validate_row({'tokens': row.placeholders}, text)


def row_issues(row, index, text):
    try:
        validate_edit(row, text)
    except ValueError as exc:
        reason = str(exc)
        return [ReviewIssue(row.file, reason, index, True, (row.file, index, reason, text))]
    return []


def load_txt(project: Path, workspace: Path, txt: Path, *, archived=False):
    plan = core.read_plan(project, workspace)
    txt = txt.resolve()
    data = txt.read_bytes()
    text = data.decode('utf-8-sig').replace('\r\n', '\n').replace('\r', '\n')
    full = txt.name == core.REVIEW_FILENAME
    lines = core.read_translation(plan, text, full=full)
    doc = GodotDocument(project, 'Godot · cópia arquivada' if archived else 'Godot', txt,
                        originals={txt: data}, plan=plan, lines=lines, archived=archived)
    blocks = list(core._BLOCK.finditer(text))
    for block_index, block in enumerate(blocks):
        key = block[1]
        file = plan['files'][key]
        name = file['path']
        doc.file_by_key[key] = name
        end = blocks[block_index + 1].start() if block_index + 1 < len(blocks) else len(text)
        line_start = text.count('\n', 0, block.end()) + 1
        positions = [n for n, line in enumerate(text[block.end():end].split('\n'), line_start) if line.strip()]
        pending = core.pending_indices(file)
        by_index = dict(zip(range(len(file['rows'])) if full else pending, positions, strict=True))
        for i, (entry, value) in enumerate(zip(file['rows'], lines[key], strict=True)):
            dialogue = (entry.get('context') == 'dialogue'
                        or name == 'intro.gdc' and i < 6 or name == 'contact.gdc' and i < 8
                        or name == 'kitney.gdc' and i < 18 or name in {
                            'story.gdc', 'prison_story.gdc', 'prison_events.gdc', 'janitor_story.gdc', 'favor_story.gdc', 'valerie.gdc',
                        })
            editable = not archived
            doc.rows.append(GodotRow(name, entry['line'], entry['source'], value, txt if editable else None,
                                     txt_line=by_index.get(i) if editable else None, protected_source=entry['protected'], placeholders=tuple(entry['tokens']),
                                     block='dialogue' if dialogue else 'strings', location=f'Entrada {i + 1}'))
            doc.entries.append((key, i))
    return doc


def save_review(doc, drafts, workspace):
    if doc.archived or core.read_plan(doc.project, workspace) != doc.plan:
        raise ValueError('A exportação mudou desde que a revisão foi aberta.')
    if doc.txt.read_bytes() != doc.originals[doc.txt]:
        raise ValueError('O TXT foi alterado fora do app. Recarregue a revisão.')
    lines = {key: values.copy() for key, values in doc.lines.items()}
    for index, text in drafts.items():
        key, entry = doc.entries[index]
        lines[key][entry] = text
    core.validate_translation(doc.plan, lines)
    core.save_review(workspace, lines)
    return workspace / core.REVIEW_FILENAME
