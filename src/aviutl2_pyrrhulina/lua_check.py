"""AviUtl2 を起動せずに、同梱の Lua でスクリプトを読み込めるかを確かめる。

読み込む（コンパイルする）だけで実行はしないので、obj などが無くても確かめられる。
見つかるのは、構文エラーと、設定項目と本文の最上位の local を合わせて 200 個という上限など、
読み込みの時点で分かる間違い。実行時のエラーは、描画しないと分からない。

AviUtl2 と同じく、設定項目を「local 変数名=値;」として本文の 1 行目の前に同じ行で差し込む
（script.py の冒頭を参照）。改行を足さないので、エラーの行番号は元のファイルと同じになる。
差し込む値は、--value@ は既定値の式そのまま（AviUtl2 と同じ）、ほかは nil にする。
値の種類は読み込みの成否に関わらないため。

AviUtl2 は既定で luaJIT.dll（LuaJIT 2.1）、--script:lua なら lua.dll（Lua 5.1）を使う。
どちらも AviUtl2 のフォルダにあり、64 ビットの DLL なので、64 ビットの Python から読み込む。
"""

import ctypes
import json
import os
import struct
import subprocess
import sys
from collections.abc import Mapping, Sequence
from pathlib import Path

from aviutl2_pyrrhulina.script import ScriptDefinition

# スクリプトの種別と、AviUtl2 のフォルダにある DLL の名前。
LUA_DLL_NAMES = {"luajit": "luaJIT.dll", "lua": "lua.dll"}


class ScriptLoadError(Exception):
    """AviUtl2 が読み込めないスクリプトがあるとき。"""


class LuaUnavailableError(Exception):
    """Lua の DLL を読み込めないとき（DLL が無い、32 ビットの Python など）。"""


class _LuaLibrary:
    """Lua の DLL のうち、読み込みの確かめに使う関数。"""

    def __init__(self, dll_path: Path) -> None:
        if struct.calcsize("P") != 8:
            raise LuaUnavailableError("AviUtl2 の Lua は 64 ビットなので、64 ビットの Python が必要です")
        if not dll_path.is_file():
            raise LuaUnavailableError(f"Lua の DLL が見つかりません: {dll_path}")
        try:
            dll = ctypes.CDLL(str(dll_path))
        except OSError as error:
            raise LuaUnavailableError(f"Lua の DLL を読み込めません: {dll_path}（{error}）") from error

        # lua_State* luaL_newstate(void)
        self.new_state = dll.luaL_newstate
        self.new_state.restype = ctypes.c_void_p
        self.new_state.argtypes = []
        # int luaL_loadbuffer(lua_State* L, const char* buff, size_t sz, const char* name)
        # Lua 5.1 と LuaJIT のどちらにもある（Lua 5.2 以降ではマクロになり、DLL には無い）。
        self.load_buffer = dll.luaL_loadbuffer
        self.load_buffer.restype = ctypes.c_int
        self.load_buffer.argtypes = [ctypes.c_void_p, ctypes.c_char_p, ctypes.c_size_t, ctypes.c_char_p]
        # const char* lua_tolstring(lua_State* L, int index, size_t* len)
        self.to_string = dll.lua_tolstring
        self.to_string.restype = ctypes.c_char_p
        self.to_string.argtypes = [ctypes.c_void_p, ctypes.c_int, ctypes.POINTER(ctypes.c_size_t)]
        # void lua_close(lua_State* L)
        self.close = dll.lua_close
        self.close.restype = None
        self.close.argtypes = [ctypes.c_void_p]

    def load_error(self, source: str, chunk_name: str) -> str | None:
        """source を読み込めなければ、そのエラーの文。読み込めれば None。"""
        state = self.new_state()
        if not state:
            raise LuaUnavailableError("Lua の状態を作れませんでした（メモリ不足など）")
        try:
            data = source.encode("utf-8")
            status = self.load_buffer(state, data, len(data), chunk_name.encode("utf-8"))
            if status == 0:
                return None
            # 失敗すると、スタックの一番上にエラーの文が積まれる。
            message = self.to_string(state, -1, None)
            return (
                message.decode("utf-8", errors="replace")
                if message
                else f"読み込みに失敗しました（{status}）"
            )
        finally:
            self.close(state)


def injected_source(definition: ScriptDefinition) -> str:
    """AviUtl2 と同じく、設定項目の local を差し込んだ本文。

    複数登録のファイルの節は、前に空行を足して、行番号をファイルの行番号にそろえる。
    """
    declarations = []
    for item in definition.local_items:
        value = item.default.strip() if item.kind == "value" and item.default.strip() else "nil"
        declarations.append(f"local {item.variable}={value};")
    padding = "\n" * (definition.first_line - 1)
    return padding + "".join(declarations) + definition.text


def check_scripts(definitions: Sequence[ScriptDefinition], app_dir: Path) -> list[str]:
    """definitions を app_dir の Lua で読み込み、読み込めなかったものの理由を返す。

    理由は「フォルダ名/ファイル名:行番号: エラーの文」の形（Lua のエラーの形のまま）。
    Lua はエラーの文のファイル名を 60 バイトほどで切り詰めるので、フルパスではなく、
    Script フォルダの下のフォルダ名（aviutl2_scripts のキー）とファイル名にする。
    複数登録のファイルでは、先頭に効果の名前を付ける。
    Lua の DLL を読み込めないときは LuaUnavailableError。

    読み込みは別のプロセスで行う。LuaJIT は Windows では構文エラーを SEH の例外で伝えるので、
    pytest の faulthandler が、捕まえられた例外まで「Windows fatal exception」と出してしまうため。
    DLL の中で落ちても、テストのプロセスを巻き込まないようにもなる。
    """
    jobs = []
    for definition in definitions:
        # 「@」で始まる chunk 名は、エラーの文でそのままファイル名として使われる。
        chunk_name = f"@{definition.path.parent.name}/{definition.path.name}"
        prefix = f"{definition.name}: " if definition.path.name.startswith("@") else ""
        jobs.append(
            {
                "language": definition.language,
                "chunk_name": chunk_name,
                "source": injected_source(definition),
                "prefix": prefix,
            }
        )
    if not jobs:
        return []

    request = json.dumps({"app_dir": str(app_dir), "jobs": jobs})
    # faulthandler を有効にする環境変数は渡さない（上の理由）。
    environment = {key: value for key, value in os.environ.items() if key != "PYTHONFAULTHANDLER"}
    completed = subprocess.run(
        [sys.executable, "-m", "aviutl2_pyrrhulina.lua_check"],
        input=request.encode("utf-8"),
        capture_output=True,
        env=environment,
        timeout=60,
        check=False,
    )
    if completed.returncode != 0:
        stderr = completed.stderr.decode("utf-8", errors="replace")
        raise RuntimeError(
            f"スクリプトの読み込みの検査が異常終了しました（{completed.returncode}）:\n{stderr}"
        )
    response = json.loads(completed.stdout.decode("utf-8"))
    if "unavailable" in response:
        raise LuaUnavailableError(response["unavailable"])
    return response["errors"]


def _check_jobs(app_dir: Path, jobs: Sequence[Mapping[str, str]]) -> list[str]:
    """別のプロセスの側で、jobs を Lua で読み込む。"""
    libraries: dict[str, _LuaLibrary] = {}
    errors = []
    for job in jobs:
        language = job["language"]
        if language not in libraries:
            libraries[language] = _LuaLibrary(app_dir / LUA_DLL_NAMES[language])
        error = libraries[language].load_error(job["source"], job["chunk_name"])
        if error is not None:
            errors.append(job["prefix"] + error)
    return errors


def main() -> int:
    """check_scripts が別のプロセスとして呼ぶ入口。標準入力の JSON を読み、結果を JSON で書く。"""
    request = json.loads(sys.stdin.buffer.read().decode("utf-8"))
    try:
        response: dict[str, object] = {"errors": _check_jobs(Path(request["app_dir"]), request["jobs"])}
    except LuaUnavailableError as error:
        response = {"unavailable": str(error)}
    sys.stdout.buffer.write(json.dumps(response).encode("utf-8"))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
