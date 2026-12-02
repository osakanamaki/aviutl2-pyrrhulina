"""pytest のオプションの渡し方の確かめ。AviUtl2 は起動しない。"""

from dataclasses import dataclass
from pathlib import Path
from typing import Any, cast

import pytest

from aviutl2_pyrrhulina.pytest_plugin import _check_rootdir_is_not_app_dir


@dataclass
class _Config:
    """_check_rootdir_is_not_app_dir が使うところだけの pytest.Config の代わり。

    「--aviutl2-app <フォルダ>」と分けて渡したとき、pytest が rootdir を AviUtl2 のフォルダにするのは、
    実行したフォルダと AviUtl2 のフォルダの共通の親がドライブの直下しか無いとき
    （例: C:/Users/... と C:/Program Files/AviUtl2）。テストの一時フォルダではこれを作れないので、
    rootdir を直接与える。
    """

    rootpath: Path
    app_dir: Path

    def getoption(self, name: str) -> str:
        assert name == "--aviutl2-app"
        return str(self.app_dir)


def _check(rootpath: Path, app_dir: Path) -> None:
    _check_rootdir_is_not_app_dir(cast(Any, _Config(rootpath, app_dir)))


def test_rootdir_in_app_dir_is_reported_with_how_to_pass_the_option(tmp_path: Path) -> None:
    app_dir = tmp_path / "AviUtl2"

    with pytest.raises(pytest.UsageError, match="rootdir が AviUtl2 のフォルダ") as error:
        _check(app_dir, app_dir)

    assert "--aviutl2-app=<フォルダ>" in str(error.value)


def test_usual_rootdir_passes(tmp_path: Path) -> None:
    _check(tmp_path / "project", tmp_path / "AviUtl2")


def test_rootdir_inside_portable_app_dir_passes(tmp_path: Path) -> None:
    # ポータブル版の AviUtl2 の Script フォルダの中で開発しているときは、
    # 正しく渡していても rootdir が AviUtl2 のフォルダの下になる。
    app_dir = tmp_path / "AviUtl2"

    _check(app_dir / "data" / "Script" / "myscript", app_dir)
