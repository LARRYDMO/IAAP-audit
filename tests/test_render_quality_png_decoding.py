"""PNG decoding regressions against independently defined source pixel arrays."""

from __future__ import annotations

import binascii
import io
import struct
import zlib
from collections import Counter

import pytest
from PIL import Image, ImageFile
from playwright.sync_api import sync_playwright

from a11y_audit.crawler.render_quality import analyze_screenshot_pixels, is_blank_screenshot_bytes


def _chunk(kind: bytes, content: bytes) -> bytes:
    return (
        struct.pack(">I", len(content))
        + kind
        + content
        + struct.pack(">I", binascii.crc32(kind + content))
    )


def _png(
    width: int,
    height: int,
    raw: bytes,
    *,
    bits: int = 8,
    colour: int = 2,
    interlace: int = 0,
    extra: bytes = b"",
) -> bytes:
    return (
        b"\x89PNG\r\n\x1a\n"
        + _chunk(b"IHDR", struct.pack(">IIBBBBB", width, height, bits, colour, 0, 0, interlace))
        + extra
        + _chunk(b"IDAT", zlib.compress(raw))
        + _chunk(b"IEND", b"")
    )


def _paeth(left: int, above: int, upper_left: int) -> int:
    predictor = left + above - upper_left
    distances = [abs(predictor - value) for value in (left, above, upper_left)]
    return (left, above, upper_left)[distances.index(min(distances))]


def _rgb_png(
    pixels: list[tuple[int, int, int]],
    width: int,
    height: int,
    filter_kind: int = 0,
    *,
    interlace: bool = False,
) -> bytes:
    passes = (
        [
            (0, 0, 8, 8),
            (4, 0, 8, 8),
            (0, 4, 4, 8),
            (2, 0, 4, 4),
            (0, 2, 2, 4),
            (1, 0, 2, 2),
            (0, 1, 1, 2),
        ]
        if interlace
        else [(0, 0, 1, 1)]
    )
    encoded = bytearray()
    for start_x, start_y, step_x, step_y in passes:
        prior = b""
        for y in range(start_y, height, step_y):
            row = bytes(
                channel for x in range(start_x, width, step_x) for channel in pixels[y * width + x]
            )
            if not row:
                continue
            encoded.append(filter_kind)
            for index, value in enumerate(row):
                left = row[index - 3] if index >= 3 else 0
                above = prior[index] if prior else 0
                upper_left = prior[index - 3] if prior and index >= 3 else 0
                predictor = (0, left, above, (left + above) // 2, _paeth(left, above, upper_left))[
                    filter_kind
                ]
                encoded.append((value - predictor) & 255)
            prior = row
    return _png(width, height, bytes(encoded), interlace=int(interlace))


def _expected(pixels: list[tuple[int, int, int]], width: int, height: int) -> dict:
    counts = Counter(
        pixels[y * width + x]
        for y in range(0, height, max(1, height // 100))
        for x in range(0, width, max(1, width // 100))
    )
    fraction = max(counts.values()) / sum(counts.values())
    return {
        "distinct_colors": len(counts),
        "primary_color_fraction": fraction,
        "is_viewport_monochrome": fraction >= 0.98,
    }


def _check(
    data: bytes, original_pixels: list[tuple[int, int, int]], width: int, height: int
) -> None:
    expected = _expected(original_pixels, width, height)
    assert analyze_screenshot_pixels(data) == expected
    assert is_blank_screenshot_bytes(data) is (
        expected["is_viewport_monochrome"] and expected["distinct_colors"] <= 3
    )


@pytest.mark.parametrize("filter_kind", range(5), ids=["none", "sub", "up", "average", "paeth"])
def test_all_png_filters_measure_original_rgb_pixels(filter_kind: int) -> None:
    width, height = 128, 96
    colours = [(18, 52, 86), (210, 30, 40), (20, 160, 90), (230, 220, 30)]
    original = [
        colours[(x >= width // 2) + 2 * (y >= height // 2)]
        for y in range(height)
        for x in range(width)
    ]
    data = _rgb_png(original, width, height, filter_kind)
    with Image.open(io.BytesIO(data)) as decoded:
        assert list(decoded.getdata()) == original  # Independent PNG fixture validity.
    _check(data, original, width, height)


def test_filtered_flat_png_has_one_actual_colour() -> None:
    original = [(84, 118, 151)] * (128 * 96)
    _check(_rgb_png(original, 128, 96, 1), original, 128, 96)


def test_filtered_split_page_is_not_falsely_discarded_as_blank() -> None:
    original = [(255, 0, 0) if x < 64 else (0, 0, 255) for _ in range(96) for x in range(128)]
    _check(_rgb_png(original, 128, 96, 2), original, 128, 96)
    assert is_blank_screenshot_bytes(_rgb_png(original, 128, 96, 2)) is False


def test_adam7_interlacing_uses_reconstructed_original_pixel_positions() -> None:
    width, height = 31, 29
    original = [(x * 8, y * 8, (x + y) * 4) for y in range(height) for x in range(width)]
    data = _rgb_png(original, width, height, interlace=True)
    assert data[28] == 1
    with Image.open(io.BytesIO(data)) as decoded:
        assert list(decoded.getdata()) == original
    _check(data, original, width, height)


@pytest.mark.parametrize("bits", [1, 2, 4])
def test_packed_palette_indices_are_resolved_to_actual_rgb(bits: int) -> None:
    width, height = 37, 23
    palette = [(0, 0, 0), (255, 0, 0), (0, 255, 0), (0, 0, 255)]
    indices = [(x + y) % min(4, 2**bits) for y in range(height) for x in range(width)]
    image = Image.new("P", (width, height))
    image.putpalette([channel for colour in palette for channel in colour] + [0] * (768 - 12))
    image.putdata(indices)
    stream = io.BytesIO()
    image.save(stream, format="PNG", bits=bits)
    data = stream.getvalue()
    assert data[24] == bits
    _check(data, [palette[index] for index in indices], width, height)


@pytest.mark.parametrize("mode", ["RGBA", "LA", "P"])
def test_transparency_uses_white_canvas_not_hidden_rgb_or_palette_indices(mode: str) -> None:
    width, height = 40, 30
    image = Image.new(mode, (width, height))
    if mode == "RGBA":
        values = [(255, 0, 0, 0), (0, 255, 0, 0)]
        image.putdata([values[index % 2] for index in range(width * height)])
    elif mode == "LA":
        image.putdata([(40, 0) if index % 2 else (190, 128) for index in range(width * height)])
    else:
        image.putpalette([0, 0, 0, 255, 0, 0] + [0] * (768 - 6))
        image.putdata([index % 2 for index in range(width * height)])
        image.info["transparency"] = bytes([0, 128])
    with image.convert("RGBA") as rgba, Image.new("RGBA", image.size, "white") as canvas:
        canvas.alpha_composite(rgba)
        original = list(canvas.convert("RGB").getdata())
    stream = io.BytesIO()
    image.save(stream, format="PNG")
    _check(stream.getvalue(), original, width, height)


@pytest.mark.parametrize("bits", [1, 8, 16])
def test_grayscale_bit_depth_maps_to_displayed_rgb(bits: int) -> None:
    width, height = 40, 30
    if bits == 16:
        values = [0x4000 if x < 20 else 0x8000 for _ in range(height) for x in range(width)]
        raw = b"".join(
            b"\0"
            + b"".join(struct.pack(">H", value) for value in values[y * width : (y + 1) * width])
            for y in range(height)
        )
        data = _png(width, height, raw, bits=16, colour=0)
        original = [(value >> 8,) * 3 for value in values]
    else:
        values = [0 if x < 20 else 255 for _ in range(height) for x in range(width)]
        image = Image.new("1" if bits == 1 else "L", (width, height))
        image.putdata(values)
        stream = io.BytesIO()
        image.save(stream, format="PNG")
        data = stream.getvalue()
        original = [(value,) * 3 for value in values]
    assert data[24] == bits
    _check(data, original, width, height)


def test_grayscale_16bit_transparency_matches_original_sample_before_downconversion() -> None:
    width, height = 40, 30
    values = [0x4000 if x < 20 else 0x8000 for _ in range(height) for x in range(width)]
    raw = b"".join(
        b"\0" + b"".join(struct.pack(">H", value) for value in values[y * width : (y + 1) * width])
        for y in range(height)
    )
    data = _png(width, height, raw, bits=16, colour=0, extra=_chunk(b"tRNS", b"\x40\0"))
    _check(
        data,
        [(255, 255, 255) if value == 0x4000 else (128, 128, 128) for value in values],
        width,
        height,
    )


@pytest.mark.parametrize(
    "white_count,colours,expected_blank",
    [
        (9800, 3, True),
        (9799, 3, False),
        (9800, 4, False),
    ],
)
def test_existing_98_percent_and_three_colour_blank_boundaries_are_preserved(
    white_count: int,
    colours: int,
    expected_blank: bool,
) -> None:
    palette = [(255, 0, 0), (0, 255, 0), (0, 0, 255)][: colours - 1]
    original = [(255, 255, 255)] * white_count + [
        palette[index % len(palette)] for index in range(10000 - white_count)
    ]
    data = _rgb_png(original, 100, 100)
    _check(data, original, 100, 100)
    assert is_blank_screenshot_bytes(data) is expected_blank


def test_original_xy_grid_is_preserved_instead_of_resizing_or_full_pixel_counting() -> None:
    width, height = 241, 207
    original = [(255, 255, 255)] * (width * height)
    original[width + 1] = (0, 0, 0)  # Both axes sample only even coordinates for this size.
    _check(_rgb_png(original, width, height), original, width, height)


@pytest.mark.parametrize("case", ["empty", "wrong-format", "short", "truncated", "crc"])
def test_invalid_png_is_unknown_and_never_discarded_as_blank(case: str) -> None:
    valid = _rgb_png([(10, 20, 30)] * 100, 10, 10)
    data = {
        "empty": b"",
        "wrong-format": b"not a PNG" * 5,
        "short": valid[:24],
        "truncated": valid[:-8],
        "crc": valid[:29] + bytes([valid[29] ^ 1]) + valid[30:],
    }[case]
    assert analyze_screenshot_pixels(data) == {
        "error": True,
        "distinct_colors": 0,
        "primary_color_fraction": 0.0,
        "is_viewport_monochrome": False,
    }
    assert is_blank_screenshot_bytes(data) is False


def test_decoded_pixel_bound_is_checked_before_allocating_image_pixels(monkeypatch) -> None:
    called = []
    original_load = ImageFile.ImageFile.load

    def observe_load(self, *args, **kwargs):
        called.append(self.size)
        return original_load(self, *args, **kwargs)

    monkeypatch.setattr(ImageFile.ImageFile, "load", observe_load)
    data = _png(4001, 10000, b"\0\0\0\0")
    assert analyze_screenshot_pixels(data).get("error") is True
    assert called == []
    assert is_blank_screenshot_bytes(data) is False


def test_actual_chromium_filtered_png_matches_known_split_scene(tmp_path) -> None:
    width, height = 128, 96
    with sync_playwright() as playwright:
        browser = playwright.chromium.launch()
        try:
            page = browser.new_page(
                viewport={"width": width, "height": height}, device_scale_factor=1
            )
            page.set_content(
                '<body style="margin:0;display:flex">'
                '<div style="width:64px;height:96px;background:#ff0000"></div>'
                '<div style="width:64px;height:96px;background:#0000ff"></div></body>'
            )
            data = page.screenshot(path=str(tmp_path / "actual-browser-split.png"))
        finally:
            browser.close()
    original = [(255, 0, 0) if x < 64 else (0, 0, 255) for _ in range(height) for x in range(width)]
    with Image.open(io.BytesIO(data)) as decoded:
        assert list(decoded.convert("RGB").getdata()) == original
    _check(data, original, width, height)
    assert is_blank_screenshot_bytes(data) is False
