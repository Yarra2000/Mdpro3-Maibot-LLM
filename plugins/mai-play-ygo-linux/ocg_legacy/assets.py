"""Resolve original static resources, cached outside the watched plugin tree."""
from __future__ import annotations

import hashlib
import json
from pathlib import Path
import tempfile
import threading

from PIL import Image
from ..duel.netguard import guarded_request


ROOT = Path(__file__).resolve().parent
RENDER_LOCK = threading.RLock()


class LegacyAssets:
    def __init__(self, data_dir: Path, static_path: str = ""):
        self.root = data_dir / "ocgbot" / "legacy"
        self.override = Path(static_path).expanduser() if static_path.strip() else None
        self._verified = set()

    def path(self, relative: str) -> Path:
        parts = Path(relative).parts
        if not parts or Path(relative).is_absolute() or ".." in parts:
            raise ValueError("Invalid legacy resource path")
        if self.override is not None and (self.override / relative).is_file():
            return self.override / relative
        bundled = ROOT / "static" / relative
        return bundled if bundled.is_file() else self.root / relative

    def ensure(self, relative: str) -> Path:
        path = self.path(relative)
        if path.is_relative_to(ROOT / "static") or (self.override and path.is_relative_to(self.override)):
            return path
        manifest = json.loads((ROOT / "assets.json").read_text(encoding="utf-8"))
        entry = manifest[relative]
        if path.is_file() and (relative in self._verified or hashlib.sha256(path.read_bytes()).hexdigest() == entry["sha256"]):
            self._verified.add(relative)
            return path
        data = guarded_request(entry["url"], timeout=30, max_bytes=32 * 1024 * 1024)
        if hashlib.sha256(data).hexdigest() != entry["sha256"]:
            raise ValueError("Original resource checksum mismatch: " + relative)
        path.parent.mkdir(parents=True, exist_ok=True)
        with tempfile.NamedTemporaryFile(dir=path.parent, suffix=".part", delete=False) as handle:
            handle.write(data)
            temporary = Path(handle.name)
        try:
            temporary.replace(path)
        finally:
            temporary.unlink(missing_ok=True)
        self._verified.add(relative)
        return path

    def ensure_fonts(self) -> None:
        self.ensure("fonts/msyh.ttc")
        self.ensure("fonts/qmzl.ttf")

    def configure(self) -> None:
        from . import image, fonts, charpic, daily
        image.fontpath = str(self.path("fonts/msyh.ttc"))
        image.font_path = str(self.path("fonts/qmzl.ttf").parent)
        image.background = Image.open(self.path("images/background.png"))
        fonts.font = str(self.path("fonts/qmzl.ttf"))
        fonts.font_init()
        charpic.fontpath = str(self.path("fonts/consola.ttf"))
        daily.image_path = str(self.path("images/daily_xilie.png").parent)
        daily.deck_path = str(self.path("decks/1/1-0.jpg").parent.parent)
        daily.obj = json.loads(self.path("json/daily_card.json").read_text(encoding="utf-8"))

    def render(self, function, *args):
        self.ensure_fonts()
        with RENDER_LOCK:
            self.configure()
            return function(*args)
