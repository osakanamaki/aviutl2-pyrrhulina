"""pytest の出力をパイプにつないだときの文字コードを確かめる。AviUtl2 は起動しない。"""

import io
import os
import subprocess
import sys
from types import SimpleNamespace
from typing import cast

import pytest

from aviutl2_pyrrhulina.pytest_plugin import _use_utf8_for_piped_stdout

# AviUtl2 を起動せずに、証跡の一覧を作らせる。
_CONFTEST = """
import pytest
from aviutl2_pyrrhulina.environment import Environment

@pytest.fixture(scope="session")
def aviutl2_environment(tmp_path_factory):
    return Environment(tmp_path_factory.mktemp("app"))
"""

_TESTS = """
def test_failure_message_is_japanese(aviutl2):
    raise AssertionError("色が違います")
"""


def _run_pytest_through_pipe(
    pytester: pytest.Pytester, *arguments: str, python_io_encoding: str | None = None
) -> bytes:
    """AI や CI と同じく、パイプにつないで pytest を起動し、標準出力をバイト列のまま返す。"""
    pytester.makeconftest(_CONFTEST)
    pytester.makepyfile(test_sample=_TESTS)
    # 利用者の環境の設定で UTF-8 になってしまわないよう、文字コードを決める環境変数を外す。
    environment = {
        key: value for key, value in os.environ.items() if key not in ("PYTHONIOENCODING", "PYTHONUTF8")
    }
    if python_io_encoding is not None:
        environment["PYTHONIOENCODING"] = python_io_encoding
    completed = subprocess.run(
        [sys.executable, "-m", "pytest", *arguments],
        cwd=pytester.path,
        stdin=subprocess.DEVNULL,
        capture_output=True,
        env=environment,
        timeout=120,
        check=False,
    )
    assert completed.returncode == pytest.ExitCode.TESTS_FAILED
    return completed.stdout


@pytest.mark.parametrize("arguments", [(), ("-n", "1")], ids=["single", "xdist"])
def test_output_is_utf8_even_through_pipe(pytester: pytest.Pytester, arguments: tuple[str, ...]) -> None:
    # 何もしないと、パイプへは Windows の既定の文字コード（cp932）で書かれて文字化けする（#56 の⑤）。
    stdout = _run_pytest_through_pipe(pytester, *arguments).decode("utf-8")

    report_path = pytester.path / ".aviutl2-pyrrhulina" / "evidence" / "index.html"
    assert f"AviUtl2 の描画結果の一覧: {report_path}" in stdout
    # 最後のお知らせだけでなく、失敗の文も読める。
    assert "AssertionError: 色が違います" in stdout


def test_encoding_chosen_by_user_is_kept_through_pipe(pytester: pytest.Pytester) -> None:
    stdout = _run_pytest_through_pipe(pytester, python_io_encoding="cp932").decode("cp932")

    assert "AviUtl2 の描画結果の一覧: " in stdout
    assert "AssertionError: 色が違います" in stdout


class _Terminal(io.TextIOWrapper):
    """端末につながった標準出力の代わり。"""

    def isatty(self) -> bool:
        return True


def _config(**attributes: object) -> pytest.Config:
    return cast(pytest.Config, SimpleNamespace(**attributes))


@pytest.mark.parametrize(
    ("stdout_type", "config", "expected_encoding"),
    [
        (io.TextIOWrapper, _config(), "utf-8"),
        (_Terminal, _config(), "cp932"),
        (io.TextIOWrapper, _config(workerinput={"workerid": "gw0"}), "cp932"),
    ],
    ids=["pipe", "terminal", "xdist-worker"],
)
def test_only_piped_stdout_of_main_process_is_switched(
    monkeypatch: pytest.MonkeyPatch,
    stdout_type: type[io.TextIOWrapper],
    config: pytest.Config,
    expected_encoding: str,
) -> None:
    monkeypatch.delenv("PYTHONIOENCODING", raising=False)
    stdout = stdout_type(io.BytesIO(), encoding="cp932")
    with monkeypatch.context() as patch:
        patch.setattr(sys, "stdout", stdout)
        _use_utf8_for_piped_stdout(config)

    assert stdout.encoding == expected_encoding
