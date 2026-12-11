from importlib import resources
from pathlib import Path

from PySide6.QtGui import QIcon, QImage


def test_application_icon_assets_can_be_loaded(qapp) -> None:
    package_root = Path(str(resources.files("mind_spark")))
    png_path = package_root / "assets" / "app-icon.png"
    ico_path = package_root / "assets" / "app-icon.ico"

    assert not QImage(str(png_path)).isNull()
    assert not QIcon(str(ico_path)).isNull()
