"""Find the local attachments referenced by the selected Markdown works."""
from pathlib import Path
import posixpath
import re
from urllib.parse import unquote, urlsplit

LINK = re.compile(r"!?\[[^\]\r\n]*\]\(([^)\r\n]+)\)")
HTML_IMAGE = re.compile(r"""<img\b[^>]*\bsrc\s*=\s*["']([^"']+)["'][^>]*>""", re.I)


def local_links(relative: Path, body: str):
    """Yield package-relative file targets, optional fragments and original links."""
    for link in dict.fromkeys(LINK.findall(body) + HTML_IMAGE.findall(body)):
        parsed = urlsplit(link.strip().strip("<>"))
        if parsed.scheme or parsed.netloc or not (parsed.path or parsed.fragment):
            continue
        path = Path(posixpath.normpath((relative.parent / unquote(parsed.path).replace("\\", "/")).as_posix())) if parsed.path else relative
        # Bare expressions such as [x](b) in mathematical text are not files.
        if not path.suffix:
            continue
        if path.is_absolute() or ".." in path.parts:
            raise ValueError(f"Attachment escapes material directory: {link}")
        yield path, unquote(parsed.fragment), link


def collect_assets(documents, roots):
    """Keep attachment locations intact and never pull in unselected works."""
    selected = {relative for relative, _body in documents}
    roots = tuple(Path(root).resolve() for root in roots)
    assets = {}
    for relative, body in documents:
        for path, _fragment, link in local_links(relative, body):
            if path.parts[0] == "works":
                if path not in selected:
                    raise ValueError(f"Link points to a work outside the selection: {link}")
                continue
            found = next((root / path for root in roots if (root / path).is_file() and (root / path).resolve().is_relative_to(root)), None)
            if found is None:
                raise FileNotFoundError(f"Missing attachment in {relative}: {link}")
            assets[path] = found
    return assets
