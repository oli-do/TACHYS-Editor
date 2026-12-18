import os
from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QDialog, QTabWidget, QWidget, QHBoxLayout,
    QVBoxLayout, QFormLayout, QCheckBox, QComboBox, QScrollArea,
    QSpinBox, QDialogButtonBox, QLabel, QKeySequenceEdit, QMessageBox, QStyleFactory, QToolButton, QToolTip, QSlider
)
from PySide6.QtGui import QCursor, QFontDatabase, QKeySequence
from PySide6.QtCore import Slot
from ..shared.settings import settings_mgr
from dataclasses import fields


def get_blocked_keys():
    blocked_keys = {}
    standard_keys = {
        QKeySequence.StandardKey.New: 'New',
        QKeySequence.StandardKey.Open: 'Open',
        QKeySequence.StandardKey.Save: 'Save',
        QKeySequence.StandardKey.SaveAs: 'Save As',
        QKeySequence.StandardKey.Copy: 'Copy',
        QKeySequence.StandardKey.Cut: 'Cut',
        QKeySequence.StandardKey.Paste: 'Paste',
        QKeySequence.StandardKey.Find: 'Find',
        QKeySequence.StandardKey.Undo: 'Undo',
        QKeySequence.StandardKey.Redo: 'Redo',
        QKeySequence.StandardKey.SelectAll: 'Select All',
        'Ctrl+E': 'Export to XML',
        'Ctrl+Shift+E': 'Export to TXT'
    }
    for sequence, name in standard_keys.items():
        blocked_keys[QKeySequence(sequence).toString(QKeySequence.SequenceFormat.PortableText)] = name
    return blocked_keys


class PreferencesDialog(QDialog):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.setWindowTitle("Preferences")
        self.resize(600, 500)
        self.blocked_keys = get_blocked_keys()
        self.registered_elements = []
        self.restart_required = False
        main_layout = QVBoxLayout(self)
        self.tabs = QTabWidget()
        self.tabs.addTab(self._create_general_tab(), "General")
        self.tabs.addTab(self._create_appearance_tab(), "Appearance")
        self.tabs.addTab(self._create_editor_tab(), "Editor")
        main_layout.addWidget(self.tabs)
        self.button_box = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel | QDialogButtonBox.StandardButton.Reset
        )
        self.button_box.accepted.connect(self.accept_settings)
        self.button_box.rejected.connect(self.reject)
        reset_button = self.button_box.button(QDialogButtonBox.StandardButton.Reset)
        reset_button.clicked.connect(self.reset)
        main_layout.addWidget(self.button_box)

    def _create_general_tab(self) -> QWidget:
        tab = QWidget()
        layout = QFormLayout(tab)

        self.autosave_check = QCheckBox("Enable auto-save on exit")
        self.autosave_check.setChecked(settings_mgr.general.auto_save_on_exit)
        self.register(self.autosave_check, settings_mgr.general, 'auto_save_on_exit')
        layout.addRow("Auto-Save:", self.autosave_check)

        self.xml_check = QCheckBox("Allow unsupported EpiDoc XML")
        self.xml_check.setChecked(settings_mgr.general.allow_unsupported_tei)
        self.register(self.xml_check, settings_mgr.general, 'allow_unsupported_tei')
        xml_import_layout = self._add_help_icon(
            self.xml_check,
            '<b>Allow unsupported EpiDoc XML</b> enables TACHYS to convert XML yet unsupported by Leiden+ to Leiden++ using EpiDoc Injection '
            'instead of cancelling the conversion with an error or skipping the affected node.')
        layout.addRow("XML Import:", xml_import_layout)

        self.html_check = QCheckBox("Enable temporary HTML Preview files")
        self.html_check.setChecked(settings_mgr.general.temporary_html_preview)
        self.register(self.html_check, settings_mgr.general, 'temporary_html_preview')
        temporary_html_layout = self._add_help_icon(
            self.html_check,
            '<b>Enable temporary HTML Preview files</b> toggles whether HTML files are deleted briefly '
            'after their creation or permanently saved to a directory of your choice.'
        )
        layout.addRow("HTML Preview:", temporary_html_layout)
        return tab

    @staticmethod
    def get_field_title(field_name: str):
        field_name = field_name.replace('_', ' ')
        return field_name.title()

    def _create_appearance_tab(self) -> QWidget:
        tab = QWidget()
        layout = QFormLayout(tab)

        self.window_style_combo = QComboBox()
        self.window_style_combo.addItems(QStyleFactory.keys())
        self.window_style_combo.setCurrentText(settings_mgr.appearance.window_style)
        self.window_style_combo.currentTextChanged.connect(self.set_restart_required_true)
        self.register(self.window_style_combo, settings_mgr.appearance, 'window_style')

        self.theme_combo = QComboBox()
        self.theme_combo.addItems(['Auto', 'Light', 'Dark'])
        self.theme_combo.setCurrentText(settings_mgr.appearance.theme)
        self.theme_combo.currentTextChanged.connect(self.set_restart_required_true)
        self.register(self.theme_combo, settings_mgr.appearance, 'theme')

        self.ui_font_size_spin = QSpinBox()
        self.ui_font_size_spin.setValue(settings_mgr.appearance.ui_font_size)
        self.ui_font_size_spin.setRange(8, 18)
        self.ui_font_size_spin.valueChanged.connect(self.set_restart_required_true)
        self.register(self.ui_font_size_spin, settings_mgr.appearance, 'ui_font_size')

        layout.addRow("Window Style:", self.window_style_combo)
        layout.addRow("Theme:", self.theme_combo)
        layout.addRow("UI Font Size:", self.ui_font_size_spin)
        return tab

    def _add_help_icon(self, widget: QWidget | list[QWidget], help_message: str) -> QHBoxLayout:
        if isinstance(widget, QWidget):
            widget = [widget]
        help_icon = self.style().standardIcon(self.style().StandardPixmap.SP_MessageBoxQuestion)
        help_button = QToolButton(self)
        help_button.setIcon(help_icon)
        help_button.setAutoRaise(True)
        help_button.clicked.connect(lambda: self.on_help_item_clicked(help_message))
        row_container = QHBoxLayout()
        for i in range(len(widget)):
            row_container.addWidget(widget[i])
            row_container.setStretch(i, 0)
        row_container.addWidget(help_button)
        row_container.setStretch(-1, 0)
        return row_container

    @Slot(str)
    def on_help_item_clicked(self, help_message: str):
        QToolTip.showText(QCursor.pos(), help_message)

    def _create_editor_tab(self) -> QWidget:
        tab = QWidget()
        layout = QFormLayout(tab)

        self.font_combo = QComboBox()
        font_families = QFontDatabase.families()
        self.font_combo.addItems(list(font_families))
        self.font_combo.setCurrentText(settings_mgr.editor.font)
        self.font_combo.currentTextChanged.connect(self.set_restart_required_true)
        self.register(self.font_combo, settings_mgr.editor, 'font')
        font_combo_layout = self._add_help_icon(self.font_combo,
                                                'The <b>Font</b> displayed in the editor')
        self.default_language_combo = QComboBox()
        self.default_language_combo.addItems(['grc', 'la', 'cop', 'ar', 'egy-Egyd'])
        self.default_language_combo.setCurrentText(settings_mgr.editor.default_language)
        self.register(self.default_language_combo, settings_mgr.editor, 'default_language')
        default_language_layout = self._add_help_icon(
            self.default_language_combo,
            '<b>Default Language</b> of Leiden+ documents in the editor: grc = Ancient Greek;'
            ' la = Latin; cop = Coptic; ar = Arabic; egy-Egyd = Demotic')
        self.debug_delay_spin = QSpinBox()
        self.debug_delay_spin.setRange(1, 300)
        self.debug_delay_spin.setValue(settings_mgr.editor.debug_delay)
        self.debug_delay_spin.setSuffix(' ms')
        self.register(self.debug_delay_spin, settings_mgr.editor, 'debug_delay')
        debug_delay_layout = self._add_help_icon(self.debug_delay_spin,
                                                 '<b>Debug Delay</b> adds a pause between the user typing '
                                                 'text and the debugging process. Increasing this can reduce '
                                                 'performance issues on weaker systems.')
        self.num_debug_threads_label = QLabel()
        self.num_debug_threads_slider = QSlider(Qt.Orientation.Horizontal)
        self.num_debug_threads_slider.valueChanged.connect(lambda val: self.num_debug_threads_label.setText(str(val)))
        self.num_debug_threads_slider.valueChanged.connect(self.set_restart_required_true)
        self.num_debug_threads_slider.setRange(1, os.cpu_count() - 1)
        self.num_debug_threads_slider.setValue(settings_mgr.editor.num_debug_threads)
        self.register(self.num_debug_threads_slider, settings_mgr.editor, 'num_debug_threads')
        debug_threads_layout = self._add_help_icon([self.num_debug_threads_label, self.num_debug_threads_slider],
                                                   '<b>Debug Threads</b> controls the number of threads '
                                                   'that are used for debugging. Decreasing this will reduce '
                                                   'performance issues and RAM usage on weaker systems but may '
                                                   'significantly slow down TACHYS. Recommended minimum: 3')
        scroll_shortcuts = QScrollArea()
        scroll_shortcuts.setWidgetResizable(True)
        container_widget = QWidget()
        scroll_shortcuts_layout = QFormLayout(container_widget)
        for f in fields(settings_mgr.editor.shortcuts):
            name = f.name
            display_name = self.get_field_title(name)
            label = QLabel(display_name)
            sequence_edit = QKeySequenceEdit()
            sequence_edit.setKeySequence(getattr(settings_mgr.editor.shortcuts, f.name))
            sequence_edit.keySequenceChanged.connect(self.set_restart_required_true)
            self.register(sequence_edit, settings_mgr.editor.shortcuts, f.name)
            scroll_shortcuts_layout.addRow(label, sequence_edit)
        scroll_shortcuts.setWidget(container_widget)

        layout.addRow('Font:', font_combo_layout)
        layout.addRow('Default Language:', default_language_layout)
        layout.addRow("Debug Delay:", debug_delay_layout)
        layout.addRow('Debug Threads:', debug_threads_layout)
        layout.addRow('Shortcuts:', scroll_shortcuts)
        return tab

    def set_restart_required_true(self):
        if not self.restart_required:
            self.restart_required = True

    def register(self, ui_element, target, attribute: str):
        self.registered_elements.append((ui_element, target, attribute))

    def save_settings(self):
        for element in self.registered_elements:
            ui_element, target, attr = element
            if isinstance(ui_element, QSpinBox) or isinstance(ui_element, QSlider):
                setattr(target, attr, ui_element.value())
            elif isinstance(ui_element, QComboBox):
                setattr(target, attr, ui_element.currentText())
            elif isinstance(ui_element, QCheckBox):
                setattr(target, attr, ui_element.isChecked())
            elif isinstance(ui_element, QKeySequenceEdit):
                setattr(target, attr, ui_element.keySequence().toString())
            else:
                print(f'save_settings: {type(ui_element)} is not yet supported.')
        settings_mgr.write_settings()
        if self.restart_required:
            QMessageBox().information(self, "Application Restart Required",
                                    "A restart may be required to apply some settings.")

    def update_ui_values(self):
        for element in self.registered_elements:
            ui_element, target, attr = element
            if isinstance(ui_element, QSpinBox) or isinstance(ui_element, QSlider):
                ui_element.setValue(getattr(target, attr))
            elif isinstance(ui_element, QComboBox):
                ui_element.setCurrentText(getattr(target, attr))
            elif isinstance(ui_element, QCheckBox):
                ui_element.setChecked(getattr(target, attr))
            elif isinstance(ui_element, QKeySequenceEdit):
                ui_element.setKeySequence(getattr(target, attr))
            else:
                print(f'update_ui_values: {type(ui_element)} is not yet supported.')

    def reset(self):
        settings_mgr.reset_user_settings()
        settings_mgr.write_settings()
        self.update_ui_values()

    def accept_settings(self):
        key_sequence_warnings = []
        key_sequences: dict[str, list] = {}
        for element in self.registered_elements:
            ui_element, target, attr = element
            if isinstance(ui_element, QKeySequenceEdit):
                sequence = ui_element.keySequence().toString(QKeySequence.SequenceFormat.PortableText)
                if not sequence:
                    continue
                if sequence in self.blocked_keys:
                    action_name = self.blocked_keys[sequence]
                    default_value = target.__dataclass_fields__[attr].default
                    ui_element.setKeySequence(default_value)
                    key_sequence_warnings.append(f'{self.get_field_title(attr)}: "{sequence}" is reserved for "{action_name}".')
                    sequence = default_value
                if sequence in key_sequences:
                    key_sequences[sequence].append(element)
                else:
                    key_sequences[sequence] = [element]
        for sequence, elements in key_sequences.items():
            if len(elements) == 1:
                continue
            else:
                attrs = []
                for element in elements:
                    ui_element, target, attr = element
                    attrs.append(attr)
                    default_value = target.__dataclass_fields__[attr].default
                    ui_element.setKeySequence(default_value)
                display_attrs = [self.get_field_title(a) for a in attrs]
                key_sequence_warnings.append(f'{", ".join(display_attrs)}: "{sequence}" - duplicates detected.')

        if key_sequence_warnings:
            QMessageBox.warning(self, 'Key Binding Conflicts Detected',
                                f'The following key binding conflicts were resolved by resetting each binding to '
                                f'its default shortcut: \n\n{"\n".join(key_sequence_warnings)}')
        self.save_settings()
        self.close()