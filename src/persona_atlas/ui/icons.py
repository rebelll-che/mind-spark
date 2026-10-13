"""Application icon resources shared by desktop windows."""

from pathlib import Path

from PySide6.QtGui import QIcon


ASSET_DIRECTORY = Path(__file__).resolve().parents[1] / "assets"
APPLICATION_ICON_PNG = ASSET_DIRECTORY / "app-icon.png"


def load_application_icon() -> QIcon:
    """Load the checked-in application icon or fail clearly."""

    icon = QIcon(str(APPLICATION_ICON_PNG))
    if icon.isNull():
        raise RuntimeError(f"application icon could not be loaded: {APPLICATION_ICON_PNG}")
    return icon
