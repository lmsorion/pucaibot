from pathlib import Path

import pytest

from pucaibot.common.errors import AppError
from pucaibot.services.onsite.pack import _clean, build_zip


def test_clean_rejects_empty():
    with pytest.raises(AppError):
        _clean([])


def test_build_zip_keeps_original_names(tmp_path: Path):
    def fetch(name: str, dest: Path) -> str:
        dest.write_bytes(name.encode("utf-8"))
        return name

    path, filename = build_zip(["a.zip", "b.tar"], fetch, tmp_path)
    assert filename.startswith("onsite-images-")
    assert path.is_file()
    import zipfile

    with zipfile.ZipFile(path) as archive:
        assert sorted(archive.namelist()) == ["a.zip", "b.tar"]


def test_build_zip_splits_after_thirty(tmp_path: Path):
    names = [f"f{i}.zip" for i in range(31)]

    def fetch(name: str, dest: Path) -> str:
        dest.write_bytes(b"x")
        return name

    path, filename = build_zip(names, fetch, tmp_path)
    import zipfile

    with zipfile.ZipFile(path) as archive:
        members = archive.namelist()
    assert filename.endswith(".zip")
    assert len(members) == 2
    assert all(name.endswith(".zip") for name in members)
