import os


os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import QCoreApplication, QEvent

# Match the production compositor before pytest-qt creates any Quick views.
# Changing graphics APIs after the first view is not supported by Qt.
from mind_spark.ui.messages import configure_answer_rendering

configure_answer_rendering()


def pytest_sessionfinish() -> None:
    # pytest-qt schedules widget deletion, but processEvents() alone can leave
    # the last WebEngine views alive until Python shuts down on Windows.
    if QCoreApplication.instance() is not None:
        QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)
