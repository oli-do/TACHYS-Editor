import json
import os
import uuid
import webbrowser
import tempfile
from os.path import basename
from pathlib import Path
from typing import Callable

from PySide6.QtGui import QTextCursor, QAction, QTextCharFormat, QKeySequence, QWindow
from PySide6.QtWidgets import QMainWindow, QMenu, QMessageBox, QFileDialog, QProgressDialog
from PySide6.QtCore import Qt, QTimer, SignalInstance, Slot, QEvent

from tachys_editor.ui.editor import TachysEditor
from tachys_editor.ui.docks import BottomDock
from tachys_editor.core.change_tracker import ChangeTracker
from tachys_editor.core.parser import TachysParser
from tachys_editor.core.transformers.leiden_plus_epidoc import LeidenPlusTransformer
from tachys_editor.core.transformers.epidoc_leiden_plus import EpiDocTransformer
from tachys_editor.core.transformers.tei_builder import TEIBuilder
from tachys_editor.core.transformers.epidoc_html import EpiDoc2HTML
from tachys_editor.core.ai import AIManager
from tachys_editor.core.update import Updater
from tachys_editor.shared.settings import tracking_dir, settings_mgr, app_name, get_screen_metrics, __version__
from tachys_editor.shared.objects import parser
from tachys_editor.shared.transformer_helper import validate_epidoc_tei
from tachys_editor.shared.warnings import warn_os_error, warn_permission_error
from tachys_editor.ui.preferences import PreferencesDialog
from tachys_editor.ui.usability.apparatus import ApparatusCreatorDialog
from tachys_editor.core.transformers.html_docx import HTML2Docx


class TachysEditorWindow(QMainWindow):
    def __init__(self):
        super().__init__()
        screen_metrics = get_screen_metrics()
        self.resize(screen_metrics['window_width'], screen_metrics['window_height'])
        self._visibility_connected = False
        self.parser = TachysParser()
        self.lp_transformer = LeidenPlusTransformer()
        self.ed_transformer = EpiDocTransformer()
        self.html_transformer = EpiDoc2HTML()
        self.docx_transformer = HTML2Docx(self)
        self.tei_builder = TEIBuilder()
        self.tracker = ChangeTracker(tracking_dir)
        self.ai_mgr = AIManager()
        self.timer = QTimer()
        self.progress_dialog = None
        # Settings
        self.saving_enabled = True
        self.imported_change_log = None
        self.original_text = ''
        self.xml_origin = ''
        # Initialize Editor
        self.editor = TachysEditor()
        self.setCentralWidget(self.editor)
        self.file_dialog = QFileDialog()
        self.msg = QMessageBox()
        self.file_path = ''
        self.file_id = None
        # Docks and Dialogs
        self.bottom_dock = BottomDock(self.editor)
        self.addDockWidget(Qt.DockWidgetArea.BottomDockWidgetArea, self.bottom_dock)
        self.editor.debug_worker.signal_error_info.connect(self.bottom_dock.on_problems_received)
        self.preferences_dialog = PreferencesDialog()
        self.apparatus_creator_dialog = ApparatusCreatorDialog()
        # Menus
        self.menubar = self.menuBar()
        self.init_ui()
        self.action_track_changes = self.get_menu_action(self.menubar, 'Track Changes')
        self.action_view_changes = self.get_menu_action(self.menubar, 'View Changes')
        # New File
        if settings_mgr.editor.last_file_:
            self.open_file(settings_mgr.editor.last_file_)
        else:
            self.new_file()
        # Signals
        self.editor.debug_worker.signal_progress.connect(self.update_progress_dialog)

    def get_menu_action(self, parent, action_name: str) -> QAction:
        for action in parent.actions():
            if action.text() == action_name:
                return action
            if action.menu():
                try:
                    return self.get_menu_action(action.menu(), action_name)
                except KeyError:
                    pass
        raise KeyError(f'get_menu_action: Did not find {action_name} in menu.')

    @staticmethod
    def set_checked_no_signal(action, checked: bool):
        action.blockSignals(True)
        action.setChecked(checked)
        action.blockSignals(False)

    def init_ui(self):
        shortcuts = settings_mgr.editor.shortcuts
        self.set_cursor_position(3, 3)
        # File Menu
        file_menu = self.menubar.addMenu('File')
        self.add_menu_action(file_menu, 'New', self.new_file, QKeySequence.StandardKey.New)
        self.add_menu_action(file_menu, 'Open', lambda: self.open_file(), QKeySequence.StandardKey.Open)
        self.add_menu_action(file_menu, 'Save', lambda: self.save_file(False, self.create_leiden_file()), QKeySequence.StandardKey.Save)
        self.add_menu_action(file_menu, 'Save As', lambda: self.save_file(True, self.create_leiden_file()), QKeySequence.StandardKey.SaveAs)
        self.add_menu_action(file_menu, 'Export to XML', lambda: self.export_to_xml(True), 'Ctrl+E')
        self.add_menu_action(file_menu, 'Export to TXT', self.export_to_txt, 'Ctrl+Shift+E')
        # Edit Menu
        edit_menu = self.menubar.addMenu('Edit')
        edit_menu.setToolTipsVisible(True)
        self.add_menu_action(edit_menu, 'Undo', self.editor.undo, QKeySequence.StandardKey.Undo)
        self.add_menu_action(edit_menu, 'Redo', self.editor.redo, QKeySequence.StandardKey.Redo)
        QMenu.addSeparator(edit_menu)
        self.add_menu_action(edit_menu, 'Cut', self.editor.cut, QKeySequence.StandardKey.Cut)
        self.add_menu_action(edit_menu, 'Copy', self.editor.copy, QKeySequence.StandardKey.Copy)
        self.add_menu_action(edit_menu, 'Paste', self.editor.paste, QKeySequence.StandardKey.Paste)
        self.add_menu_action(edit_menu, 'IntelliPaste', self.editor.paste_greek, shortcuts.intelliPaste, tooltip='Intelligent Pasting featuring automatic conversions for Greek text')
        QMenu.addSeparator(edit_menu)
        self.add_menu_action(edit_menu, 'Find and Replace', self.editor.find_and_replace, QKeySequence.StandardKey.Find)
        # Insert Menu
        insert_menu = self.menubar.addMenu('Insert')
        submenu_apparatus = QMenu('Apparatus', self)
        self.add_menu_action(submenu_apparatus, 'Open Apparatus Creator...', self.show_apparatus_creator_dialog)
        self.add_menu_action(submenu_apparatus, 'Alternate Reading', lambda: self.insert_str('<:{text}|alt|:>'), shortcuts.alternate_reading)
        self.add_menu_action(submenu_apparatus, 'Alternate Reading (multiple)', lambda: self.insert_str('<:{text}||alt||α|β:>'))
        self.add_menu_action(submenu_apparatus, 'Editorial Correction', lambda: self.insert_str('<:{text}|ed|:>'), shortcuts.editorial_correction)
        self.add_menu_action(submenu_apparatus, 'Editorial Correction (multiple)', lambda: self.insert_str('<:{text}||ed||α|β:>'))
        self.add_menu_action(submenu_apparatus, 'Orthographic Regularization', lambda: self.insert_str('', 'reg'), shortcuts.orthographic_regularization)
        self.add_menu_action(submenu_apparatus, 'Orthographic Regularization (multiple)', lambda: self.insert_str('<:α|β||reg||{text}:>'))
        self.add_menu_action(submenu_apparatus, 'Scribal Correction', lambda: self.insert_str('<:{text}|subst|:>'), shortcuts.scribal_correction)
        self.add_menu_action(submenu_apparatus, 'Spelling Correction', lambda: self.insert_str('<:|corr|{text}:>'), shortcuts.spelling_correction)
        insert_menu.addMenu(submenu_apparatus)
        submenu_diacriticals = QMenu('Diacritics (Leiden+)', self)
        self.add_menu_action(submenu_diacriticals, 'Acute', lambda: self.insert_str(' {text}(´)'), shortcuts.acute)
        self.add_menu_action(submenu_diacriticals, 'Asper', lambda: self.insert_str(' {text}( ῾)'), shortcuts.asper)
        self.add_menu_action(submenu_diacriticals, 'Circumflex', lambda: self.insert_str(' {text}(^)'), shortcuts.circumflex)
        self.add_menu_action(submenu_diacriticals, 'Diaresis', lambda: self.insert_str(' {text}(¨)'), shortcuts.diaresis)
        self.add_menu_action(submenu_diacriticals, 'Grave', lambda: self.insert_str(' {text}(`)'), shortcuts.grave)
        self.add_menu_action(submenu_diacriticals, 'Lenis', lambda: self.insert_str(' {text}( ᾿)'), shortcuts.lenis)
        insert_menu.addMenu(submenu_diacriticals)
        submenu_diacriticals_unicode = QMenu('Diacritics (Unicode)', self)
        self.add_menu_action(submenu_diacriticals_unicode, 'Circumflex', lambda: self.insert_str('{text}\u0342'))
        self.add_menu_action(submenu_diacriticals_unicode, 'Iota subscript', lambda: self.insert_str('{text}\u0345'))
        insert_menu.addMenu(submenu_diacriticals_unicode)
        submenu_supplied_parallel = QMenu('Supplied Parallel', self)
        self.add_menu_action(submenu_supplied_parallel, 'reason="undefined"', lambda: self.insert_str('|_{text}_|'))
        self.add_menu_action(submenu_supplied_parallel, 'reason="lost"', lambda: self.insert_str('_[{text}]_'))
        insert_menu.addMenu(submenu_supplied_parallel)
        submenu_symbols = QMenu('Symbols', self)
        sub2menu_critical_symbols = QMenu('Critical Symbols', self)
        self.add_menu_action(sub2menu_critical_symbols, 'Asteriskos', lambda: self.insert_str('*asteriskos*'))
        self.add_menu_action(sub2menu_critical_symbols, 'Antisigma', lambda: self.insert_str('*antisigma*'))
        self.add_menu_action(sub2menu_critical_symbols, 'Downwards Anchora', lambda: self.insert_str('*downwards-ancora*'))
        self.add_menu_action(sub2menu_critical_symbols, 'Upwards Anchora', lambda: self.insert_str('*upwards-ancora*'))
        self.add_menu_action(sub2menu_critical_symbols, 'Antisigma Periestigmene / Dotted Antisigma', lambda: self.insert_str('*antisigma-periestigmene*'))
        self.add_menu_action(sub2menu_critical_symbols, 'Chi Periestigmenon / Dotted Chi', lambda: self.insert_str('*chi-periestigmenon*'))
        self.add_menu_action(sub2menu_critical_symbols, 'Diple', lambda: self.insert_str('*diple*'))
        self.add_menu_action(sub2menu_critical_symbols, 'Diple Obelismene', lambda: self.insert_str('*diple-obelismene*'))
        self.add_menu_action(sub2menu_critical_symbols, 'Diple Periestigmene / Dotted Diple', lambda: self.insert_str('*diple-periestigmene*'))
        self.add_menu_action(sub2menu_critical_symbols, 'Obelos', lambda: self.insert_str('*obelos*'))
        self.add_menu_action(sub2menu_critical_symbols, 'Dotted Obelos', lambda: self.insert_str('*dotted-obelos*'))
        self.add_menu_action(sub2menu_critical_symbols, 'Reverse Dotted Obelos', lambda: self.insert_str('*reverse-dotted-obelos*'))
        submenu_symbols.addMenu(sub2menu_critical_symbols)
        sub2menu_crosses = QMenu('Crosses', self)
        self.add_menu_action(sub2menu_crosses, 'Simple Cross', lambda: self.insert_str('*stauros*'))
        self.add_menu_action(sub2menu_crosses, 'Rho Cross', lambda: self.insert_str('*rho-cross*'))
        self.add_menu_action(sub2menu_crosses, 'Chi-Rho Cross', lambda: self.insert_str('*chirho*'))
        submenu_symbols.addMenu(sub2menu_crosses)
        sub2menu_strokes = QMenu('Strokes, Fillers, Dots, Checks', self)
        self.add_menu_action(sub2menu_strokes, 'Dash', lambda: self.insert_str('*dash*'))
        self.add_menu_action(sub2menu_strokes, 'Filler Stroke', lambda: self.insert_str('*filler(extension)*'))
        self.add_menu_action(sub2menu_strokes, 'Filler Diple', lambda: self.insert_str('*filler(diple)*'))
        self.add_menu_action(sub2menu_strokes, 'Slanting Stroke', lambda: self.insert_str('*slanting-stroke*'))
        self.add_menu_action(sub2menu_strokes, 'Reverse Slanting Stroke / Backslash', lambda: self.insert_str('*backslash*'))
        self.add_menu_action(sub2menu_strokes, 'Double Slanting Stroke', lambda: self.insert_str('*double-slanting-stroke*'))
        self.add_menu_action(sub2menu_strokes, 'Double Vertical Bar', lambda: self.insert_str('*double-vertical-bar*'))
        self.add_menu_action(sub2menu_strokes, 'Long Vertical Bar', lambda: self.insert_str('*long-vertical-bar*'))
        self.add_menu_action(sub2menu_strokes, 'Swungdash', lambda: self.insert_str('*swungdash*'))
        self.add_menu_action(sub2menu_strokes, 'Guide Dot', lambda: self.insert_str('*guide-dot*'))
        self.add_menu_action(sub2menu_strokes, 'Dot', lambda: self.insert_str('*dot*'))
        self.add_menu_action(sub2menu_strokes, 'Check', lambda: self.insert_str('*check*'))
        self.add_menu_action(sub2menu_strokes, 'Filled Circle', lambda: self.insert_str('*filled-circle*'))
        submenu_symbols.addMenu(sub2menu_strokes)
        sub2menu_scribal_punctuation = QMenu('Scribal Punctuation', self)
        self.add_menu_action(sub2menu_scribal_punctuation, 'Apostrophe', lambda: self.insert_str('*apostrophe*'))
        self.add_menu_action(sub2menu_scribal_punctuation, 'Diastole', lambda: self.insert_str('*diastole*'))
        self.add_menu_action(sub2menu_scribal_punctuation, 'Hypodiastole', lambda: self.insert_str('*hypodiastole*'))
        self.add_menu_action(sub2menu_scribal_punctuation, 'High Point / Ano-Stigme', lambda: self.insert_str('*high-punctus*'))
        self.add_menu_action(sub2menu_scribal_punctuation, 'Mid Point / Interpunct / Mese-Stigme', lambda: self.insert_str('*middot*'))
        self.add_menu_action(sub2menu_scribal_punctuation, 'Low Point / Kato-Stigme / Hypo-Stigme', lambda: self.insert_str('*low-punctus*'))
        self.add_menu_action(sub2menu_scribal_punctuation, 'Dipunct / Dicolon', lambda: self.insert_str('*dipunct*'))
        self.add_menu_action(sub2menu_scribal_punctuation, 'Tripunct', lambda: self.insert_str('*tripunct*'))
        self.add_menu_action(sub2menu_scribal_punctuation, 'Tetrapunct', lambda: self.insert_str('*tripunct*'))
        submenu_symbols.addMenu(sub2menu_scribal_punctuation)
        sub2menu_magic = QMenu('Magic and Monogram', self)
        self.add_menu_action(sub2menu_magic, 'Charakteres', lambda: self.insert_str('*charakteres*'))
        self.add_menu_action(sub2menu_magic, 'Magical Symbol', lambda: self.insert_str('*magical-symbol*'))
        self.add_menu_action(sub2menu_magic, 'Monogram', lambda: self.insert_str('*monogram*'))
        self.add_menu_action(sub2menu_magic, 'Paraphe', lambda: self.insert_str('*paraphe*'))
        submenu_symbols.addMenu(sub2menu_magic)
        sub2menu_deco = QMenu('Decoration', self)
        self.add_menu_action(sub2menu_deco, 'Decorative X', lambda: self.insert_str('*x*'))
        self.add_menu_action(sub2menu_deco, 'Series of Decorative Xs', lambda: self.insert_str('*xs*'))
        self.add_menu_action(sub2menu_deco, 'Drawing', lambda: self.insert_str('#drawing '))
        submenu_symbols.addMenu(sub2menu_deco)
        sub2menu_unclear = QMenu('Unclear, Unintelligible, Undefined', self)
        self.add_menu_action(sub2menu_unclear, 'Tachygraphic Marks', lambda: self.insert_str('*tachygraphic-marks*'))
        self.add_menu_action(sub2menu_unclear, 'Unintelligible', lambda: self.insert_str('*unintelligible*'))
        self.add_menu_action(sub2menu_unclear, 'Undefined', lambda: self.insert_str('*undefined*'))
        submenu_symbols.addMenu(sub2menu_unclear)
        insert_menu.addMenu(submenu_symbols)
        submenu_num_characters = QMenu('Numerical Characters', self)
        self.add_menu_action(submenu_num_characters, '1/2', lambda: self.insert_str('𐅵'))
        self.add_menu_action(submenu_num_characters, '2/3', lambda: self.insert_str('𐅷'))
        self.add_menu_action(submenu_num_characters, '3/4', lambda: self.insert_str('𐅸'))
        self.add_menu_action(submenu_num_characters, 'Stigma (small)', lambda: self.insert_str('ϛ'))
        self.add_menu_action(submenu_num_characters, 'Stigma (capital)', lambda: self.insert_str('Ϛ'))
        self.add_menu_action(submenu_num_characters, 'Koppa (small)', lambda: self.insert_str('ϙ'))
        self.add_menu_action(submenu_num_characters, 'Sampi (small)', lambda: self.insert_str('ϡ'))
        self.add_menu_action(submenu_num_characters, "Numeral Tick", lambda: self.insert_str(" '"))
        insert_menu.addMenu(submenu_num_characters)
        submenu_langs = QMenu('Non-default Language', self)
        self.add_menu_action(submenu_langs, 'Arabic', lambda: self.insert_str('~|{text}|~ar '))
        self.add_menu_action(submenu_langs, 'Coptic', lambda: self.insert_str('~|{text}|~cop '))
        self.add_menu_action(submenu_langs, 'Demotic', lambda: self.insert_str('~|{text}|~egy-Egyd '))
        self.add_menu_action(submenu_langs, 'Greek', lambda: self.insert_str('~|{text}|~grc '))
        self.add_menu_action(submenu_langs, 'Latin', lambda: self.insert_str('~|{text}|~la '))
        QMenu.addSeparator(submenu_langs)
        self.add_menu_action(submenu_langs, 'Greek in Latin script', lambda: self.insert_str('~|{text}|~grc-Latn '))
        self.add_menu_action(submenu_langs, 'Latin in Greek script', lambda: self.insert_str('~|{text}|~la-Grek '))
        self.add_menu_action(submenu_langs, 'Coptic in Greek script', lambda: self.insert_str('~|{text}|~cop-Grek '))
        insert_menu.addMenu(submenu_langs)
        QMenu.addSeparator(insert_menu)
        self.add_menu_action(insert_menu, 'Deletion', self.editor.insert_deletion, shortcuts.deletion)
        self.add_menu_action(insert_menu, 'Numeral', self.editor.insert_numeral, shortcuts.numeral)
        self.add_menu_action(insert_menu, 'Paragraphos', lambda: self.insert_str('----'), shortcuts.paragraphos)
        self.add_menu_action(insert_menu, 'Forked Paragraphos', lambda: self.insert_str('>---'), shortcuts.forked_paragraphos)
        self.add_menu_action(insert_menu, 'Supralinear Stroke', self.editor.insert_supralinear_stroke, shortcuts.supralinear_stroke)
        self.add_menu_action(insert_menu, 'Supralinear Stroke alt.', lambda: self.insert_str('¯'), shortcuts.supralinear_stroke_alt)
        self.add_menu_action(insert_menu, 'Handshift', lambda: self.insert_str('$m2 '), shortcuts.handshift)
        self.add_menu_action(insert_menu, 'Underdot', self.editor.insert_underdot, shortcuts.underdot)
        self.add_menu_action(insert_menu, 'EpiDoc XML', lambda: self.insert_str('§§'))
        # View Menu
        view_menu = self.menuBar().addMenu('View')
        submenu_zoom = QMenu('Zoom')
        submenu_zoom.setToolTipsVisible(True)
        self.add_menu_action(submenu_zoom, 'Zoom In', self.editor.zoomIn, shortcuts.zoom_in, tooltip='Alternatively: Ctrl+Mousewheel Up')
        self.add_menu_action(submenu_zoom, 'Zoom Out', self.editor.zoomOut, shortcuts.zoom_out, tooltip='Alternatively: Ctrl+Mousewheel Down')
        view_menu.addMenu(submenu_zoom)
        self.add_menu_action(view_menu, 'Problems', lambda: self.bottom_dock.setVisible(True))
        self.add_menu_action(view_menu, 'Preview (HTML)', lambda: self.export_to_html(True))
        self.add_menu_action(view_menu, 'Preview (DOCX)', self.export_to_docx)
        # Settings Menu
        settings_menu = self.menuBar().addMenu('Settings')
        self.add_menu_action(settings_menu, 'Preferences', lambda: self.preferences_dialog.show())
        # Changes Menu
        changes_menu = self.menubar.addMenu('Changes')
        if not settings_mgr.general.feature_track_changes_:
            changes_menu.menuAction().setVisible(False)
        changes_menu.setToolTipsVisible(True)
        track_changes_action = self.add_menu_action(changes_menu, 'Track Changes', lambda checked: self.start_tracking(checked), tooltip='Sets your current Leiden+ text as a reference and tracks changes')
        track_changes_action.setCheckable(True)
        import_change_log_action = self.add_menu_action(changes_menu, 'Import Change Log', lambda checked: self.import_change_log(checked), tooltip='Import an external change log')
        import_change_log_action.setCheckable(True)
        view_changes_action = self.add_menu_action(changes_menu, 'View Changes', lambda checked: self.view_changes(checked), tooltip='Shows changes, prioritizes imported change logs')
        view_changes_action.setCheckable(True)
        self.add_menu_action(changes_menu, 'Export Change Log', self.export_change_log, tooltip='Export your changes to a file')
        self.add_menu_action(changes_menu, 'Reset Git', self.reset_git, tooltip='Resets all tracked files')
        # Help Menu
        help_menu = self.menubar.addMenu('Help')
        self.add_menu_action(help_menu, 'Leiden+ Documentation', lambda: self.show_in_web('https://papyri.info/docs/leiden_plus'))
        self.add_menu_action(help_menu, 'Sigla, Special Characters, Scribal Punctuation, Glyphs', lambda: self.show_in_web('https://github.com/papyri/site-docs/blob/master/gtypes.md'))
        self.add_menu_action(help_menu, 'EpiDoc Guidelines', lambda: self.show_in_web('https://epidoc.stoa.org/gl/latest/'))
        QMenu.addSeparator(help_menu)
        self.add_menu_action(help_menu, 'About TACHYS Editor', lambda: QMessageBox.information(self, f'About TACHYS Editor', f'TACHYS Editor v{__version__}\nCopyright © 2026 Oliver Donath\nThis software is licensed under the terms and conditions of PolyForm Noncommercial 1.0.0.'))
        self.add_menu_action(help_menu, 'Check for Updates...', lambda: Updater().check_for_update(True, True))
        self.menubar.addMenu(help_menu)

    def show_apparatus_creator_dialog(self):
        result = self.apparatus_creator_dialog.exec_()
        if result:
            self.insert_str(self.apparatus_creator_dialog.get_raw_text())

    @staticmethod
    def show_in_web(url):
        webbrowser.open(url)

    def get_tracked_file_name(self):
        return str(self.file_id) + '_' + basename(self.file_path)

    def reset_git(self):
        msg = QMessageBox.warning(self, 'Reset Git',
                                  'Be aware that this action will fully reset your change tracking for all files!',
                                  buttons=QMessageBox.StandardButton.Ok | QMessageBox.StandardButton.Cancel)
        if msg == QMessageBox.StandardButton.Ok:
            if self.tracker.active:
                self.set_checked_no_signal(self.action_track_changes, False)
            self.tracker.reset_git()
            return True
        else:
            return False

    def start_tracking(self, checked):
        if checked:
            if not self.file_path:
                if not self.save_file(True, self.create_leiden_file()):
                    self.set_checked_no_signal(self.action_track_changes, False)
                    return
            self.tracker.active = True
            self.tracker.write_changes(self.get_tracked_file_name(), self.editor.toPlainText())
            self.tracker.commit_changes(self.get_tracked_file_name())
        else:
            msg = QMessageBox.warning(self, 'Reset Change Tracking', 'Be aware that this action will fully reset your change tracking for this file!', buttons=QMessageBox.StandardButton.Ok | QMessageBox.StandardButton.Cancel)
            if msg == QMessageBox.StandardButton.Ok:
                self.tracker.stop_tracking(self.get_tracked_file_name())
                self.set_checked_no_signal(self.action_track_changes, False)
            else:
                self.set_checked_no_signal(self.action_track_changes, True)

    def export_change_log(self):
        if self.tracker.active and self.saving_enabled:
            self.save_file(False, self.create_leiden_file())
            path, _ = self.file_dialog.getSaveFileName(filter='*.leiden_changelog.json *.txt')
            if path:
                suffixes = Path(path).suffixes
                with open(path, 'w', encoding='utf-8') as f:
                    if suffixes[0] == '.leiden_changelog':
                        json.dump(self.tracker.parse_word_diff(self.get_tracked_file_name()), f)
                    else:
                        self.tracker.write_change_log(path, self.get_tracked_file_name())

    def import_change_log(self, checked):
        if checked:
            path, _ = self.file_dialog.getOpenFileName(filter='*.leiden_changelog.json')
            if path:
                with open(path, 'r', encoding='utf-8') as f:
                    self.imported_change_log = json.load(f)['diffs']
            else:
                self.get_menu_action(self.menubar, 'Import Change Log').setChecked(False)
        else:
            self.imported_change_log = None

    def view_changes(self, checked):
        scrollbar = self.editor.verticalScrollBar()
        scroll_position = scrollbar.value()
        if checked:
            if self.tracker.active or self.imported_change_log:
                if self.file_path:
                    self.original_text = ''
                    self.save_file(False, self.create_leiden_file())
                else:
                    self.original_text = self.editor.toPlainText()
                self.saving_enabled = False
                if not self.imported_change_log:
                    diffs = self.tracker.parse_word_diff(self.get_tracked_file_name())['diffs']
                else:
                    diffs = self.imported_change_log
                self.editor.show_changes(diffs)
            else:
                self.action_view_changes.setChecked(False)
        else:
            self.editor.setCurrentCharFormat(QTextCharFormat())
            if self.file_path:
                self.open_file(self.file_path)
                self.editor.continue_debugging()
                self.saving_enabled = True
            else:
                self.editor.setPlainText(self.original_text)
                self.editor.continue_debugging()
        scrollbar.setValue(scroll_position)

    def export_to_txt(self):
        text = self.editor.toPlainText()
        self.save_file(True, text, '*.txt')

    def export_to_html(self, save_file: bool=True):
        xml = self.export_to_xml(False)
        html_out = self.html_transformer.transform(xml)
        if save_file:
            if settings_mgr.general.temporary_html_preview:
                with tempfile.NamedTemporaryFile('w', suffix='.html', delete=False, encoding='utf-8') as f:
                    f.write(html_out)
                    temp_file_name = f.name
                webbrowser.open('file://' + os.path.abspath(temp_file_name))
                self.timer.singleShot(5000, lambda: os.remove(temp_file_name))
            else:
                file = self.save_file(True, html_out, '*.html')
                webbrowser.open('file://' + file)
            return html_out
        else:
            return html_out

    def export_to_docx(self):
        path, _ = self.file_dialog.getOpenFileName(filter='*.docx')
        if path:
            html = self.export_to_html(False)
            self.docx_transformer.convert(html, path)

    @Slot(int)
    def update_progress_dialog(self, percentage: int):
        if isinstance(self.progress_dialog, QProgressDialog) and self.progress_dialog.isVisible():
            self.progress_dialog.setValue(percentage)

    def export_to_xml(self, save_file: bool=True):
        if self.editor.debug_worker.is_running or self.editor.debug_timer.isActive():
            self.progress_dialog = QProgressDialog()
            self.progress_dialog.setWindowTitle("Processing")
            self.progress_dialog.setLabelText('Please wait while your Leiden+ code is being processed...')
            self.progress_dialog.setCancelButton(None)
            self.progress_dialog.setWindowFlags(Qt.WindowType.Dialog |
                                                Qt.WindowType.WindowTitleHint |
                                                Qt.WindowType.CustomizeWindowHint)
            self.progress_dialog.setWindowModality(Qt.WindowModality.ApplicationModal)
            self.progress_dialog.setAutoClose(True)
            self.progress_dialog.exec()
        if self.editor.debug_worker.errors:
            QMessageBox.critical(self, 'Unhandled Leiden+ Errors', 'There are unhandled Leiden+ errors. '
                                                                   'Export aborted.')
            return None
        xml_lines = [line[1] for line in sorted(self.editor.debug_worker.xml_lines.items())]
        inner_body = '\n'.join(xml_lines) + '</div>'
        if self.xml_origin:
            xml = self.tei_builder.build_from_origin(inner_body, self.xml_origin)
        else:
            xml = self.tei_builder.build_placeholder(inner_body)
        is_valid_tei, info = validate_epidoc_tei(xml)
        if is_valid_tei:
            if save_file:
                self.save_file(True, xml, '*.xml')
            return xml
        else:
            msg = QMessageBox()
            msg.setWindowTitle('Export Failed')
            error = info[0]
            if 'tag mismatch' in error:
                msg.setText('XML Syntax Error.\n\nThis was likely caused by malformed Leiden+ code that could not be '
                            'recognized as an error. Check your Leiden+ syntax.')
            else:
                msg.setText('XML Syntax Error.\n\nThis was likely caused by a LeidenPlusTransformer bug.')
            msg.setDetailedText(error)
            msg.setIcon(QMessageBox.Icon.Critical)
            msg.exec()
            return None

    def add_menu_action(self, menu: QMenu, action_name: str, action_connector: Callable | None = None, shortcut = None, tooltip: str = ''):
        action = QAction(action_name, self)
        if shortcut:
            action.setShortcut(shortcut)
        if action_connector:
            action.triggered.connect(action_connector)
        if tooltip:
            action.setToolTip(tooltip)
        menu.addAction(action)
        return action

    def insert_str(self, string: str, sender: str = ''):
        cursor = self.editor.textCursor()
        cursor.beginEditBlock()
        text = cursor.selectedText()
        if not text:
            text = ''
        if not sender:
            string = string.format(text=text)
        elif sender == 'reg':
            cursor_rect = self.editor.cursorRect()
            cursor_global_pos = self.editor.viewport().mapToGlobal(cursor_rect.bottomLeft())
            string = self.ai_mgr.predict_reg(text, cursor_global_pos)
        cursor.insertText(string)
        if sender == 'reg':
            cursor.movePosition(QTextCursor.MoveOperation.Left, QTextCursor.MoveMode.MoveAnchor, len(text) + 8)
            cursor.select(QTextCursor.SelectionType.WordUnderCursor)
            self.editor.setTextCursor(cursor)
        cursor.endEditBlock()


    def set_cursor_position(self, line, column):
        cursor = self.editor.textCursor()
        cursor.movePosition(QTextCursor.MoveOperation.Start)
        cursor.movePosition(QTextCursor.MoveOperation.Down, QTextCursor.MoveMode.MoveAnchor, line - 1)
        cursor.movePosition(QTextCursor.MoveOperation.Right, QTextCursor.MoveMode.MoveAnchor, column)
        self.editor.setTextCursor(cursor)

    def reset(self):
        self.editor.stop_debugging()
        self.bottom_dock.reset()
        self.progress_dialog = None
        self.editor.clear()
        self.tracker.active = False
        self.set_checked_no_signal(self.action_track_changes, False)
        self.saving_enabled = True
        self.set_checked_no_signal(self.action_view_changes, False)
        self.editor.debug_worker.set_previous_text('')
        self.editor.debug_worker.xml_lines = {}
        self.editor.setReadOnly(False)
        self.editor.continue_debugging()

    def set_new_file_id(self):
        self.file_id = uuid.uuid4()
        print('FILE ID: ', self.file_id)

    def new_file(self):
        self.reset()
        self.editor.appendPlainText(f'<S=.{settings_mgr.editor.default_language}\n<D=.1.fragment<=\n1. \n=>=D>')
        self.set_window_title('New File')
        self.set_cursor_position(3, 3)
        self.file_path = ''
        settings_mgr.editor.last_file_ = ''
        self.set_new_file_id()

    def open_file(self, path=None):
        if not path:
            last_dir_in = settings_mgr.general.last_dir_in_
            if last_dir_in:
                self.file_dialog.setDirectory(last_dir_in)
            path, _ = self.file_dialog.getOpenFileName(filter='*.leiden *.xml')
            settings_mgr.general.last_dir_in_ = os.path.dirname(path)
        if os.path.exists(path):
            file_suffix = Path(path).suffix
            self.reset()
            with open(path, 'r', encoding='utf-8') as file:
                file_content = file.read()
            self.file_path = path
            if file_suffix == '.leiden':
                self.xml_origin = ''
                data = file_content.split('\ue747')
                if data[0] == '0.1.0':
                    file_settings = data[1].split(';')
                    if len(file_settings) >= 1:
                        self.file_id = file_settings[0]
                        if self.tracker.request_active(self.get_tracked_file_name()):
                            self.set_checked_no_signal(self.action_track_changes, True)
                        else:
                            self.set_checked_no_signal(self.action_track_changes, False)
                    text = data[2]
                elif data[0] == file_content:
                    try:
                        json_content = json.loads(file_content)
                        self.file_id = json_content['id']
                        self.xml_origin = json_content['xml_origin']
                        if self.tracker.request_active(self.get_tracked_file_name()):
                            self.set_checked_no_signal(self.action_track_changes, True)
                        else:
                            self.set_checked_no_signal(self.action_track_changes, False)
                        text = json_content['text']
                    except json.JSONDecodeError:
                        self.tracker.request_active(self.get_tracked_file_name())
                        text = file_content
                else:
                    self.tracker.request_active(self.get_tracked_file_name())
                    text = file_content
            else:
                text = self.ed_transformer.transform(Path(path))
                msg = QMessageBox()
                if not text:
                    msg.setIcon(QMessageBox.Icon.Critical)
                    msg.setWindowTitle('Error: XML Conversion failed')
                    msg.setText(f'The conversion to Leiden+ failed due to one or more errors. Please click "Show '
                                f'Details..." for more information.')
                    msg.setDetailedText('\n'.join(self.ed_transformer.errors))
                    msg.exec()
                    return self.new_file()
                elif text and self.ed_transformer.errors:
                    msg.setIcon(QMessageBox.Icon.Warning)
                    msg.setWindowTitle('Error: Unsupported Syntax')
                    msg.setText(f'The Conversion to Leiden+ produced incomplete results due to unsupported syntax. '
                                f'All affected nodes were automatically removed from the Leiden+ code. '
                                f'Please click "Show Details..." for more information.')
                    msg.setDetailedText('\n\n'.join(self.ed_transformer.errors))
                    msg.exec()
                self.xml_origin = path
            self.editor.setPlainText(text)
            self.editor.start_debugging()
            self.set_window_title(path)
            if path == settings_mgr.editor.last_file_:
                cursor = self.editor.textCursor()
                cursor.setPosition(settings_mgr.editor.text_cursor_pos_)
                self.editor.setTextCursor(cursor)
            self.editor.verticalScrollBar().setValue(settings_mgr.editor.scroll_val_)

    def create_leiden_file(self):
        if not self.file_id:
            self.set_new_file_id()
        content = {'version': '0.2.0',
                   'id': str(self.file_id),
                   'xml_origin': self.xml_origin,
                   'text': self.editor.toPlainText()}
        return json.dumps(content)

    def set_window_title(self, path=None):
        if not path:
            self.setWindowTitle(app_name)
        else:
            self.setWindowTitle(f'{app_name} - {path}')

    def save_file(self, show_dialog, text_to_write: str, file_filter='*.leiden'):
        if not self.saving_enabled:
            QMessageBox.warning(self, 'Saving Disabled', 'Due to the current viewing mode, saving is disabled.')
            return None
        if show_dialog or not self.file_path.endswith('.leiden'):
            last_dir_out = settings_mgr.general.last_dir_out_
            if last_dir_out:
                self.file_dialog.setDirectory(last_dir_out)
            path, _ = self.file_dialog.getSaveFileName(filter=file_filter)
            settings_mgr.general.last_dir_out_ = os.path.dirname(path)
        elif file_filter == '*.leiden':
            path = self.file_path
        else:
            return None
        if path:
            try:
                with open(path, 'w', encoding='utf-8') as file:
                    file.write(text_to_write)
                if not file_filter in  ['*.leiden', '*.html']:
                    QMessageBox.information(self, 'Success', f'Successfully wrote {path}.')
            except PermissionError:
                warn_permission_error(self)
            except OSError as e:
                warn_os_error(e, self)
            if file_filter == '*.leiden':
                self.file_path = path
                self.set_window_title(path)
                if self.tracker.active:
                    self.tracker.write_changes(self.get_tracked_file_name(), self.editor.toPlainText())
            return path
        else:
            return None

    def update_settings(self):
        settings_mgr.editor.zoom_level_ = self.editor.get_zoom_level()
        settings_mgr.editor.last_file_ = self.file_path
        settings_mgr.editor.scroll_val_ = self.editor.verticalScrollBar().value()
        settings_mgr.editor.text_cursor_pos_ = self.editor.textCursor().position()
        settings_mgr.write_settings()

    @staticmethod
    def disconnect_signal(signal: SignalInstance):
        try:
            signal.disconnect()
        except (TypeError, RuntimeError):
            pass

    def closeEvent(self, event):
        self.update_settings()
        if self.file_path.endswith('.leiden') and settings_mgr.general.auto_save_on_exit:
            self.save_file(False, self.create_leiden_file())
        self.disconnect_signal(parser.signal_progress)
        self.disconnect_signal(self.editor.debug_worker.signal_progress)
        self.editor.debug_worker.debug_executor.shutdown(wait=False, cancel_futures=True)
        event.accept()

    def changeEvent(self, event: QEvent):
        worker = self.editor.debug_worker
        if event.type() == QEvent.Type.WindowStateChange:
            if self.isMinimized() and not worker.is_running:
                worker.disable()
        elif event.type() == QEvent.Type.ActivationChange:
            if self.isActiveWindow():
                worker.enable()
            elif not self.isMinimized() and not worker.is_running:
                worker.disable()
        super().changeEvent(event)
