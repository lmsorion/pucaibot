from pucaibot.services.deepdoc.page_zoom import cap_zoom


def test_a4_long_side_stays_under_pixel_cap():
    fitted = cap_zoom(842, 3)
    assert fitted < 3
    assert abs(fitted - (2000 / 842)) < 0.01
    assert abs(cap_zoom(595, 3) - 3) < 0.01


def test_pixel_sized_page_is_capped():
    fitted = cap_zoom(2480, 3)
    assert fitted * 2480 <= 2000.01
    assert fitted < 1


def test_capped_retry_does_not_grow():
    used = cap_zoom(2480, 3)
    higher = cap_zoom(2480, min(used * 3, 9))
    assert higher <= used + 0.05
