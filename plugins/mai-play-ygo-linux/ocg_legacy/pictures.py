"""Bounded retries and validated, atomic cache writes for public card pictures."""
from __future__ import annotations

import io
import logging
import os
from pathlib import Path
import tempfile
import time
from urllib.error import HTTPError

from PIL import Image

from ..duel import card_images
from ..duel.netguard import UnsafeUrlError, guarded_request

logger = logging.getLogger("mai-play-ygo.ocg-original")
MAX_BYTES = 4 * 1024 * 1024
MAX_PIXELS = 16_000_000
TOTAL_BUDGET = 18.0
ATTEMPTS = 2
BACKUP_CDN = "https://images.ygoprodeck.com/images/cards"


def valid_picture(path: Path) -> bool:
    try:
        if not path.is_file() or not 0 < path.stat().st_size <= MAX_BYTES:
            return False
        with Image.open(path) as image:
            if image.format not in {"JPEG", "PNG", "WEBP"} or min(image.size) < 30 or image.width * image.height > MAX_PIXELS:
                return False
            image.verify()
        # verify() checks structure; load() also catches truncated pixel data.
        with Image.open(path) as image:
            image.load()
        return True
    except (OSError, ValueError, Image.DecompressionBombError):
        return False


def sources(card_id: int) -> tuple[str, ...]:
    primary = card_images.picture_url(card_id)
    # Prerelease IDs belong to a different namespace. Never fetch an unrelated
    # ordinary card with the same temporary number from another database.
    return (primary,) if card_id >= card_images.PRERELEASE_ID_START else (primary, f"{BACKUP_CDN}/{card_id}.jpg")


def fetch_picture(card_id: int, cache: Path, *, timeout: float = 15, request=None) -> Path | None:
    if type(card_id) is not int or not 0 < card_id <= 0x7fffffff:
        return None
    request = request or guarded_request
    destination = card_images.picture_cache_dir(card_id, cache)
    for suffix in (".jpg", ".png"):
        existing = destination / f"{card_id}{suffix}"
        if valid_picture(existing):
            return existing
    deadline = time.monotonic() + TOTAL_BUDGET
    for source_index, url in enumerate(sources(card_id)):
        for attempt in range(1, ATTEMPTS + 1):
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                break
            try:
                raw = request(url, timeout=min(max(float(timeout), .1), 4.0, remaining), max_bytes=MAX_BYTES)
                if not raw or len(raw) > MAX_BYTES:
                    raise ValueError("invalid image size")
                with Image.open(io.BytesIO(raw)) as image:
                    if image.format not in {"JPEG", "PNG", "WEBP"} or min(image.size) < 30 or image.width * image.height > MAX_PIXELS:
                        raise ValueError("invalid image dimensions or format")
                    image.load()
                    # Write genuine JPEG bytes even if the source returned PNG.
                    encoded = io.BytesIO()
                    if image.format == "JPEG":
                        encoded.write(raw)  # Keep original JPEG quality and identity.
                    else:
                        image.convert("RGB").save(encoded, format="JPEG", quality=95)
                if encoded.tell() > MAX_BYTES:
                    raise ValueError("encoded image too large")
            except Exception as exc:
                logger.warning("OCG picture fetch failed card=%s source=%s attempt=%s error=%s status=%s",
                               card_id, source_index + 1, attempt, type(exc).__name__, getattr(exc, "code", "-"))
                if isinstance(exc, UnsafeUrlError) or isinstance(exc, HTTPError) and exc.code not in {408, 429, 500, 502, 503, 504}:
                    break
                if attempt < ATTEMPTS:
                    time.sleep(min(.25, max(0, deadline - time.monotonic())))
                continue
            temporary = None
            try:
                destination.mkdir(parents=True, exist_ok=True)
                # Unique temporary files avoid same-card concurrent draws
                # racing over one shared .part filename.
                with tempfile.NamedTemporaryFile(dir=destination, suffix=".part", delete=False) as handle:
                    temporary = Path(handle.name)
                    handle.write(encoded.getvalue())
                target = destination / f"{card_id}.jpg"
                os.replace(temporary, target)
                logger.info("OCG picture cached card=%s source=%s attempt=%s", card_id, source_index + 1, attempt)
                return target
            except OSError as exc:
                logger.warning("OCG picture cache write failed card=%s error=%s", card_id, type(exc).__name__)
                return None
            finally:
                if temporary is not None:
                    try:
                        temporary.unlink(missing_ok=True)
                    except OSError:
                        logger.warning("OCG picture temporary cleanup failed card=%s", card_id)
    logger.warning("OCG picture unavailable after retries card=%s", card_id)
    return None
