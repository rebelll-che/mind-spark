"""Visual style for the quiet-study desktop interface."""

APP_STYLE = """
QMainWindow, QWidget#appRoot { background: #f6f2ea; color: #272521; }
QWidget { font-family: "Microsoft YaHei UI", "Microsoft YaHei"; font-size: 14px; }
QFrame#sidebar { background: #ebe6dc; border-right: 1px solid #ddd5c8; }
QLabel#brand { font-size: 19px; font-weight: 600; color: #273b35; }
QLabel#identityName { font-size: 18px; font-weight: 600; }
QLabel#identityNote, QLabel#subtleLabel, QLabel#evidenceMetadata { color: #706b62; font-size: 12px; }
QLabel#avatar { background: #214d42; color: white; border-radius: 20px; font-size: 20px; font-weight: 600; }
QListWidget { background: transparent; border: none; outline: none; }
QListWidget::item { padding: 9px 8px; border-radius: 6px; }
QListWidget::item:selected { background: #ded6c8; color: #272521; }
QPushButton { border: 1px solid #cfc6b8; border-radius: 7px; padding: 7px 11px; background: #f8f4ed; }
QPushButton:hover { background: #f0e9de; }
QPushButton#sendButton { background: #6f2f2c; color: white; border: none; font-weight: 600; }
QPushButton#evidenceToggle, QPushButton#readerButton { border: none; background: transparent; color: #6f2f2c; padding: 2px 0; }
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
