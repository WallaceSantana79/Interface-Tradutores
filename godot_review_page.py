from pathlib import Path

from PySide6.QtCore import QRegularExpression, Qt
from PySide6.QtGui import QColor, QKeySequence, QShortcut
from PySide6.QtWidgets import (
    QAbstractItemView, QCheckBox, QComboBox, QHBoxLayout, QHeaderView, QInputDialog, QLabel, QLineEdit, QMessageBox, QPlainTextEdit,
    QPushButton, QTableWidget, QTableWidgetItem, QVBoxLayout,
)

from translator_core import godot_core


class GodotReview:
    def __init__(self, parent, layout, saved):
        self.parent = parent
        self.saved = saved
        self.rows = []
        self.invalid = set()
        self.label = ''
        self.status = QLabel()
        self.status.setWordWrap(True)
        layout.addWidget(self.status)
        tools = QHBoxLayout()
        self.search = QLineEdit()
        self.search.setPlaceholderText('Buscar no original, tradução ou recurso')
        self.regex = QCheckBox('Regex')
        self.resource = QComboBox()
        self.resource.addItem('Todos os recursos', '')
        self.only_issues = QCheckBox('Só bloqueios')
        goto = QPushButton('Ir à linha')
        for widget in (self.search, self.regex, self.resource, self.only_issues, goto):
            tools.addWidget(widget, 1 if widget is self.search else 0)
        layout.addLayout(tools)
        self.table = QTableWidget(0, 4)
        self.table.setHorizontalHeaderLabels(['Recurso', 'Linha', 'Original', 'Tradução'])
        self.table.horizontalHeader().setSectionResizeMode(2, QHeaderView.Stretch)
        self.table.horizontalHeader().setSectionResizeMode(3, QHeaderView.Stretch)
        self.table.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.table.setSelectionMode(QAbstractItemView.SingleSelection)
        self.table.setEditTriggers(QAbstractItemView.NoEditTriggers)
        layout.addWidget(self.table, 1)
        fields = QHBoxLayout()
        self.original = QPlainTextEdit()
        self.original.setReadOnly(True)
        self.original.setPlaceholderText('Original')
        self.translation = QPlainTextEdit()
        self.translation.setPlaceholderText('Tradução: preserve os marcadores')
        self.original.setAccessibleName('Original')
        self.translation.setAccessibleName('Tradução')
        for label, field in (('Original', self.original), ('Tradução', self.translation)):
            field.setMaximumHeight(145)
            column = QVBoxLayout()
            column.addWidget(QLabel(label))
            column.addWidget(field)
            fields.addLayout(column)
        layout.addLayout(fields)
        self.save = QPushButton('Salvar TXT revisado')
        self.save.setObjectName('primary')
        layout.addWidget(self.save, alignment=Qt.AlignLeft)
        self.table.currentCellChanged.connect(self.select)
        self.translation.textChanged.connect(self.edit)
        self.save.clicked.connect(self.save_txt)
        self.search.textChanged.connect(self.filter_rows)
        self.regex.toggled.connect(self.filter_rows)
        self.resource.currentIndexChanged.connect(self.filter_rows)
        self.only_issues.toggled.connect(self.filter_rows)
        goto.clicked.connect(self.goto_line)
        for key, action in (('Ctrl+F', self.search.setFocus), ('Ctrl+G', self.goto_line)):
            shortcut = QShortcut(QKeySequence(key), self.table.parentWidget())
            shortcut.setContext(Qt.WidgetWithChildrenShortcut)
            shortcut.activated.connect(action)
        self.dirty = False

    def reset(self, message):
        self.rows = []
        self.invalid.clear()
        self.table.setRowCount(0)
        self.original.clear()
        self.translation.clear()
        self.translation.setEnabled(False)
        self.translation.setReadOnly(False)
        self.save.setEnabled(False)
        self.search.clear()
        self.resource.clear()
        self.resource.addItem('Todos os recursos', '')
        self.only_issues.setChecked(False)
        self.label = ''
        self.status.setText(message)
        self.dirty = False

    def load(self, project: Path, metadata: Path, txt: Path):
        self.reset('')
        try:
            plan = godot_core.read_plan(project, metadata)
            lines = godot_core.read_translation(plan, txt.read_text(encoding='utf-8-sig'))
        except (OSError, ValueError, KeyError, TypeError) as exc:
            self.status.setText(str(exc))
            return
        self.rows = [(key, i, file['path'], row) for key, file in plan['files'].items() for i, row in enumerate(file['rows'])]
        self.lines = lines
        self.project = project
        self.plan = plan
        self.label = txt.name
        self.table.setRowCount(len(self.rows))
        for i, (key, entry, name, row) in enumerate(self.rows):
            for column, label in enumerate((name, str(row['line'] or f'#{entry + 1}'), row['source'], lines[key][entry])):
                item = QTableWidgetItem(label.replace('\n', ' '))
                self.table.setItem(i, column, item)
            self.check_row(i)
        for name in dict.fromkeys(row[2] for row in self.rows):
            self.resource.addItem(name, name)
        self.filter_rows()
        self.translation.setEnabled(True)
        self.table.setCurrentCell(0, 0)

    def select(self, row, *_):
        if 0 <= row < len(self.rows):
            key, index, _, entry = self.rows[row]
            old = self.translation.blockSignals(True)
            self.original.setPlainText(entry['source'])
            self.translation.setPlainText(self.lines[key][index])
            self.translation.blockSignals(old)

    def edit(self):
        index = self.table.currentRow()
        if 0 <= index < len(self.rows):
            key, entry, _, _ = self.rows[index]
            self.lines[key][entry] = self.translation.toPlainText()
            cell = self.table.item(index, 3)
            cell.setText(self.lines[key][entry].replace('\n', ' '))
            self.check_row(index)
            self.filter_rows(pin=index)
            self.dirty = True
            self.save.setEnabled(True)

    def check_row(self, index):
        key, entry, _, row = self.rows[index]
        try:
            godot_core.validate_row(row, self.lines[key][entry])
        except ValueError as exc:
            self.invalid.add(index)
            color, hint = QColor('#ffc5c9'), str(exc)
        else:
            self.invalid.discard(index)
            color, hint = None, ''
        cell = self.table.item(index, 3)
        cell.setData(Qt.BackgroundRole, color)
        cell.setData(Qt.ForegroundRole, QColor('#4c131a') if color is not None else None)
        cell.setToolTip(hint)

    def filter_rows(self, *_args, pin=None):
        if not self.rows:
            return
        query = self.search.text()
        pattern = QRegularExpression(query if self.regex.isChecked() else QRegularExpression.escape(query),
                                     QRegularExpression.CaseInsensitiveOption)
        if not pattern.isValid():
            self.status.setText(f'Regex inválida: {pattern.errorString()}')
            return
        resource = self.resource.currentData()
        visible = []
        for index, (key, entry, name, row) in enumerate(self.rows):
            matches = (not resource or resource == name) and (not self.only_issues.isChecked() or index in self.invalid)
            matches = matches and any(pattern.match(value).hasMatch() for value in (name, row['source'], self.lines[key][entry]))
            self.table.setRowHidden(index, not matches and index != pin)
            if matches or index == pin:
                visible.append(index)
        if self.table.currentRow() not in visible and visible:
            self.table.setCurrentCell(visible[0], 0)
        self.translation.setEnabled(bool(visible))
        self.status.setText(f'{len(visible)} de {len(self.rows)} entradas · {len(self.invalid)} bloqueio(s) · {self.label}')

    def goto_line(self):
        if not self.rows:
            return
        current = self.table.currentRow()
        resource = self.resource.currentData() or self.rows[max(0, current)][2]
        line, accepted = QInputDialog.getInt(self.parent, 'Ir à linha', f'Linha em {resource}:', 1, 1)
        if accepted:
            for i, (_, entry, name, row) in enumerate(self.rows):
                if name == resource and (row['line'] or entry + 1) == line:
                    self.table.setRowHidden(i, False)
                    self.table.setCurrentCell(i, 0)
                    self.translation.setEnabled(True)
                    return
            self.status.setText(f'Nenhum texto exportado na linha {line} de {resource}.')

    def confirm_leave(self):
        if self.dirty and QMessageBox.question(
            self.parent, 'Revisão Godot', 'Descartar as alterações que ainda não foram salvas?',
            QMessageBox.Yes | QMessageBox.No, QMessageBox.No,
        ) != QMessageBox.Yes:
            return False
        self.dirty = False
        return True

    def save_txt(self):
        for i, (key, index, name, entry) in enumerate(self.rows):
            try:
                godot_core.validate_row(entry, self.lines[key][index])
            except ValueError as exc:
                self.table.setRowHidden(i, False)
                self.table.setCurrentCell(i, 0)
                self.translation.setEnabled(True)
                QMessageBox.warning(self.parent, 'Revisão Godot', f'{name}, entrada {index + 1}: {exc}')
                return
        try:
            self.saved(self.project, self.plan, self.lines)
        except (OSError, ValueError) as exc:
            QMessageBox.warning(self.parent, 'Revisão Godot', str(exc))
            return
        self.dirty = False
        self.save.setEnabled(False)
        self.status.setText('TXT revisado salvo. Abra Importar para gerar uma nova cópia jogável.')
