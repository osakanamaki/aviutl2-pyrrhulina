"""ダイアログを見つけて文言を読むところの確かめ。AviUtl2 の代わりに、MessageBox を出す Python を起動する。"""

import subprocess
import sys
import time
from collections.abc import Iterator

import pytest

from aviutl2_pyrrhulina.dialog import Dialog, find_dialogs
from aviutl2_pyrrhulina.runner import DIALOG_GRACE_SECONDS, wait_for_exit

_TITLE = "pyrrhulina テスト"
_TEXT = "1 行目の本文\\n\\n2 行目の本文"
_MESSAGE_BOX = f'import ctypes; ctypes.windll.user32.MessageBoxW(None, "{_TEXT}", "{_TITLE}", 0)'
# 仮想環境の python.exe は、元の Python を子プロセスとして起動する。ダイアログを出すプロセスの番号と
# 起動したプロセスの番号を合わせるため、元の Python を直接起動する（標準ライブラリしか使わない）。
_PYTHON = getattr(sys, "_base_executable", sys.executable)


@pytest.fixture
def message_box() -> Iterator[subprocess.Popen]:
    """MessageBox（OK ボタンだけ）を出して止まる Python のプロセス。"""
    process = subprocess.Popen([_PYTHON, "-c", _MESSAGE_BOX])
    yield process
    process.kill()
    process.wait()


def _wait_for_dialog(process: subprocess.Popen) -> Dialog:
    deadline = time.monotonic() + 10
    while time.monotonic() < deadline:
        dialogs = find_dialogs(process.pid)
        if dialogs:
            return dialogs[0]
        time.sleep(0.1)
    raise AssertionError("ダイアログが見つかりませんでした")


def test_dialog_title_text_and_buttons_are_read(message_box: subprocess.Popen) -> None:
    dialog = _wait_for_dialog(message_box)

    assert dialog.title == _TITLE
    assert dialog.texts == ("1 行目の本文\n\n2 行目の本文",)
    assert dialog.buttons == ("OK",)
    assert dialog.contains("2 行目")
    assert not dialog.contains("無い文言")


def test_dialogs_of_other_processes_are_not_found(message_box: subprocess.Popen) -> None:
    _wait_for_dialog(message_box)

    # 起動していないプロセス番号（0 は System Idle Process で、ウィンドウを持たない）。
    assert find_dialogs(0) == []


def test_dialog_is_described_line_by_line() -> None:
    dialog = Dialog(0, "題", ("本文\n\n[Note]\n説明", "別の本文"), ("OK", "使用しない"))

    assert dialog.describe() == "\n".join(
        ["題名: 題", "  本文", "  ", "  [Note]", "  説明", "  別の本文", "ボタン: [OK] [使用しない]"]
    )


def test_process_showing_dialog_is_stopped_before_time_limit(message_box: subprocess.Popen) -> None:
    started = time.monotonic()

    timed_out, dialog = wait_for_exit(message_box, timeout=30)

    assert not timed_out
    assert dialog is not None
    assert dialog.title == _TITLE
    # 制限時間（30 秒）を待たずに、ダイアログが出続けた時点で止める。
    assert time.monotonic() - started < DIALOG_GRACE_SECONDS + 8
    assert message_box.poll() is not None


def test_process_that_ends_by_itself_is_not_reported() -> None:
    process = subprocess.Popen([_PYTHON, "-c", "pass"])

    assert wait_for_exit(process, timeout=30) == (False, None)


def test_process_that_does_not_end_times_out() -> None:
    process = subprocess.Popen([_PYTHON, "-c", "import time; time.sleep(60)"])

    assert wait_for_exit(process, timeout=1) == (True, None)
    assert process.poll() is not None
