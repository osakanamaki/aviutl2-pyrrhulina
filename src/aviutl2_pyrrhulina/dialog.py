"""AviUtl2 が出したダイアログを、外から見つけて文言を読む（#40）。

AviUtl2 はダイアログを出すと、閉じられるまでそこで止まる。検証用の起動では誰も閉じないので、
これまでは時間切れとしか分からなかった。ダイアログは Windows の標準のダイアログ（クラス名 "#32770"）なので、
Win32 の EnumWindows・EnumChildWindows で、題名・本文・ボタンの文言を読める。

検証用プラグインより先に出るダイアログ（本体が古く、プラグインが読み込まれないとき）もあるので、
プラグインの中ではなく、起動した側（Python）で探す。ウィンドウを隠して起動しても、ダイアログは表示される（#43）。
"""

import ctypes
import ctypes.wintypes as wt
from dataclasses import dataclass

# Windows の標準のダイアログのクラス名。MessageBox もこれで作られる。
DIALOG_CLASS = "#32770"

_user32 = ctypes.WinDLL("user32", use_last_error=True)
_WNDENUMPROC = ctypes.WINFUNCTYPE(wt.BOOL, wt.HWND, wt.LPARAM)
_user32.EnumWindows.argtypes = [_WNDENUMPROC, wt.LPARAM]
_user32.EnumWindows.restype = wt.BOOL
_user32.EnumChildWindows.argtypes = [wt.HWND, _WNDENUMPROC, wt.LPARAM]
_user32.EnumChildWindows.restype = wt.BOOL
_user32.GetWindowThreadProcessId.argtypes = [wt.HWND, ctypes.POINTER(wt.DWORD)]
_user32.GetWindowThreadProcessId.restype = wt.DWORD
_user32.IsWindowVisible.argtypes = [wt.HWND]
_user32.IsWindowVisible.restype = wt.BOOL
_user32.GetClassNameW.argtypes = [wt.HWND, wt.LPWSTR, ctypes.c_int]
_user32.GetClassNameW.restype = ctypes.c_int
_user32.GetWindowTextLengthW.argtypes = [wt.HWND]
_user32.GetWindowTextLengthW.restype = ctypes.c_int
_user32.GetWindowTextW.argtypes = [wt.HWND, wt.LPWSTR, ctypes.c_int]
_user32.GetWindowTextW.restype = ctypes.c_int


@dataclass(frozen=True)
class Dialog:
    """見つけたダイアログ。"""

    # ウィンドウハンドル。同じダイアログが出続けているかを見分けるのに使う。
    handle: int
    title: str
    # 本文（Static）の文言。空白だけのものは除く。
    texts: tuple[str, ...]
    # ボタンの文言。
    buttons: tuple[str, ...]

    def describe(self) -> str:
        """エラーの文に載せる形。本文の改行は、行ごとに字下げする。"""
        lines = [f"題名: {self.title}"]
        for text in self.texts:
            lines += [f"  {line}" for line in text.splitlines()]
        if self.buttons:
            lines.append("ボタン: " + " ".join(f"[{button}]" for button in self.buttons))
        return "\n".join(lines)

    def contains(self, text: str) -> bool:
        return text in self.title or any(text in body for body in self.texts)


def find_dialogs(pid: int) -> list[Dialog]:
    """プロセス pid が表示しているダイアログを、見つけた順に返す。"""
    handles: list[int] = []

    def on_window(hwnd: int, _: int) -> bool:
        window_pid = wt.DWORD()
        _user32.GetWindowThreadProcessId(hwnd, ctypes.byref(window_pid))
        if window_pid.value == pid and _user32.IsWindowVisible(hwnd) and _class_name(hwnd) == DIALOG_CLASS:
            handles.append(hwnd)
        return True

    _user32.EnumWindows(_WNDENUMPROC(on_window), 0)
    return [_read_dialog(handle) for handle in handles]


def _read_dialog(hwnd: int) -> Dialog:
    texts: list[str] = []
    buttons: list[str] = []

    def on_child(child: int, _: int) -> bool:
        if not _user32.IsWindowVisible(child):
            return True
        class_name = _class_name(child)
        text = _window_text(child)
        if class_name == "Static" and text.strip():
            texts.append(text)
        elif class_name == "Button" and text.strip():
            buttons.append(text)
        return True

    _user32.EnumChildWindows(hwnd, _WNDENUMPROC(on_child), 0)
    return Dialog(hwnd, _window_text(hwnd), tuple(texts), tuple(buttons))


def _class_name(hwnd: int) -> str:
    buffer = ctypes.create_unicode_buffer(256)
    _user32.GetClassNameW(hwnd, buffer, len(buffer))
    return buffer.value


def _window_text(hwnd: int) -> str:
    length = _user32.GetWindowTextLengthW(hwnd)
    buffer = ctypes.create_unicode_buffer(length + 1)
    _user32.GetWindowTextW(hwnd, buffer, len(buffer))
    return buffer.value
