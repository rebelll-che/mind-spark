from importlib import resources
from pathlib import Path

from PySide6.QtCore import QSize
from PySide6.QtGui import QIcon, QImage


def test_application_icon_assets_are_loadable_at_required_sizes(qapp) -> None:
    package_root = Path(str(resources.files("persona_atlas")))
    png_path = package_root / "assets" / "app-icon.png"
    ico_path = package_root / "assets" / "app-icon.ico"

    assert png_path.is_file()
    image = QImage(str(png_path))
    assert not image.isNull()
    assert image.size() == QSize(512, 512)
    assert image.hasAlphaChannel()

    icon = QIcon(str(ico_path))
    assert not icon.isNull()
    available_sizes = {(size.width(), size.height()) for size in icon.availableSizes()}
    assert {(16, 16), (24, 24), (32, 32), (48, 48), (64, 64), (256, 256)} <= available_sizes
