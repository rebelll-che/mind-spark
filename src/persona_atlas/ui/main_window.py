"""The main Persona Atlas desktop window."""

from PySide6.QtWidgets import QMainWindow, QWidget


class MainWindow(QMainWindow):
    """Top-level application window."""

    def __init__(self) -> None:
        super().__init__()
        self.setWindowTitle("Persona Atlas")
        self.setMinimumSize(900, 600)
        self.resize(1200, 800)
        self.setCentralWidget(QWidget(self))
