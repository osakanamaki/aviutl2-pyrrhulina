import re
import subprocess
from pathlib import Path

import pytest

from aviutl2_pyrrhulina import runner
from aviutl2_pyrrhulina.environment import Environment
from aviutl2_pyrrhulina.runner import (
    MAX_PATH_LENGTH,
    MINIMUM_AVIUTL2_VERSION,
    AviUtl2Error,
    _result_errors,
    parse_app_version,
    parse_render_ms,
    render,
    windows_path_length,
)

JOB_LINES = ["timeout\t55000", "project\tC:\\p.aup2", "render\t0\tC:\\f.rgba"]


def test_all_ok_has_no_errors() -> None:
    assert _result_errors(JOB_LINES, "ok\nok\nok\t320\t240\n") == []


def test_failed_command_is_reported_with_reason() -> None:
    errors = _result_errors(JOB_LINES, "ok\nok\nerror\trendering timeout\n")

    assert errors == ["render\t0\tC:\\f.rgba: rendering timeout"]


def test_empty_result_is_reported_instead_of_crashing() -> None:
    assert _result_errors(JOB_LINES, "") == ["プラグインの結果が 0 行で、命令の 3 行と合いません"]


def test_short_result_reports_both_failures_and_count() -> None:
    errors = _result_errors(JOB_LINES, "ok\nerror\tproject load timeout\n")

    assert errors == [
        "project\tC:\\p.aup2: project load timeout",
        "プラグインの結果が 2 行で、命令の 3 行と合いません",
    ]


def test_minimum_version_matches_plugin() -> None:
    # 検証用プラグインの RequiredVersion と、エラーで案内する本体のバージョンを合わせておく。
    source = (Path(__file__).parent.parent / "plugin" / "agent.cpp").read_text(encoding="utf-8")
    match = re.search(r"kRequiredVersion = (\d+);", source)
    assert match is not None
    required = int(match.group(1))
    major, minor, patch = (int(part) for part in MINIMUM_AVIUTL2_VERSION.split("."))

    assert required == major * 1000000 + minor * 10000 + patch * 100


# 作業フォルダの下で一番長いパスの部分（区切りの「\」を含む）。
RESULT_TEMP_NAME = "\\job.txt.result.tmp"


def _deep_dir(base: Path, length: int) -> Path:
    """base の下に、パスの長さがちょうど length 文字になるフォルダのパスを作る（フォルダは作らない）。"""
    path = base
    while len(str(path)) + 50 < length:
        path = path / ("d" * 40)
    return path / ("e" * (length - len(str(path)) - 1))


def test_too_long_work_dir_is_reported_before_launching(tmp_path: Path) -> None:
    # 区切りの「\」と job.txt.result.tmp を足すと、上限を 1 文字だけ超える長さ。
    work_dir = _deep_dir(tmp_path, MAX_PATH_LENGTH - len(RESULT_TEMP_NAME) + 1)
    environment = Environment(tmp_path / "no-such-app")  # 起動する前に止まるので、AviUtl2 は要らない

    with pytest.raises(AviUtl2Error, match="Windows の上限") as error:
        render(environment, tmp_path / "project.aup2", [0], work_dir)

    assert "job.txt.result.tmp" in str(error.value)
    assert "テスト名や parametrize の id を短く" in str(error.value)
    # 起動する前に止まるので、作業フォルダも作らない。
    assert not work_dir.exists()


def test_work_dir_just_within_limit_is_not_rejected_by_length(tmp_path: Path) -> None:
    work_dir = _deep_dir(tmp_path, MAX_PATH_LENGTH - len(RESULT_TEMP_NAME))
    environment = Environment(tmp_path / "no-such-app")

    # 長さの検査は通り、存在しない aviutl2.exe を起動しようとして失敗する。
    with pytest.raises(AviUtl2Error, match="AviUtl2 を起動できません"):
        render(environment, tmp_path / "project.aup2", [0], work_dir)


class _LaunchRecorded(Exception):
    """起動に渡された引数を記録したところで、render を止めるための例外。"""


def _startupinfo_given_to_launch(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, show_window: bool | None = None
) -> object:
    """render が AviUtl2 を起動するときに渡す startupinfo を、実際には起動せずに取り出す。"""
    given = {}

    def record_popen(*args: object, **kwargs: object) -> None:
        given.update(kwargs)
        raise _LaunchRecorded

    monkeypatch.setattr(runner.subprocess, "Popen", record_popen)
    environment = Environment(tmp_path / "app")
    (tmp_path / "app" / "data" / "Log").mkdir(parents=True)
    with pytest.raises(_LaunchRecorded):
        if show_window is None:
            # 既定の振る舞いを確かめるため、show_window を渡さない。
            render(environment, tmp_path / "project.aup2", [0], tmp_path / "work")
        else:
            render(environment, tmp_path / "project.aup2", [0], tmp_path / "work", show_window=show_window)
    return given["startupinfo"]


def test_window_is_hidden_by_default(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    startupinfo = _startupinfo_given_to_launch(tmp_path, monkeypatch)

    assert isinstance(startupinfo, subprocess.STARTUPINFO)
    assert startupinfo.dwFlags & subprocess.STARTF_USESHOWWINDOW
    assert startupinfo.wShowWindow == 0  # SW_HIDE


def test_window_is_shown_when_asked(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    assert _startupinfo_given_to_launch(tmp_path, monkeypatch, show_window=True) is None


_RENDER_LOG = """\
[12/02 09:39:22] [VERBOSE] [Render::RenderVideoWorker] rendered video frame [0](0) 6.322 ms
[12/02 09:39:22] [INFO] [pyrrhulina] preview	5	2	C:\f.rgba
[12/02 09:39:22] [VERBOSE] [Render::RenderVideoWorker] rendered video frame [0](0) 5.695 ms
[12/02 09:39:22] [VERBOSE] [Render::RenderVideoWorker] rendered video frame [12](0) 1.509 ms
"""


def test_render_time_is_read_for_each_frame_using_the_last_one() -> None:
    assert parse_render_ms(_RENDER_LOG) == {0: 5.695, 12: 1.509}


def test_aviutl2_version_is_read_from_log() -> None:
    log = (
        "[12/02 11:19:31] [INFO] [wWinMain] Application Start: AviUtl ExEdit2 2.1.20 (2012000)\r\n"
        "[12/02 11:19:31] [INFO] [Plugin::aviutl2_pyrrhulina.aux2] [pyrrhulina] host version 2012000\r\n"
    )

    assert parse_app_version(log) == "2.1.20 (2012000)"
    assert parse_app_version("") is None


def test_emoji_in_path_is_counted_as_two_characters(tmp_path: Path) -> None:
    # Windows は UTF-16 で長さを数えるので、絵文字は 1 文字で 2 つ分になる（#39 の②）。
    # Python の len では上限に収まって見えるが、Windows の数え方では 1 つ超える長さにする。
    room = MAX_PATH_LENGTH - windows_path_length(tmp_path) - len("\\") - len(RESULT_TEMP_NAME)
    work_dir = tmp_path / ("😀" * (room // 2) + "e" * (room % 2 + 1))
    longest = Path(f"{work_dir}{RESULT_TEMP_NAME}")
    assert len(str(longest)) <= MAX_PATH_LENGTH < windows_path_length(longest)
    environment = Environment(tmp_path / "no-such-app")

    with pytest.raises(AviUtl2Error, match="2 文字と数えます"):
        render(environment, tmp_path / "project.aup2", [0], work_dir)

    assert not work_dir.exists()
