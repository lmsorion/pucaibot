from pucaibot.services.frs.http import download_span


def test_download_span_full_and_range():
    assert download_span(None, 10) == (200, 0, 9, 10)
    assert download_span("bytes=0-", 10) == (206, 0, 9, 10)
    assert download_span("bytes=3-8", 10) == (206, 3, 8, 6)
    assert download_span("bytes=-2", 10) == (206, 8, 9, 2)
    assert download_span("bytes=20-30", 10)[0] == 416
