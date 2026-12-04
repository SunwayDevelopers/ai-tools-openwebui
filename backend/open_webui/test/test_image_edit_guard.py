"""Sunway: tests for the image-editing safeguards (utils/images/edit_guard.py).

Pure unit tests: no network, no model. Images are synthetic and generated in memory. Async is
driven with `asyncio.run` (see conftest.py), so pytest-asyncio is not required.
"""

from __future__ import annotations

import asyncio
import base64
import io

import pytest
from fastapi import HTTPException
from PIL import Image

from open_webui.utils.images.edit_guard import (
    IMAGE_EDIT_BUSY,
    MAX_DECODE_PIXELS,
    EditAdmission,
    downscale_data_uri,
    dropped_notice,
    limit_inputs,
    prepare_inputs,
)


def _data_uri(size, mode='RGB', fmt='PNG', exif_orientation=None, color='red'):
    im = Image.new(mode, size, color)
    out = io.BytesIO()
    kwargs = {}
    if exif_orientation:
        exif = Image.Exif()
        exif[0x0112] = exif_orientation
        kwargs['exif'] = exif
    im.save(out, format=fmt, **kwargs)
    mime = 'image/jpeg' if fmt == 'JPEG' else f'image/{fmt.lower()}'
    return f'data:{mime};base64,{base64.b64encode(out.getvalue()).decode()}'


def _decode(data_uri):
    return Image.open(io.BytesIO(base64.b64decode(data_uri.split(',', 1)[1])))


# ── limit_inputs ────────────────────────────────────────────────────────────


def test_limit_keeps_first_images_newest_first():
    kept, dropped = limit_inputs(['newest', 'older', 'oldest'], 2)
    assert kept == ['newest', 'older']
    assert dropped == 1


def test_limit_leaves_short_lists_and_single_images_alone():
    assert limit_inputs(['a', 'b'], 2) == (['a', 'b'], 0)
    assert limit_inputs('single-image', 2) == ('single-image', 0)


def test_limit_zero_disables_the_cap():
    assert limit_inputs(['a', 'b', 'c', 'd', 'e'], 0) == (['a', 'b', 'c', 'd', 'e'], 0)


def test_notice_is_none_when_nothing_was_dropped():
    assert dropped_notice(0, 4) is None


def test_notice_names_the_cap_and_the_skipped_count():
    assert dropped_notice(2, 4) == 'Only the 4 most recent images were used; 2 other images were skipped.'
    assert dropped_notice(1, 4) == 'Only the 4 most recent images were used; 1 other image was skipped.'


def test_default_cap_is_the_models_limit_of_four():
    from open_webui.env import IMAGE_EDIT_MAX_INPUT_IMAGES

    assert IMAGE_EDIT_MAX_INPUT_IMAGES == 4


# ── downscale_data_uri ──────────────────────────────────────────────────────


def test_large_image_is_scaled_to_the_max_edge_keeping_aspect_ratio():
    out = _decode(downscale_data_uri(_data_uri((2000, 1000)), 1024))
    assert out.size == (1024, 512)


def test_portrait_image_scales_on_its_longest_edge():
    out = _decode(downscale_data_uri(_data_uri((600, 3000)), 1000))
    assert out.size == (200, 1000)


def test_small_image_is_returned_byte_for_byte():
    uri = _data_uri((512, 512))
    assert downscale_data_uri(uri, 1024) is uri


def test_image_exactly_at_the_limit_is_untouched():
    uri = _data_uri((1024, 700))
    assert downscale_data_uri(uri, 1024) is uri


def test_disabled_when_max_edge_is_zero():
    uri = _data_uri((3000, 3000))
    assert downscale_data_uri(uri, 0) is uri


def test_jpeg_stays_jpeg():
    out = downscale_data_uri(_data_uri((3000, 2000), fmt='JPEG'), 1024)
    assert out.startswith('data:image/jpeg;base64,')
    assert _decode(out).format == 'JPEG'


def test_png_with_alpha_keeps_its_alpha_channel():
    out = _decode(downscale_data_uri(_data_uri((3000, 2000), mode='RGBA', color=(255, 0, 0, 128)), 1024))
    assert out.mode == 'RGBA'
    assert out.getpixel((10, 10))[3] == 128


def test_exif_rotation_is_applied_not_lost():
    # Orientation 6 = rotate 90 degrees clockwise when displayed: a 3000x1000 landscape file
    # displays as 1000x3000 portrait, so the scaled result must be portrait.
    out = _decode(downscale_data_uri(_data_uri((3000, 1000), fmt='JPEG', exif_orientation=6), 1000))
    assert out.size[1] > out.size[0]
    assert max(out.size) == 1000


def test_non_image_and_non_data_inputs_pass_through():
    for value in ('https://example.com/a.png', 'file-id-123', 'data:text/plain;base64,aGk='):
        assert downscale_data_uri(value, 1024) == value


def test_undecodable_image_falls_back_to_the_original():
    bad = 'data:image/png;base64,' + base64.b64encode(b'not really a png').decode()
    assert downscale_data_uri(bad, 1024) == bad


def test_image_over_the_decode_ceiling_is_rejected_without_being_decoded():
    # 1-bit mode keeps the in-memory test image tiny while the declared pixel count is huge.
    side = int(MAX_DECODE_PIXELS**0.5) + 100
    with pytest.raises(ValueError, match='too large'):
        downscale_data_uri(_data_uri((side, side), mode='1', color=1), 1024)


def test_prepare_inputs_handles_str_and_list_and_disabled():
    big = _data_uri((2000, 2000))
    small = _data_uri((100, 100))

    single = asyncio.run(prepare_inputs(big, 1024))
    assert _decode(single).size == (1024, 1024)

    many = asyncio.run(prepare_inputs([big, small], 1024))
    assert _decode(many[0]).size == (1024, 1024)
    assert many[1] is small

    assert asyncio.run(prepare_inputs(big, 0)) is big


# ── EditAdmission ───────────────────────────────────────────────────────────


def test_admission_never_exceeds_the_cap():
    gate = EditAdmission(max_concurrency=2, queue_timeout=5)
    state = {'now': 0, 'peak': 0}

    async def work():
        async with gate.slot():
            state['now'] += 1
            state['peak'] = max(state['peak'], state['now'])
            await asyncio.sleep(0.02)
            state['now'] -= 1

    async def main():
        await asyncio.gather(*[work() for _ in range(8)])

    asyncio.run(main())
    assert state['peak'] == 2


def test_waiter_gets_a_clear_busy_error_after_the_timeout():
    gate = EditAdmission(max_concurrency=1, queue_timeout=0.05)

    async def main():
        async with gate.slot():
            with pytest.raises(HTTPException) as exc:
                async with gate.slot():
                    pass
            return exc.value

    err = asyncio.run(main())
    assert err.status_code == 503
    assert err.detail == IMAGE_EDIT_BUSY


def test_slot_is_released_when_the_work_raises():
    gate = EditAdmission(max_concurrency=1, queue_timeout=0.2)

    async def main():
        with pytest.raises(RuntimeError):
            async with gate.slot():
                raise RuntimeError('boom')
        # If the slot leaked, this would time out with a 503.
        async with gate.slot():
            return 'ok'

    assert asyncio.run(main()) == 'ok'


def test_zero_concurrency_disables_the_gate():
    gate = EditAdmission(max_concurrency=0, queue_timeout=0.01)

    async def work():
        async with gate.slot():
            await asyncio.sleep(0.01)

    async def main():
        await asyncio.gather(*[work() for _ in range(20)])

    asyncio.run(main())
