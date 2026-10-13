"""Visual style for the quiet-study desktop interface."""

APP_STYLE = """
QMainWindow, QWidget#appRoot, QDialog, QMessageBox { background: #f6f2ea; color: #272521; }
QWidget { color: #272521; font-family: "Microsoft YaHei UI", "Microsoft YaHei"; font-size: 14px; }
QFrame#sidebar { background: #ebe6dc; border-right: 1px solid #ddd5c8; }
QLabel#brand { font-size: 19px; font-weight: 600; color: #273b35; }
QLabel#dialogTitle { font-size: 24px; font-weight: 600; color: #272521; }
QLabel#identityName { font-size: 18px; font-weight: 600; }
QLabel#identityNote, QLabel#subtleLabel, QLabel#evidenceMetadata { color: #706b62; font-size: 12px; }
QLabel#avatar { background: #214d42; color: white; border-radius: 20px; font-size: 20px; font-weight: 600; }
QFrame#settingsCard { background: #fffdf8; border: 1px solid #ddd4c6; border-radius: 10px; }
QLabel#readOnlyValue { background: #f0ebe2; border-radius: 6px; padding: 8px 10px; }
QLabel#keyStatus { background: #e2eee8; color: #315a4d; border-radius: 9px; padding: 3px 8px; font-size: 12px; }
QLabel#infoNotice { background: #eee9df; color: #4f4a43; border-radius: 8px; padding: 10px 12px; font-size: 12px; }
QLabel#feedbackLabel { color: #6f2f2c; min-height: 18px; }
QListWidget { background: transparent; border: none; outline: none; }
QListWidget::item { padding: 9px 8px; border-radius: 6px; }
QListWidget::item:selected { background: #ded6c8; color: #272521; }
QPushButton { border: 1px solid #cfc6b8; border-radius: 7px; padding: 7px 11px; background: #f8f4ed; }
QPushButton:hover { background: #f0e9de; }
QPushButton:disabled { color: #9b9489; background: #eee9e0; border-color: #ded6ca; }
QPushButton#primaryButton { background: #6f2f2c; color: white; border: none; font-weight: 600; padding: 8px 16px; }
QPushButton#primaryButton:hover { background: #7b3834; }
QPushButton#secondaryButton { color: #3f3b35; }
QPushButton#dangerButton { color: #7b302d; border-color: #cfb7b3; background: transparent; }
QPushButton#sendButton { background: #6f2f2c; color: white; border: none; font-weight: 600; }
QPushButton#evidenceToggle, QPushButton#readerButton { border: none; background: transparent; color: #6f2f2c; padding: 2px 0; }
QLineEdit, QComboBox, QTextEdit#traceViewer { background: #fffdf8; border: 1px solid #cec5b7; border-radius: 7px; padding: 7px 9px; selection-background-color: #d9c4b9; }
QLineEdit:focus, QComboBox:focus, QTextEdit#traceViewer:focus { border: 1px solid #6f2f2c; }
QLineEdit:disabled, QComboBox:disabled { color: #91897f; background: #eee9e0; }
QComboBox::drop-down { border: none; width: 24px; }
QComboBox QAbstractItemView { background: #fffdf8; border: 1px solid #cfc6b8; selection-background-color: #ded6c8; selection-color: #272521; }
QCheckBox { spacing: 8px; }
QTextEdit#composer { background: #fffdf8; border: 1px solid #cec5b7; border-radius: 10px; padding: 8px; }
QScrollArea, QScrollArea > QWidget > QWidget { border: none; background: #f6f2ea; }
QFrame#evidenceCard { background: #fbf8f1; border: 1px solid #ddd4c6; border-radius: 8px; }
QLabel#evidenceHeading { color: #54312f; font-weight: 600; }
QLabel#evidenceExcerpt { color: #3f3b35; }
QFrame#userMessage { background: #e9e2d6; border-radius: 10px; padding: 6px; margin-left: 90px; }
QFrame#assistantMessage { padding: 3px; margin-right: 70px; }
QFrame#runStateMessage { background: #f5e7e2; border: 1px solid #dabcb3; border-radius: 8px; }
QFrame#sourceReaderLayer { background: #f6f2ea; border-left: 1px solid #ddd5c8; }
QLabel#runStateTitle { color: #7b302d; font-weight: 600; }
QPushButton#traceButton { border: none; background: transparent; color: #726b61; padding: 2px 0; font-size: 12px; }
QLabel#temporaryAnswer { color: #565149; }
"""
