"""Sunway: safeguards for image editing (routers/images.py `image_edits`).

Three independent guards, each switched by a plain env var (see env.py for the reasoning and
the measurements behind the defaults):

* `limit_inputs`   - cap how many input images one edit may carry.
* `downscale_*`    - shrink oversized inputs so latency and output size stay bounded.
* `EditAdmission`  - bound how many edits are in flight per pod, with a clear "busy" error.

None of this touches authentication, file ownership or where results are stored; it only
changes what is sent to the editing model and how many requests wait on it.
"""

from __future__ import annotations

import asyncio
import base64
import contextlib
import io
import logging

from fastapi import HTTPException
from PIL import Image, ImageOps

from open_webui.env import (
    IMAGE_EDIT_MAX_CONCURRENCY,
    IMAGE_EDIT_MAX_EDGE,
    IMAGE_EDIT_MAX_INPUT_IMAGES,
    IMAGE_EDIT_QUEUE_TIMEOUT,
)

log = logging.getLogger(__name__)

IMAGE_EDIT_BUSY = 'Image editing is busy right now. Please try again in a minute.'

# Refuse to decode anything bigger than this many pixels. Pillow's own bomb guard only WARNS up
# to roughly twice its default (~89M px); an explicit, lower ceiling means a hostile or corrupt
# upload cannot make this pod allocate gigabytes just to be resized. A 100 MP phone photo is
# rejected; a 48 MP one is not.
MAX_DECODE_PIXELS = 64_000_000


def limit_inputs(images, max_images: int = IMAGE_EDIT_MAX_INPUT_IMAGES):
    """Return `(images, dropped)`, keeping at most `max_images`.

    Order is preserved and the FIRST ones win: the chat flow builds its list newest-message-first
    (`get_images_from_messages`), so the images the user just attached are the ones kept.
    A single image (str) is returned unchanged. `max_images <= 0` disables the cap.
    """
    if not isinstance(images, list) or max_images <= 0 or len(images) <= max_images:
        return images, 0
    return images[:max_images], len(images) - max_images


def dropped_notice(dropped: int, max_images: int = IMAGE_EDIT_MAX_INPUT_IMAGES) -> str | None:
    """User-facing sentence for `limit_inputs`' dropped count, or None when nothing was dropped."""
    if dropped <= 0:
        return None
    noun = 'image was' if dropped == 1 else 'images were'
    return f'Only the {max_images} most recent images were used; {dropped} other {noun} skipped.'


def downscale_data_uri(data_uri: str, max_edge: int = IMAGE_EDIT_MAX_EDGE) -> str:
    """Downscale a `data:image/...;base64,...` URI so its longest edge is <= `max_edge`.

    Returns the input untouched when: scaling is disabled, it is not a raster data URI, the image
    is already small enough, or it cannot be decoded (the model then sees exactly what it saw
    before this guard existed, so a format Pillow cannot read does not newly fail).
    Raises ValueError only for an image over MAX_DECODE_PIXELS.
    """
    if max_edge <= 0 or not isinstance(data_uri, str) or not data_uri.startswith('data:image/'):
        return data_uri

    try:
        header, encoded = data_uri.split(',', 1)
        raw = base64.b64decode(encoded)
        with Image.open(io.BytesIO(raw)) as im:
            # Dimensions come from the header: nothing is decoded until after this check.
            width, height = im.size
            if width * height > MAX_DECODE_PIXELS:
                raise ValueError(f'Image is too large to edit ({width}x{height}).')
            if max(width, height) <= max_edge:
                return data_uri

            original_format = (im.format or '').upper()
            im = ImageOps.exif_transpose(im)  # a rotated phone photo must not come back sideways
            scale = max_edge / max(im.size)
            new_size = (max(1, round(im.width * scale)), max(1, round(im.height * scale)))
            im = im.resize(new_size, Image.LANCZOS)

            out = io.BytesIO()
            if original_format == 'JPEG':
                im.convert('RGB').save(out, format='JPEG', quality=92)
                mime = 'image/jpeg'
            else:
                im.save(out, format='PNG')
                mime = 'image/png'
    except ValueError:
        raise
    except Exception:
        log.warning('Image edit: could not downscale an input image; sending it unchanged', exc_info=True)
        return data_uri

    return f'data:{mime};base64,{base64.b64encode(out.getvalue()).decode("ascii")}'


async def prepare_inputs(images, max_edge: int = IMAGE_EDIT_MAX_EDGE):
    """Downscale one image or a list of them, off the event loop (decode and resize are CPU work)."""
    if max_edge <= 0:
        return images
    if isinstance(images, str):
        return await asyncio.to_thread(downscale_data_uri, images, max_edge)
    if isinstance(images, list):
        return list(await asyncio.gather(*[asyncio.to_thread(downscale_data_uri, img, max_edge) for img in images]))
    return images


class EditAdmission:
    """Bounds concurrent edits. `max_concurrency <= 0` disables the bound entirely."""

    def __init__(self, max_concurrency: int, queue_timeout: float):
        self._semaphore = asyncio.Semaphore(max_concurrency) if max_concurrency > 0 else None
        self._queue_timeout = queue_timeout

    @contextlib.asynccontextmanager
    async def slot(self):
        if self._semaphore is None:
            yield
            return

        try:
            if self._queue_timeout > 0:
                await asyncio.wait_for(self._semaphore.acquire(), self._queue_timeout)
            else:
                await self._semaphore.acquire()
        except asyncio.TimeoutError:
            raise HTTPException(status_code=503, detail=IMAGE_EDIT_BUSY)

        try:
            yield
        finally:
            self._semaphore.release()


edit_admission = EditAdmission(IMAGE_EDIT_MAX_CONCURRENCY, IMAGE_EDIT_QUEUE_TIMEOUT)
