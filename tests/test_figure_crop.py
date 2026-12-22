from PIL import Image

from pucaibot.services.deepdoc.api import _jpeg
from pucaibot.services.deepdoc.figure_crop import clip_page_crop, is_solid_black, page_y_shift


def test_page_zero_does_not_use_the_last_page_height():
    cum = [0, 900]
    assert page_y_shift(0, cum) == 0
    assert page_y_shift(1, cum) == 0
    assert page_y_shift(2, cum) == 900


def test_page_shift_accepts_a_numpy_height_table():
    import numpy as np

    cum = np.array([0.0, 900.0])
    assert page_y_shift(0, cum) == 0
    assert page_y_shift(1, cum) == 0
    assert page_y_shift(2, cum) == 900
    assert page_y_shift(1, np.array([])) == 0


def test_crop_below_the_page_is_dropped():
    page = Image.new("RGB", (400, 300), (240, 240, 240))
    # author:AI_orion 整页高度被加到 top 上之后，裁图框完全落在页面下方
    assert clip_page_crop(page, 10, 300, 200, 480, 1) is None


def test_crop_inside_the_page_keeps_the_mark():
    page = Image.new("RGB", (400, 300), (255, 255, 255))
    page.paste(Image.new("RGB", (80, 60), (20, 40, 200)), (40, 50))
    crop = clip_page_crop(page, 40, 50, 120, 110, 1)
    assert crop is not None
    assert crop.size == (80, 60)
    assert not is_solid_black(crop)


def test_solid_black_crop_is_not_stored():
    black = Image.new("RGB", (120, 80), (1, 1, 1))
    assert is_solid_black(black)
    assert _jpeg(black) is None
    flat = Image.new("RGB", (120, 80), (30, 30, 30))
    assert is_solid_black(flat)
    assert _jpeg(flat) is None
    picture = Image.new("RGB", (120, 80), (255, 255, 255))
    picture.paste(Image.new("RGB", (40, 40), (0, 0, 0)), (10, 10))
    blob = _jpeg(picture)
    assert blob is not None
    assert blob[:2] == b"\xff\xd8"
