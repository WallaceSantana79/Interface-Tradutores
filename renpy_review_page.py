from __future__ import annotations

from PySide6.QtCore import (
    QAbstractTableModel, QModelIndex, QObject, QRegularExpression, QSortFilterProxyModel,
    QThread, QTimer, Qt, Signal, Slot,
)
from PySide6.QtGui import QColor, QKeySequence, QShortcut
from PySide6.QtWidgets import (
    QAbstractItemView, QCheckBox, QComboBox, QDialog, QDialogButtonBox, QHBoxLayout,
    QHeaderView, QInputDialog, QLabel, QLineEdit, QListView, QMessageBox, QPlainTextEdit,
    QPushButton, QSplitter, QTableView, QVBoxLayout, QWidget,
)

from translator_core.renpy_editor import (
    ReviewDocument, load_game, load_txt, review_helper_state, row_issues, save_review,
    set_review_helper, validate_edit,
)
from translator_core import rpgm_editor
from translator_core import godot_editor


def review_pattern(query: str, regex: bool, case: bool, whole: bool) -> QRegularExpression:
    escaped = query if regex else QRegularExpression.escape(query)
    if whole and not regex and escaped:
        escaped = rf"(?<!\w)(?:{escaped})(?!\w)"
    flags = QRegularExpression.UseUnicodePropertiesOption
    if not case:
        flags |= QRegularExpression.CaseInsensitiveOption
    return QRegularExpression(escaped, flags)


def substitute(pattern: QRegularExpression, text: str, replacement: str, regex: bool) -> str:
    import re

    # Qt's match offsets are UTF-16 code units, unlike Python string offsets.
    encoded = text.encode("utf-16-le")
    pieces = []
    cursor = 0
    matches = pattern.globalMatch(text)
    while matches.hasNext():
        match = matches.next()
        start, end = match.capturedStart() * 2, match.capturedEnd() * 2
        pieces.append(encoded[cursor:start].decode("utf-16-le"))

        def group(token):
            number = int(token[1])
            if number > pattern.captureCount():
                raise ValueError(f"O grupo ${number} não existe na expressão.")
            return match.captured(number)

        pieces.append(re.sub(r"\$(\d+)", group, replacement) if regex else replacement)
        cursor = end
    pieces.append(encoded[cursor:].decode("utf-16-le"))
    return "".join(pieces)


_BLOCKER_COLORS = ("#ffc5c9", "#4c131a")
_WARNING_COLORS = ("#ffe3a2", "#34270c")
_DRAFT_COLORS = ("#c8e5f8", "#12344b")


def _issue_location_key(issue):
    return issue.file, issue.row, issue.reason, issue.blocking


class ReviewRows(QAbstractTableModel):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.doc: ReviewDocument | None = None
        self.drafts: dict[int, str] = {}
        self.alerts: set[int] = set()
        self.blockers: set[int] = set()
        self.saved_alerts: set[int] = set()
        self.saved_blockers: set[int] = set()

    def reset_document(self, doc):
        self.beginResetModel()
        self.doc = doc
        self.drafts = {}
        self.alerts = set()
        self.blockers = set()
        self.saved_alerts = set()
        self.saved_blockers = set()
        self.endResetModel()

    def rowCount(self, parent=QModelIndex()):
        return 0 if parent.isValid() or self.doc is None else len(self.doc.rows)

    def columnCount(self, parent=QModelIndex()):
        return 4

    def headerData(self, section, orientation, role=Qt.DisplayRole):
        if orientation == Qt.Horizontal and role == Qt.DisplayRole:
            return ("Arquivo", "Linha", "Original", "Tradução")[section]
        return None

    def text(self, index):
        return self.drafts.get(index, self.doc.rows[index].translation)

    def data(self, index, role=Qt.DisplayRole):
        if not index.isValid() or self.doc is None:
            return None
        pos = index.row()
        row = self.doc.rows[pos]
        if role in (Qt.DisplayRole, Qt.ToolTipRole):
            number = str(row.line) if row.line is not None else "—"
            if row.txt_line is not None:
                number += f" / TXT {row.txt_line}"
            value = (row.file, number, row.source, self.text(pos))[index.column()]
            if role == Qt.ToolTipRole and pos in self.drafts:
                return f"Rascunho não salvo\n{value}"
            return value
        if role in (Qt.BackgroundRole, Qt.ForegroundRole):
            colors = (_BLOCKER_COLORS if pos in self.blockers else _WARNING_COLORS if pos in self.alerts
                      else _DRAFT_COLORS if pos in self.drafts else None)
            if colors:
                return QColor(colors[role == Qt.ForegroundRole])
        return None

    def stage(self, changes):
        for index, text in changes.items():
            if text == self.doc.rows[index].translation:
                self.drafts.pop(index, None)
            else:
                self.drafts[index] = text
            self.dataChanged.emit(self.index(index, 0), self.index(index, 3))


class ReviewFilter(QSortFilterProxyModel):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.pattern = QRegularExpression()
        self.filename = ""
        self.warnings_only = False
        self.blocking_only = False
        self.editing_row: int | None = None

    def filterAcceptsRow(self, index, parent):
        return index == self.editing_row or self.matches_filters(index, keep_drafts=True)

    def matches_filters(self, index, *, keep_drafts=False):
        model = self.sourceModel()
        if model.doc is None:
            return False
        row = model.doc.rows[index]
        retain = keep_drafts and index in model.drafts
        has_blocker = index in model.blockers or (retain and index in model.saved_blockers)
        has_warning = index in model.alerts or (retain and index in model.saved_alerts)
        values = (row.file, row.source, model.text(index), getattr(row, "location", ""))
        if retain and ((self.blocking_only and index in model.saved_blockers)
                       or (self.warnings_only and index in model.saved_alerts)):
            values += (row.translation,)
        return ((not self.filename or row.file == self.filename)
                and (has_blocker if self.blocking_only else not self.warnings_only or has_warning)
                and self.pattern.isValid()
                and (not self.pattern.pattern() or any(self.pattern.match(value).hasMatch() for value in values)))


class IssueModel(QAbstractTableModel):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.items = []

    def refresh(self, items, doc, seen, *, resolved=None):
        self.beginResetModel()
        self.items, self.doc, self.seen = items, doc, seen
        self.resolved = resolved or set()
        self.endResetModel()

    def rowCount(self, parent=QModelIndex()):
        return 0 if parent.isValid() else len(self.items)

    def columnCount(self, parent=QModelIndex()):
        return 1

    def data(self, index, role=Qt.DisplayRole):
        if not index.isValid():
            return None
        issue = self.items[index.row()]
        resolved = issue in self.resolved
        if role in (Qt.BackgroundRole, Qt.ForegroundRole):
            colors = (_DRAFT_COLORS if resolved else _BLOCKER_COLORS if issue.blocking
                      else _WARNING_COLORS if issue.identity not in self.seen else None)
            return QColor(colors[role == Qt.ForegroundRole]) if colors else None
        if role not in (Qt.DisplayRole, Qt.ToolTipRole):
            return None
        kind = ("Corrigido no rascunho" if resolved else "Bloqueio" if issue.blocking
                else "Visto" if issue.identity in self.seen else "Aviso")
        location = issue.file
        if issue.row is not None:
            row = self.doc.rows[issue.row]
            if row.line is not None:
                location += f":{row.line}"
            elif row.txt_line is not None:
                location += f" (TXT:{row.txt_line})"
            if getattr(row, "location", ""):
                location += f" · {row.location}"
        detail = f"{kind} · {location}\n{issue.reason}"
        if resolved and role == Qt.ToolTipRole:
            detail += "\nA correção ainda não foi salva."
        return detail


class ReviewLoader(QObject):
    completed = Signal(object, object)

    def __init__(self, project, language, workspace, txt, *, txt_loader=load_txt, game_loader=None):
        super().__init__()
        self.args = (project, language, workspace, txt)
        self.txt_loader = txt_loader
        self.game_loader = game_loader

    @Slot()
    def run(self):
        project, language, workspace, txt = self.args
        try:
            if txt:
                doc = self.txt_loader(project, language, workspace, txt)
            else:
                doc = self.game_loader(project, language, workspace) if self.game_loader else load_game(project, language)
            self.completed.emit(doc, doc.warnings())
        except (OSError, ValueError, KeyError, TypeError, AttributeError, IndexError) as exc:
            self.completed.emit(None, str(exc))


class ReviewPage(QWidget):
    def __init__(self, window, *, rpgm=False, godot=False):
        super().__init__(window)
        self.window = window
        self.rpgm = rpgm
        self.godot = godot
        self.thread = None
        self.request = None
        self.session_issues = []
        self.saved_issues = []
        self.issues = []
        self.draft_resolved_issues = set()
        self.seen = set()
        self.selected_row = None
        self.loading_editor = False
        self.filter_state = None
        self.filtering = False
        self.model = ReviewRows(self)
        self.proxy = ReviewFilter(self)
        self.proxy.setSourceModel(self.model)
        self.issue_model = IssueModel(self)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(24, 16, 24, 18)
        top = QHBoxLayout()
        title = QLabel("Revisão Godot" if godot else "Revisão RPG Maker" if rpgm else "Revisão Ren'Py")
        title.setObjectName("pageTitle")
        top.addWidget(title)
        top.addStretch()
        self.mode = QComboBox()
        self.mode.addItems(["Antes de gerar a cópia", "Última cópia jogável"] if godot else ["No jogo", "Antes de importar"])
        self.mode.currentIndexChanged.connect(self.switch_mode)
        top.addWidget(self.mode)
        self.button(top, "Recarregar lista", self.reload)
        layout.addLayout(top)
        if rpgm:
            self.original_button = QPushButton("Vincular original…")
            self.original_button.setToolTip("Ler as falas de uma cópia limpa ou backup da mesma versão, sem alterar o jogo.")
            self.original_button.clicked.connect(window.link_rpgm_original)
            layout.addWidget(self.original_button, alignment=Qt.AlignLeft)
        self.status = QLabel()
        self.status.setObjectName("muted")
        self.status.setTextFormat(Qt.PlainText)
        self.status.setWordWrap(True)
        layout.addWidget(self.status)
        if rpgm:
            hint = QLabel("Revise o TXT ou os textos do jogo. Preserve os marcadores [PLACEHOLDER_N] e feche o jogo antes de salvar nele.")
            hint.setWordWrap(True)
            layout.addWidget(hint)

        searchbar = QHBoxLayout()
        self.search = QLineEdit()
        self.search.setPlaceholderText("Buscar no original, tradução ou arquivo")
        searchbar.addWidget(self.search, 1)
        self.regex = QCheckBox(".*")
        self.regex.setToolTip("Expressão regular")
        self.case = QCheckBox("Aa")
        self.case.setToolTip("Diferenciar maiúsculas e minúsculas")
        self.whole = QCheckBox("Palavra inteira")
        for option in (self.regex, self.case, self.whole):
            searchbar.addWidget(option)
            option.toggled.connect(self.update_filter)
        self.button(searchbar, "Substituir", self.toggle_replace)
        self.button(searchbar, "Ir à linha", self.go_line)
        layout.addLayout(searchbar)
        self.search_timer = QTimer(self, singleShot=True, interval=150)
        self.search_timer.timeout.connect(self.update_filter)
        self.search.textChanged.connect(lambda: self.search_timer.start())
        self.replace_panel = QWidget()
        band = QHBoxLayout(self.replace_panel)
        band.setContentsMargins(0, 0, 0, 0)
        self.replacement = QLineEdit()
        self.replacement.setPlaceholderText("Substituir por (regex aceita $1)")
        band.addWidget(self.replacement, 1)
        self.button(band, "Substituir selecionada", lambda: self.apply_replace(False))
        self.button(band, "Substituir tudo", lambda: self.apply_replace(True))
        layout.addWidget(self.replace_panel)
        self.replace_panel.hide()

        filters = QHBoxLayout()
        self.files = QComboBox()
        self.files.addItem("Todos os arquivos", "")
        self.files.currentIndexChanged.connect(self.update_filter)
        filters.addWidget(self.files, 1)
        self.only_warnings = QCheckBox("Só com avisos")
        self.only_warnings.toggled.connect(lambda checked: self.issue_filter_changed(self.only_blocking, checked))
        filters.addWidget(self.only_warnings)
        self.only_blocking = QCheckBox("Só com bloqueios")
        self.only_blocking.setToolTip("Mostra ocorrências que precisam ser corrigidas antes de importar.")
        self.only_blocking.toggled.connect(lambda checked: self.issue_filter_changed(self.only_warnings, checked))
        filters.addWidget(self.only_blocking)
        self.count = QLabel()
        filters.addWidget(self.count)
        layout.addLayout(filters)
        self.regex_error = QLabel()
        self.regex_error.setWordWrap(True)
        layout.addWidget(self.regex_error)
        self.regex_error.hide()

        horizontal = QSplitter()
        vertical = QSplitter(Qt.Vertical)
        self.table = QTableView()
        self.table.setModel(self.proxy)
        self.table.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.table.setSelectionMode(QAbstractItemView.SingleSelection)
        self.table.setWordWrap(False)
        self.table.horizontalHeader().setSectionResizeMode(0, QHeaderView.Interactive)
        self.table.horizontalHeader().setSectionResizeMode(1, QHeaderView.ResizeToContents)
        for column in (2, 3):
            self.table.horizontalHeader().setSectionResizeMode(column, QHeaderView.Stretch)
        self.table.selectionModel().currentChanged.connect(self.selection_changed)
        vertical.addWidget(self.table)
        editor = QWidget()
        edit_layout = QVBoxLayout(editor)
        edit_layout.setContentsMargins(0, 3, 0, 0)
        self.location = QLabel("Selecione uma fala.")
        self.location.setTextFormat(Qt.PlainText)
        edit_layout.addWidget(self.location)
        editors = QHBoxLayout()
        self.original = QPlainTextEdit()
        self.original.setReadOnly(True)
        self.translation = QPlainTextEdit()
        self.translation.setReadOnly(True)
        self.translation.textChanged.connect(self.stage_editor)
        for label, widget in (("Original", self.original), ("Tradução", self.translation)):
            column = QVBoxLayout()
            column.addWidget(QLabel(label))
            column.addWidget(widget)
            editors.addLayout(column)
        edit_layout.addLayout(editors)
        self.context = QWidget()
        context_layout = QHBoxLayout(self.context)
        context_layout.setContentsMargins(0, 0, 0, 0)
        self.context_fields = []
        for title in ("Fala anterior", "Próxima fala"):
            column = QVBoxLayout()
            label = QLabel(title)
            label.setTextFormat(Qt.PlainText)
            field = QPlainTextEdit()
            field.setReadOnly(True)
            field.setMaximumHeight(58)
            column.addWidget(label)
            column.addWidget(field)
            context_layout.addLayout(column, 1)
            self.context_fields.append((title, label, field))
        self.context.hide()
        edit_layout.addWidget(self.context)
        vertical.addWidget(editor)
        vertical.setStretchFactor(0, 3)
        vertical.setStretchFactor(1, 2)
        horizontal.addWidget(vertical)
        panel = QWidget()
        side = QVBoxLayout(panel)
        side.setContentsMargins(6, 0, 0, 0)
        side.addWidget(QLabel("Avisos da revisão"))
        self.issue_list = QListView()
        self.issue_list.setModel(self.issue_model)
        self.issue_list.setWordWrap(True)
        self.issue_list.clicked.connect(lambda index: self.focus_issue(self.issue_model.items[index.row()], False))
        side.addWidget(self.issue_list)
        if not rpgm:
            self.button(side, "Marcar como visto", self.mark_one)
            self.button(side, "Marcar todos como vistos", self.mark_all)
        horizontal.addWidget(panel)
        horizontal.setStretchFactor(0, 4)
        horizontal.setStretchFactor(1, 2)
        layout.addWidget(horizontal, 1)

        footer = QHBoxLayout()
        self.save_button = self.button(footer, "Salvar no jogo", self.save)
        self.save_button.setObjectName("primary")
        self.save_button.setEnabled(False)
        self.memory = QCheckBox("Atualizar memória")
        self.memory.setToolTip(
            "Reaproveita a correção para o mesmo personagem neste jogo. "
            "Deixe desmarcado se a tradução depende de quem está ouvindo ou desta cena."
        )
        if rpgm:
            self.memory.setToolTip("Só atualiza correções com original reconhecido. Deixe desmarcado para corrigir apenas esta instalação.")
        footer.addWidget(self.memory)
        self.helper = self.button(footer, "Ativar modo de revisão", self.toggle_helper)
        footer.addStretch()
        self.return_button = self.button(footer, "Voltar à importação", self.return_to_import)
        layout.addLayout(footer)
        self.issue_timer = QTimer(self, singleShot=True, interval=250)
        self.issue_timer.timeout.connect(self.refresh_issues)
        for key, action in (
            ("Ctrl+F", self.search.setFocus), ("Ctrl+H", self.toggle_replace),
            ("Ctrl+G", self.go_line), ("F3", lambda: self.next_result(1)), ("Shift+F3", lambda: self.next_result(-1)),
        ):
            shortcut = QShortcut(QKeySequence(key), self)
            shortcut.setContext(Qt.WidgetWithChildrenShortcut)
            shortcut.activated.connect(action)

    @staticmethod
    def button(layout, caption, action):
        button = QPushButton(caption)
        button.clicked.connect(action)
        layout.addWidget(button)
        return button

    def switch_mode(self, mode):
        if not self.confirm_leave():
            was_blocked = self.mode.blockSignals(True)
            self.mode.setCurrentIndex(int(not mode))
            self.mode.blockSignals(was_blocked)
            return
        if self.godot:
            self.window.load_godot_review()
        elif self.rpgm:
            self.window.load_rpgm_review_page(bool(mode))
        else:
            self.window.load_review_page(bool(mode))

    def reload(self):
        if self.confirm_leave():
            if self.godot:
                self.window.load_godot_review()
            elif self.rpgm:
                self.window.load_rpgm_review_page(bool(self.mode.currentIndex()))
            else:
                self.window.load_review_page(bool(self.mode.currentIndex()))

    def load(self, args, *, force=False):
        if args == self.request and not force:
            return
        self.request = args
        self.issue_timer.stop()
        self.proxy.editing_row = None
        self.model.reset_document(None)
        self.selected_row = None
        self.selection_changed(QModelIndex())
        self.issues = []
        self.draft_resolved_issues.clear()
        self.issue_model.refresh([], None, set())
        self.save_button.setEnabled(False)
        txt = bool(args[3]) if args else self.mode.currentIndex() == 1
        previous = self.mode.blockSignals(True)
        self.mode.setCurrentIndex(int(txt))
        self.mode.blockSignals(previous)
        self.set_mode_controls(txt)
        empty = ("Selecione um TXT RPG Maker em Importar ou um projeto no modo No jogo." if self.rpgm
                 else "Selecione um projeto Ren'Py ou um TXT da exportação ativa.")
        self.status.setText("Carregando falas…" if args else empty)
        if args and self.thread is None:
            self.start_load()

    def start_load(self):
        self.running_request = self.request
        self.thread = QThread(self)
        self.worker = ReviewLoader(*self.request, txt_loader=self.txt_loader(),
                                   game_loader=rpgm_editor.load_game if self.rpgm else None)
        self.worker.moveToThread(self.thread)
        self.thread.started.connect(self.worker.run)
        self.worker.completed.connect(self.loaded)
        self.worker.completed.connect(self.thread.quit)
        self.worker.completed.connect(self.worker.deleteLater)
        self.thread.finished.connect(self.load_stopped)
        self.thread.finished.connect(self.thread.deleteLater)
        self.thread.start()

    @Slot()
    def load_stopped(self):
        self.thread = None
        if self.request and self.request != self.running_request:
            self.start_load()

    @Slot(object, object)
    def loaded(self, doc, issues):
        if self.request != self.running_request:
            return
        if doc is None:
            self.status.setText(str(issues))
            return
        self.show_document(doc, issues)

    def set_mode_controls(self, txt):
        if self.rpgm:
            self.original_button.setVisible(not txt)
        self.memory.setVisible(not txt and not self.godot)
        self.helper.setVisible(not txt and not self.rpgm and not self.godot)
        self.return_button.setVisible(txt)
        self.save_button.setText("Salvar no TXT" if txt else "Salvar no jogo")

    def txt_loader(self):
        return rpgm_editor.load_txt if self.rpgm else load_txt

    def workspace(self):
        if self.godot:
            return self.window.godot_workspace()
        return self.window.rpgm_review_workspace() if self.rpgm else self.window.review_workspace()

    def show_document(self, doc, issues=None, *, focus=None, warnings_only=False, blocking_only=False, extra=()):
        self.issue_timer.stop()
        self.proxy.editing_row = None
        old = self.model.doc
        if old is None or (old.project, old.language, old.txt) != (doc.project, doc.language, doc.txt):
            self.memory.setChecked(False)
            self.search.clear()
        self.request = (doc.project, doc.language, self.workspace(), doc.txt)
        previous = self.mode.blockSignals(True)
        self.mode.setCurrentIndex(int(doc.archived) if self.godot else int(doc.txt is not None))
        self.mode.blockSignals(previous)
        self.set_mode_controls(doc.txt is not None)
        if self.godot and doc.archived:
            self.return_button.hide()
        self.session_issues = list(extra)
        self.saved_issues = doc.warnings() if issues is None else list(issues)
        self.model.reset_document(doc)
        self.model.saved_alerts = {issue.row for issue in self.saved_issues if issue.row is not None}
        self.model.saved_blockers = {issue.row for issue in self.saved_issues if issue.row is not None and issue.blocking}
        self.save_button.setEnabled(False)
        self.files.blockSignals(True)
        self.files.clear()
        self.files.addItem("Todos os arquivos", "")
        for file in sorted({row.file for row in doc.rows}, key=str.casefold):
            self.files.addItem(file, file)
        self.files.blockSignals(False)
        self.set_issue_filters(warnings_only, blocking_only)
        self.status.setText(f"{doc.project.name} · {doc.language} · {doc.txt if doc.txt else 'Alterações nos arquivos do jogo'}")
        self.refresh_issues()
        self.refresh_helper()
        if focus is not None:
            self.focus_issue(focus, True)
        elif self.proxy.rowCount():
            self.table.setCurrentIndex(self.proxy.index(0, 0))

    def set_issue_filters(self, warnings_only, blocking_only):
        for checkbox, enabled in ((self.only_warnings, warnings_only and not blocking_only),
                                  (self.only_blocking, blocking_only)):
            previous = checkbox.blockSignals(True)
            checkbox.setChecked(enabled)
            checkbox.blockSignals(previous)

    def issue_filter_changed(self, other, checked):
        if checked:
            previous = other.blockSignals(True)
            other.setChecked(False)
            other.blockSignals(previous)
        self.update_filter()
        self.refresh_issue_list()

    def update_filter(self):
        self.filtering = True
        modern = hasattr(self.proxy, "endFilterChange")
        if modern:
            self.proxy.beginFilterChange()
        state = (self.search.text(), self.regex.isChecked(), self.case.isChecked(), self.whole.isChecked(),
                 self.files.currentData() or "", self.only_warnings.isChecked(), self.only_blocking.isChecked())
        if self.filter_state != state:
            self.proxy.editing_row = None
            self.filter_state = state
        self.whole.setEnabled(not self.regex.isChecked())
        self.proxy.pattern = review_pattern(self.search.text(), self.regex.isChecked(), self.case.isChecked(), self.whole.isChecked())
        valid = self.proxy.pattern.isValid()
        self.regex_error.setVisible(not valid)
        self.regex_error.setText(self.proxy.pattern.errorString() if not valid else "")
        self.search.setToolTip("" if valid else self.proxy.pattern.errorString())
        self.proxy.filename = self.files.currentData() or ""
        self.proxy.warnings_only = self.only_warnings.isChecked()
        self.proxy.blocking_only = self.only_blocking.isChecked()
        try:
            if modern:
                self.proxy.endFilterChange(QSortFilterProxyModel.Direction.Rows)
            else:
                self.proxy.invalidateFilter()
            pinned = self.proxy.editing_row
            retained = sum(self.proxy.matches_filters(row, keep_drafts=True) and not self.proxy.matches_filters(row)
                           for row in self.model.drafts) if self.proxy.blocking_only or self.proxy.warnings_only else 0
            outside_filter = pinned is not None and not self.proxy.matches_filters(pinned, keep_drafts=True)
            count = self.proxy.rowCount() - retained - int(outside_filter)
            draft_count = f" + {retained} rascunho(s)" if retained else ""
            self.count.setText(f"{count} resultado(s)" + draft_count + (" + fala em edição" if outside_filter else ""))
        finally:
            self.filtering = False

    def selection_changed(self, current, *_):
        self.loading_editor = True
        try:
            original = self.proxy.mapToSource(current)
            selected = original.row() if original.isValid() else None
            if self.filtering and selected == self.selected_row:
                return
            self.selected_row = selected
            if self.proxy.editing_row is not None and self.proxy.editing_row != self.selected_row:
                self.proxy.editing_row = None
                QTimer.singleShot(0, self.update_filter)
            row = self.model.doc.rows[self.selected_row] if self.selected_row is not None else None
            self.original.setPlainText(row.source or ("Original indisponível." if self.rpgm else "") if row else "")
            self.translation.setPlainText(self.model.text(self.selected_row) if row else "")
            self.translation.setReadOnly(not row or row.target is None)
            self.location.setText(
                f"{row.file}:{row.line or '—'}" + (f" · TXT:{row.txt_line}" if row.txt_line else "")
                + (f" · Personagem: {row.speaker}" if row.speaker else "")
                + (f" · {row.location}" if getattr(row, "location", "") else "")
                + (" · somente leitura" if row.target is None else "") if row else "Selecione uma fala."
            )
            self.refresh_context()
        finally:
            self.loading_editor = False

    def refresh_context(self):
        doc = self.model.doc
        neighbors = doc.neighbors(self.selected_row) if doc and self.selected_row is not None else (None, None)
        self.context.setVisible(any(index is not None for index in neighbors))
        for (title, label, field), index in zip(self.context_fields, neighbors):
            row = doc.rows[index] if index is not None else None
            label.setText(f"{title} · {row.speaker}" if row and row.speaker else title)
            if row is None:
                field.clear()
            else:
                translation = self.model.text(index)
                field.setPlainText(f"{row.source}\n{translation}" if row.source and translation and translation != row.source
                                   else translation or row.source)

    def stage_editor(self):
        if not self.loading_editor and self.selected_row is not None and not self.translation.isReadOnly():
            self.proxy.editing_row = self.selected_row
            self.model.stage({self.selected_row: self.translation.toPlainText()})
            self.save_button.setEnabled(bool(self.model.drafts))
            self.issue_timer.start()

    def refresh_issues(self):
        doc = self.model.doc
        if doc is None:
            return
        self.seen = self.window.review_seen_for(doc) if doc.txt and not self.rpgm else set()
        drafts = self.model.drafts
        self.issues = [*self.session_issues, *(issue for issue in self.saved_issues if issue.row not in drafts)]
        draft_issues = {}
        validator = godot_editor.row_issues if self.godot else rpgm_editor.row_issues if self.rpgm else row_issues
        for index, text in drafts.items():
            issues = validator(doc.rows[index], index, text)
            self.issues.extend(issues)
            draft_issues.update((_issue_location_key(issue), issue) for issue in issues)
        self.draft_resolved_issues = {
            issue for issue in self.saved_issues if issue.row in drafts
            and _issue_location_key(issue) not in draft_issues
        }
        self.model.alerts = {issue.row for issue in self.issues if issue.row is not None}
        self.model.blockers = {issue.row for issue in self.issues if issue.blocking and issue.row is not None}
        self.refresh_issue_list()
        self.table.viewport().update()
        self.update_filter()

    def refresh_issue_list(self):
        previous = self.issue_list.currentIndex()
        selected = _issue_location_key(self.issue_model.items[previous.row()]) if previous.isValid() else None
        active = dict.fromkeys(_issue_location_key(issue) for issue in self.saved_issues)
        active.update((_issue_location_key(issue), issue) for issue in self.issues)
        active.update((_issue_location_key(issue), issue) for issue in self.draft_resolved_issues)
        items = [issue for issue in active.values() if issue is not None]
        if self.only_blocking.isChecked():
            items = [issue for issue in items if issue.blocking]
        self.issue_model.refresh(items, self.model.doc, self.seen, resolved=self.draft_resolved_issues)
        if selected is not None:
            for index, issue in enumerate(items):
                if _issue_location_key(issue) == selected:
                    self.issue_list.setCurrentIndex(self.issue_model.index(index, 0))
                    break

    def mark_one(self):
        index = self.issue_list.currentIndex().row()
        items = self.issue_model.items
        if (0 <= index < len(items) and items[index] not in self.draft_resolved_issues
                and not items[index].blocking and self.model.doc.txt):
            self.seen.add(items[index].identity)
            self.refresh_issues()

    def mark_all(self):
        unseen = {i.identity for i in self.issues if not i.blocking and i.identity not in self.seen}
        if self.model.doc and self.model.doc.txt and unseen and QMessageBox.question(
            self, "Reconhecer avisos", f"Marcar {len(unseen)} aviso(s) não bloqueante(s) como vistos, incluindo os ocultos pelos filtros?"
        ) == QMessageBox.Yes:
            self.seen.update(unseen)
            self.refresh_issues()

    def focus_issue(self, issue, reset_filters):
        if issue.row is None:
            if issue.file:
                self.files.setCurrentIndex(max(0, self.files.findData(issue.file)))
        else:
            if reset_filters:
                self.search.clear()
                self.files.setCurrentIndex(0)
                self.update_filter()
            self.focus_row(issue.row, ask=True)
        if issue in self.issue_model.items:
            self.issue_list.setCurrentIndex(self.issue_model.index(self.issue_model.items.index(issue), 0))

    def focus_row(self, pos, ask=False):
        index = self.proxy.mapFromSource(self.model.index(pos, 0))
        if not index.isValid() and ask and QMessageBox.question(self, "Fala oculta", "Limpar filtros para mostrar esta fala?") == QMessageBox.Yes:
            self.search.clear()
            self.files.setCurrentIndex(0)
            self.set_issue_filters(False, False)
            self.update_filter()
            self.refresh_issue_list()
            index = self.proxy.mapFromSource(self.model.index(pos, 0))
        if index.isValid():
            self.table.setCurrentIndex(index)
            self.table.scrollTo(index, QAbstractItemView.PositionAtCenter)

    def next_result(self, direction):
        count = self.proxy.rowCount()
        if count:
            index = self.table.currentIndex()
            self.table.setCurrentIndex(self.proxy.index(((index.row() if index.isValid() else -direction) + direction) % count, 0))

    def go_line(self):
        if self.model.doc is None:
            return
        if self.rpgm and not self.model.doc.txt:
            self.search.setFocus()
            return
        hint = ("Número, recurso.gdc:linha ou txt:linha" if self.godot else
                "Número da linha do TXT (ou txt:linha)" if self.rpgm else "Número, caminho/arquivo.rpy:linha ou txt:linha")
        text, ok = QInputDialog.getText(self, "Ir à linha", hint)
        if not ok:
            return
        name, sep, value = text.strip().rpartition(":")
        try:
            number = int(value)
            if number < 1:
                raise ValueError
        except ValueError:
            QMessageBox.warning(self, "Ir à linha", "Informe uma linha física válida.")
            return
        current_file = (self.model.doc.rows[self.selected_row].file if self.selected_row is not None else self.files.currentData())
        path = "txt" if self.rpgm else name.replace("\\", "/").casefold() if sep else (current_file or "").casefold()
        found = [i for i, row in enumerate(self.model.doc.rows) if
                 (row.txt_line == number if path == "txt" else row.line == number and row.file.casefold() == path)]
        if len(found) != 1:
            QMessageBox.information(self, "Ir à linha", "Não há uma fala única nessa linha. Informe o caminho relativo exibido na tabela.")
            return
        self.focus_row(found[0], ask=True)

    def toggle_replace(self):
        self.replace_panel.setVisible(self.replace_panel.isHidden())
        if not self.replace_panel.isHidden():
            self.replacement.setFocus()

    def apply_replace(self, all_visible):
        self.update_filter()
        if self.model.doc is None or not self.search.text() or not self.proxy.pattern.isValid():
            return
        if all_visible:
            numbers = [self.proxy.mapToSource(self.proxy.index(i, 0)).row() for i in range(self.proxy.rowCount())]
            numbers = [index for index in numbers if self.proxy.matches_filters(index)]
        else:
            numbers = [self.selected_row]
        changes = {}
        previews = []
        for index in numbers:
            if index is None:
                continue
            row = self.model.doc.rows[index]
            if row.target is None:
                continue
            before = self.model.text(index)
            try:
                after = substitute(self.proxy.pattern, before, self.replacement.text(), self.regex.isChecked())
                if after != before:
                    validator = godot_editor.validate_edit if self.godot else rpgm_editor.validate_edit if self.rpgm else validate_edit
                    validator(row, after)
                    changes[index] = after
                    if len(previews) < 12:
                        previews.append(f"{row.file}:{row.line or row.txt_line or '—'}\n{before}\n→ {after}")
            except ValueError as exc:
                QMessageBox.warning(self, "Substituição não aplicada", f"{row.file}:{row.line or row.txt_line or '—'}: {exc}")
                return
        if not changes:
            QMessageBox.information(self, "Substituir", "Nenhuma tradução editável corresponde à busca.")
            return
        if all_visible:
            dialog = QMessageBox(QMessageBox.Question, "Prévia da substituição",
                                 f"Alterar {len(changes)} tradução(ões) no rascunho?", QMessageBox.Yes | QMessageBox.No, self)
            dialog.setDetailedText("\n\n".join(previews))
            dialog.setInformativeText("\n\n".join(previews[:2]))
            dialog.setDefaultButton(QMessageBox.No)
            if dialog.exec() != QMessageBox.Yes:
                return
        if self.selected_row in changes:
            self.proxy.editing_row = self.selected_row
        self.model.stage(changes)
        self.selection_changed(self.table.currentIndex())
        self.save_button.setEnabled(True)
        self.refresh_issues()

    def save(self):
        if not self.model.drafts:
            return True
        if self.window.review_operations_busy():
            QMessageBox.warning(self, "Revisão", "Aguarde a operação em andamento antes de salvar.")
            return False
        doc = self.model.doc
        index = self.selected_row
        try:
            unique = self.workspace()
            drafts = self.model.drafts.copy()
            if self.godot:
                path = godot_editor.save_review(doc, drafts, unique)
                self.window.translated_input.setText(str(path))
                self.window.remember_godot_review_txt(path)
                refreshed = godot_editor.load_txt(doc.project, unique, path)
                self.window.note_review_txt_save(doc, refreshed, drafts.keys())
                notices = []
            elif self.rpgm and doc.txt:
                path = rpgm_editor.save_review(doc, drafts, unique)
                self.window.translated_input.setText(str(path))
                refreshed = self.txt_loader()(doc.project, doc.language, unique, path)
                notices = []
            elif self.rpgm:
                notices = rpgm_editor.save_game_review(doc, drafts, unique, update_memory=self.memory.isChecked())
                self.model.drafts.clear()
                refreshed = rpgm_editor.load_game(doc.project, doc.language, unique)
            else:
                notices = save_review(doc, drafts, unique, self.memory.isChecked() and not doc.txt)
                self.model.drafts.clear()
                refreshed = load_txt(doc.project, doc.language, unique, doc.txt) if doc.txt else load_game(doc.project, doc.language)
                if doc.txt:
                    self.window.note_review_txt_save(doc, refreshed, drafts.keys())
        except (OSError, ValueError, KeyError, TypeError) as exc:
            QMessageBox.warning(self, "Revisão", str(exc))
            return False
        self.show_document(refreshed, warnings_only=self.only_warnings.isChecked(),
                           blocking_only=self.only_blocking.isChecked(), extra=self.session_issues)
        if index is not None and index < len(refreshed.rows):
            self.focus_row(index)
        if self.memory.isChecked() and not doc.txt:
            self.window.refresh_memory_data()
        self.status.setText("Salvo no TXT. Nenhum .rpy alterado." if doc.txt else
                            "Salvo no jogo. Se a linha não atualizar, use Shift+R ou reabra o jogo.")
        if self.rpgm:
            self.status.setText(f"Salvo no TXT: {refreshed.txt}. Nenhum arquivo do jogo alterado." if doc.txt else
                                "Salvo no jogo com backup. Reabra o jogo para ver as alterações.")
        if self.godot:
            self.status.setText(f"Salvo no TXT: {refreshed.txt}. A cópia jogável só muda ao importar.")
        if notices:
            self.status.setToolTip("\n".join(notices))
            self.status.setText(self.status.text() + " " + " ".join(notices[1:]))
        return True

    def confirm_leave(self):
        if not self.model.drafts:
            return True
        answer = QMessageBox.question(
            self, "Alterações não salvas", "O que fazer com o rascunho da revisão?",
            QMessageBox.Save | QMessageBox.Discard | QMessageBox.Cancel, QMessageBox.Cancel,
        )
        if answer == QMessageBox.Save:
            return self.save()
        if answer == QMessageBox.Discard:
            self.model.drafts.clear()
            self.proxy.editing_row = None
            self.selection_changed(self.table.currentIndex())
            self.refresh_issues()
            self.save_button.setEnabled(False)
            return True
        return False

    def return_to_import(self):
        if self.rpgm:
            self.window.show_import_after_rpgm_review()
        else:
            self.window.return_from_review()

    def refresh_helper(self):
        state = "external"
        if self.model.doc and self.model.doc.txt is None:
            try:
                state = review_helper_state(self.model.doc.project)
            except (OSError, ValueError):
                pass
        self.helper.setEnabled(state != "external")
        self.helper.setText("Desativar modo de revisão" if state == "on" else "Ativar modo de revisão")
        self.helper.setToolTip("Auxiliar indisponível ou instalado fora do app." if state == "external" else
                               "Abra o jogo e use Shift+R uma vez para iniciar a recarga nativa.")

    def toggle_helper(self):
        if self.model.doc is None or self.model.doc.txt or self.window.review_operations_busy():
            return
        try:
            project = self.model.doc.project
            enabled = review_helper_state(project) == "off"
            message = ("Feche o jogo antes de alterar o modo de revisão. "
                       + ("Ao reabrir, pressione Shift+R uma vez. Continuar?" if enabled else "Remover o auxiliar gerenciado?"))
            if QMessageBox.question(self, "Modo de revisão", message, defaultButton=QMessageBox.No) != QMessageBox.Yes:
                return
            set_review_helper(project, enabled)
            self.status.setText("Modo ativo. Reabra o jogo e pressione Shift+R uma vez." if enabled else "Modo desativado. Reabra o jogo.")
        except (OSError, ValueError) as exc:
            QMessageBox.warning(self, "Modo de revisão", str(exc))
        finally:
            self.refresh_helper()


def choose_issue(parent, doc, issues, seen):
    dialog = QDialog(parent)
    dialog.setWindowTitle("Ocorrências antes de importar")
    dialog.resize(760, 460)
    layout = QVBoxLayout(dialog)
    blockers = [issue for issue in issues if issue.blocking]
    layout.addWidget(QLabel(f"{len(blockers)} bloqueio(s) e {len(issues) - len(blockers)} aviso(s). "
                            "Selecione uma ocorrência para abrir no editor."))
    only_blocking = QCheckBox("Só com bloqueios")
    only_blocking.setVisible(bool(blockers) and len(blockers) < len(issues))
    layout.addWidget(only_blocking)
    table = QListView()
    model = IssueModel(table)
    model.refresh(issues, doc, seen)
    table.setModel(model)
    table.setWordWrap(True)
    layout.addWidget(table)

    def show_blockers(checked):
        model.refresh(blockers if checked else issues, doc, seen)
        table.setCurrentIndex(model.index(0, 0))

    only_blocking.toggled.connect(show_blockers)
    buttons = QDialogButtonBox(QDialogButtonBox.Cancel)
    review = buttons.addButton("Revisar ocorrência", QDialogButtonBox.AcceptRole)
    proceed = buttons.addButton("Aceitar avisos e importar", QDialogButtonBox.ActionRole)
    proceed.setEnabled(not blockers)
    choice = [None]

    def select(index=None):
        row = index.row() if index is not None else table.currentIndex().row()
        if model.items:
            choice[0] = model.items[row] if row >= 0 else model.items[0]
            dialog.accept()

    review.clicked.connect(lambda: select())
    table.doubleClicked.connect(select)
    proceed.clicked.connect(lambda: (choice.__setitem__(0, True), dialog.accept()))
    buttons.rejected.connect(dialog.reject)
    layout.addWidget(buttons)
    return choice[0] if dialog.exec() == QDialog.Accepted else None
