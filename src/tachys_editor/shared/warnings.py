from PySide6.QtWidgets import QMessageBox

def warn_permission_error(parent=None):
    QMessageBox.warning(parent, 'Permission Error',
                        'Permission Denied. Make sure that the directory you are writing to is not '
                        'read-only. If you intend to overwrite an existing file, ensure it is not opened '
                        'in another application.')

def warn_os_error(ex: Exception, parent=None):
    QMessageBox.warning(parent, 'OS Error', f'A File system error occured: {ex}')