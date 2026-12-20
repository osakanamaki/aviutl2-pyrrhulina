"""AviUtl2 やファイルの障害をわざと起こして、描画が理由の分かるエラーで止まるかを確かめる（#39 の③環境）。

AviUtl2 の偽物（fake_aviutl2.py）を使うので、CI でも走る（本物を使うのは、fixture の aviutl2 を使う
1 件だけ）。どの障害でも、次の 3 つを確かめる。
- 生の例外ではなく、対象や理由の分かる AviUtl2Error で止まる。
- 起動したプロセスを残さない。
- 障害が無くなれば、同じ環境と同じ作業フォルダで、次の描画が成功する。
"""

import stat
import struct
import subprocess
from pathlib import Path
from typing import Any

import pytest
from fake_app import Scenario, fake_environment

from aviutl2_pyrrhulina import AviUtl2Error, Effect, Project, TimelineObject, prepare_render, render, runner
from aviutl2_pyrrhulina.pytest_plugin import AviUtl2

_PROJECT = Project(64, 48, [TimelineObject(0, 0, 9, [Effect("square", {"サイズ": "100"})])])
_COLOR = (255, 0, 0, 255)


@pytest.fixture
def launched(monkeypatch: pytest.MonkeyPatch) -> list[subprocess.Popen]:
    """テストの中で起動したプロセス。"""
    processes: list[subprocess.Popen] = []

    class RecordingPopen(subprocess.Popen):
        def __init__(self, *args: Any, **kwargs: Any) -> None:
            super().__init__(*args, **kwargs)
            processes.append(self)

    monkeypatch.setattr(subprocess, "Popen", RecordingPopen)
    return processes


def _render(tmp_path: Path, scenario: Scenario | None = None, **options: Any):  # noqa: ANN202
    environment = fake_environment(tmp_path / "app", scenario or Scenario(color=_COLOR))
    project_path = tmp_path / "project.aup2"
    _PROJECT.write(project_path)
    return render(environment, project_path, [0, 9], tmp_path / "work", effect_items=["square"], **options)


def _assert_recovers(tmp_path: Path, launched: list[subprocess.Popen]) -> None:
    """起動したプロセスが残っておらず、同じ環境と作業フォルダで次の描画が成功することを確かめる。"""
    assert all(process.poll() is not None for process in launched)
    result = _render(tmp_path)
    assert {frame: image.getpixel((0, 0)) for frame, image in result.images.items()} == {0: _COLOR, 9: _COLOR}


@pytest.mark.parametrize(
    ("fault", "message"),
    [
        ("image_missing", r"画像を読めません.*frame_00000\.rgba"),
        ("image_empty", r"画像を読めません.*frame_00000\.rgba"),
        ("image_header_cut", r"画像を読めません.*frame_00000\.rgba"),
        ("image_pixels_cut", r"画像を読めません.*frame_00000\.rgba"),
        ("image_bad_size", r"画像を読めません.*frame_00000\.rgba"),
        ("items_missing", r"設定項目を読めません.*items_00\.tsv"),
        ("items_cut", r"設定項目を読めません.*items_00\.tsv"),
        ("items_not_utf8", r"設定項目を読めません.*items_00\.tsv"),
        ("result_cut", "命令の 5 行と合いません"),
        ("result_not_utf8", r"結果を読めません.*job\.txt\.result"),
        ("crash", "結果を書かずに終了しました.*終了コード 0xC0000005"),
        ("work_dir_removed", "作業フォルダが、描いている間に消えました.*work"),
        ("log_removed", "ログファイルが新しく作られませんでした"),
    ],
)
def test_fault_is_reported_and_next_render_succeeds(
    tmp_path: Path, launched: list[subprocess.Popen], fault: str, message: str
) -> None:
    with pytest.raises(AviUtl2Error, match=message):
        _render(tmp_path, Scenario(fault=fault))

    assert len(launched) == 1
    _assert_recovers(tmp_path, launched)


@pytest.mark.parametrize("end", ["no_result", "hang", "dialog"])
def test_next_render_succeeds_after_abnormal_end(
    tmp_path: Path, launched: list[subprocess.Popen], end: str
) -> None:
    with pytest.raises(AviUtl2Error):
        _render(tmp_path, Scenario(end=end, dialog_text="止まる"), timeout=4)

    assert len(launched) == 1
    _assert_recovers(tmp_path, launched)


def test_time_limit_is_reported_even_when_work_dir_is_gone(
    tmp_path: Path, launched: list[subprocess.Popen]
) -> None:
    with pytest.raises(AviUtl2Error, match="作業フォルダが、描いている間に消えました") as error:
        _render(tmp_path, Scenario(fault="work_dir_removed", end="hang"), timeout=2)

    assert "2 秒以内に終了しなかった" in str(error.value)
    _assert_recovers(tmp_path, launched)


def test_images_of_previous_render_are_not_taken_as_current(
    tmp_path: Path, launched: list[subprocess.Popen]
) -> None:
    # 前の描画が途中で止まって残った画像を、今回描いたものと取り違えない。
    work_dir = tmp_path / "work"
    work_dir.mkdir()
    old_image = struct.pack("<3i", 64, 48, 64 * 4) + bytes((0, 0, 255, 255)) * (64 * 48)
    for frame in (0, 9):
        (work_dir / f"frame_{frame:05d}.rgba").write_bytes(old_image)

    with pytest.raises(AviUtl2Error, match="画像を読めません"):
        _render(tmp_path, Scenario(fault="image_missing"))

    _assert_recovers(tmp_path, launched)


@pytest.mark.parametrize("name", ["job.txt.result", "frame_00000.rgba", "items_00.tsv"])
def test_held_file_is_reported_before_launching(
    tmp_path: Path, launched: list[subprocess.Popen], name: str
) -> None:
    work_dir = tmp_path / "work"
    work_dir.mkdir()
    held = work_dir / name
    held.write_bytes(b"old")

    # Windows では、ほかのプロセスが開いているファイルは消せない。
    with held.open("rb"), pytest.raises(AviUtl2Error, match="前の描画のファイルを消せません") as error:
        _render(tmp_path)

    assert str(held) in str(error.value)
    assert launched == []
    _assert_recovers(tmp_path, launched)


def test_image_held_after_reading_does_not_fail_render(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # 画像は読めているので、ウイルス対策ソフトなどが掴んでいて消せなくても、描画は成功とする。
    read_raw_image = runner._read_raw_image
    held = []

    def read_and_hold(path: Path):  # noqa: ANN202
        image = read_raw_image(path)
        held.append(path.open("rb"))
        return image

    monkeypatch.setattr(runner, "_read_raw_image", read_and_hold)
    try:
        assert set(_render(tmp_path).images) == {0, 9}
    finally:
        for file in held:
            file.close()


def test_work_dir_that_cannot_be_created_is_reported(
    tmp_path: Path, launched: list[subprocess.Popen]
) -> None:
    blocker = tmp_path / "work"
    blocker.write_bytes(b"")

    with pytest.raises(AviUtl2Error, match="作業フォルダに書き込めません.*work"):
        _render(tmp_path)
    with pytest.raises(AviUtl2Error, match="作業フォルダに書き込めません.*work"):
        prepare_render(fake_environment(tmp_path / "app"), _PROJECT, [0], blocker)

    assert launched == []
    blocker.unlink()
    _assert_recovers(tmp_path, launched)


def test_read_only_job_file_is_reported(tmp_path: Path, launched: list[subprocess.Popen]) -> None:
    job_path = tmp_path / "work" / "job.txt"
    job_path.parent.mkdir()
    job_path.write_bytes(b"")
    job_path.chmod(stat.S_IREAD)
    try:
        with pytest.raises(AviUtl2Error, match="作業フォルダに書き込めません.*work"):
            _render(tmp_path)
    finally:
        job_path.chmod(stat.S_IWRITE)

    assert launched == []
    _assert_recovers(tmp_path, launched)


def test_missing_executable_is_reported(tmp_path: Path) -> None:
    # 検証用の環境を作った後に、ウイルス対策ソフトなどが実行ファイルを消したとき。
    environment = fake_environment(tmp_path / "app")
    missing = runner.Environment(environment.root)
    project_path = tmp_path / "project.aup2"
    _PROJECT.write(project_path)

    with pytest.raises(AviUtl2Error, match="AviUtl2 を起動できません.*aviutl2.exe"):
        render(missing, project_path, [0], tmp_path / "work")


def test_process_is_stopped_when_waiting_is_interrupted(
    tmp_path: Path, launched: list[subprocess.Popen], monkeypatch: pytest.MonkeyPatch
) -> None:
    def interrupt(process_id: int) -> None:
        raise KeyboardInterrupt

    with monkeypatch.context() as patch:
        patch.setattr(runner, "find_dialogs", interrupt)
        try:
            with pytest.raises(KeyboardInterrupt):
                _render(tmp_path, Scenario(end="hang"))
            assert [process.poll() is not None for process in launched] == [True]
        finally:
            # 直っていないときに、このテスト自身が偽物を残さないようにする。
            for process in launched:
                process.kill()
                process.wait()

    _assert_recovers(tmp_path, launched)


def test_real_aviutl2_crash_is_reported_and_next_render_succeeds(
    aviutl2: AviUtl2, launched: list[subprocess.Popen], monkeypatch: pytest.MonkeyPatch
) -> None:
    # 終わらないスクリプトを描いている途中で、このテストが起動した AviUtl2 だけを強制終了する。
    log_dir = aviutl2.environment.log_dir
    logs_before = set(log_dir.glob("*.log"))

    def kill_after_rendering_started(process_id: int) -> list:
        [process] = launched
        assert process.pid == process_id
        new_logs = set(log_dir.glob("*.log")) - logs_before
        if any(b"[pyrrhulina] render\t" in path.read_bytes() for path in new_logs):
            process.kill()
        return []

    endless = Project(64, 48, [TimelineObject(0, 0, 9, [Effect("endless"), Effect("標準描画")])])
    with monkeypatch.context() as patch:
        patch.setattr(runner, "find_dialogs", kill_after_rendering_started)
        with pytest.raises(AviUtl2Error, match="結果を書かずに終了しました.*終了コード 1"):
            aviutl2.render(endless, [0], timeout=20)
    assert launched[0].poll() is not None

    square = Project(
        64, 48, [TimelineObject(0, 0, 9, [Effect("square", {"サイズ": "20.00"}), Effect("標準描画")])]
    )
    assert aviutl2.render(square, [0]).images[0].getbbox() == (22, 14, 42, 34)


def test_fault_names_are_checked(tmp_path: Path) -> None:
    # 名前を打ち間違えた障害が、何も起こさずに通ってしまわないようにする。
    with pytest.raises(AviUtl2Error, match="結果を書かずに終了しました"):
        _render(tmp_path, Scenario(fault="typo"))
