"""时间范围采集的语义和边界测试。作者：连茂森（AI）。"""
import io

import pytest

from pucaibot.services.puc_version.wire_range import (
    _PARSER_SOURCE,
    _TARGET_MAIN,
    _RELAY_SOURCE,
    select_time_range,
    validate_filename,
    validate_time_range,
)


def pick(lines, start="2026-10-28 11:09:40", end="2026-10-28 11:09:50", **kwargs):
    return select_time_range(lines.splitlines(), start, end, **kwargs)


def test_multiline_samples_follow_outer_date_and_preserve_lines():
    data = pick("""2026-10-28 11:09:30 ------
MemAvailable: 1200 kB
2026-10-28 11:09:40 ------
MemAvailable: 1100 kB
Dirty: 0 kB
2026-10-28 11:09:50 ------
MemAvailable: 1000 kB
2026-10-28 11:10:00 ------
MemAvailable: 900 kB""")
    assert data["line_numbers"] == [3, 4, 5, 6, 7]
    assert data["start"] == 3 and data["total"] == 9
    assert data["matched_start"] == "2026-10-28 11:09:40"
    assert data["matched_end"] == "2026-10-28 11:09:50"
    assert data["observed_end"] == "2026-10-28 11:10:00"
    assert not data["truncated"]


def test_vmstat_uses_only_date_at_numeric_row_tail():
    data = pick("""--procs-- memory cpu timestamp
  8 0 0 100 200 300 0 0 0 2026-10-28 11:09:30
 10 0 0 100 200 300 0 0 0 2026-10-28 11:09:40
 20 0 0 100 200 300 0 0 0 2026-10-28 11:09:50
 12 0 0 100 200 300 0 0 0 2026-10-28 11:10:00""")
    assert data["line_numbers"] == [3, 4]
    assert data["matched_lines"] == 2


def test_pidstat_time_only_rows_use_date_header_and_cross_midnight():
    data = pick("""2026-10-28 23:59:50
Linux k8s
23:59:51 0 1584 0.0 etcd
23:59:59 0 1584 1.0 etcd
00:00:01 0 1584 2.0 etcd
00:00:05 0 1584 0.0 etcd""", "2026-10-28 23:59:59", "2026-10-29 00:00:01")
    assert data["line_numbers"] == [4, 5]
    assert data["matched_end"] == "2026-10-29 00:00:01"


def test_payload_dates_do_not_select_unrelated_records():
    data = pick('''[cqybgbsubpuc][2026-10-28 11:00:00:767124] [INFO] body {"receivedatetime":"2026-10-28 11:09:50"}
 continuation {"time":"2026-10-28 11:09:50"}
[cqybgbsubpuc][2026-10-28 11:09:50:767124] [INFO] body {"receivedatetime":"2026-10-28 12:30:50"}
 detail line
[cqybgbsubpuc][2026-10-28 11:10:00:767124] [INFO] end''')
    assert data["line_numbers"] == [3, 4]
    assert data["total"] == 5


def test_no_matching_window_and_no_parseable_time_are_distinct():
    data = pick("2026-10-28 10:00:00\nMemAvailable: 1200")
    assert not data["error"] and data["lines"] == []
    assert data["observed_start"] == "2026-10-28 10:00:00"
    assert "note" in data
    unknown = pick("no timestamps here\nCPU: 20\n")
    assert unknown["error"] and not unknown["observed_start"]


def test_limits_are_explicit_and_do_not_renumber_source():
    data = pick("2026-10-28 11:09:40\naaa\nbbb\nccc\n2026-10-28 11:10:00", max_bytes=24)
    assert data["line_numbers"] == [1, 2]
    assert data["truncated"] and data["matched_lines"] == 4
    assert data["total"] == 5
    assert data["matched_end"] == "2026-10-28 11:09:40"


def test_non_contiguous_matches_return_exact_original_mapping():
    data = pick("""2026-10-28 11:09:40
inside
2026-10-28 11:09:00
outside
2026-10-28 11:09:50
inside""")
    assert data["line_numbers"] == [1, 2, 5, 6]


def test_embedded_parser_is_self_contained_and_long_lines_are_bounded():
    namespace = {}
    exec(_PARSER_SOURCE, namespace)
    data = b"2026-10-28 11:09:40\n" + b"x" * 70000 + b"\nlast\n"
    rows = list(namespace["bounded_lines"](io.BytesIO(data)))
    assert len(rows) == 3 and rows[1][1] is True
    result = namespace["select_time_range"](rows, "2026-10-28 11:09:40", "2026-10-28 11:09:50")
    assert len(result["lines"][1]) == 16384
    assert result["line_numbers"] == [1, 2, 3] and result["truncated"]
    compile("REQUEST={}\n" + _PARSER_SOURCE + _TARGET_MAIN, "target", "exec")
    compile("REQUEST={}\n" + _RELAY_SOURCE, "relay", "exec")


@pytest.mark.parametrize("filename", ["../top.log", "a/b.log", "a\\b.log", "top.log;id", "-top.log", "top.txt", "top..log"])
def test_unsafe_filename_rejected(filename):
    with pytest.raises(ValueError):
        validate_filename(filename)


def test_supported_names():
    assert validate_filename("iotopatest_20261028_015615.log.zst").endswith(".zst")
    assert validate_filename("top_20261028.log") == "top_20261028.log"


def test_datetime_local_and_explicit_offsets_use_china_time():
    assert validate_time_range("2026-10-28T11:09", "2026-10-28T11:10:00") == ("2026-10-28 11:09:00", "2026-10-28 11:10:00")
    assert validate_time_range("2026-10-28T03:09:00Z", "2026-10-28T11:10:00+08:00") == ("2026-10-28 11:09:00", "2026-10-28 11:10:00")


@pytest.mark.parametrize("start,end", [
    ("", "2026-10-28 11:09:50"),
    ("2026-99-99 00:00:00", "2026-10-28 11:09:50"),
    ("2026-10-28 12:00:00", "2026-10-28 11:09:50"),
    ("2026-10-27 11:09:49", "2026-10-28 11:09:50"),
])
def test_invalid_time_range(start, end):
    with pytest.raises(ValueError):
        validate_time_range(start, end)
