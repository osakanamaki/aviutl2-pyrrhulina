"""AviUtl2 同梱の Lua で読み込みを確かめるテスト。AviUtl2 は起動しないが、DLL が要る。"""

import os
from pathlib import Path

import pytest

from aviutl2_pyrrhulina.environment import DEFAULT_APP_DIR
from aviutl2_pyrrhulina.lua_check import LuaUnavailableError, check_scripts, injected_source
from aviutl2_pyrrhulina.script import parse_script, read_script_file

APP_DIR = Path(os.environ.get("AVIUTL2_APP", DEFAULT_APP_DIR))

needs_lua = pytest.mark.skipif(
    not (APP_DIR / "luaJIT.dll").exists(), reason=f"AviUtl2 の Lua が見つかりません: {APP_DIR}"
)


def _write(folder: Path, name: str, text: str) -> Path:
    path = folder / "mine" / name
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")
    return path


def _check(path: Path) -> list[str]:
    return check_scripts(read_script_file(path), APP_DIR)


def test_settings_are_injected_on_the_first_line_like_aviutl2() -> None:
    definition = parse_script(
        "x", Path("x.obj2"), 3, ["--track@a:A,0,1,0", "--value@v:値,{1,2}", "--data@d:8", "print(a)"]
    )

    # 行番号がずれないよう、改行を足さずに 1 行目の前に置く。節の位置までは空行で埋める。
    assert (
        injected_source(definition)
        == "\n\nlocal a=nil;local v={1,2};--track@a:A,0,1,0\n--value@v:値,{1,2}\n--data@d:8\nprint(a)"
    )


@needs_lua
def test_script_that_loads_has_no_errors(tmp_path: Path) -> None:
    path = _write(
        tmp_path, "ok.obj2", "--track@値1:値1,0,1,0\nlocal 値2 = 値1 + 1\nobj.load('figure', '四角形')\n"
    )

    assert _check(path) == []


@needs_lua
def test_syntax_error_is_reported_with_the_line_of_the_file(tmp_path: Path) -> None:
    path = _write(tmp_path, "broken.obj2", "--track@a:A,0,1,0\nlocal x =\nif\n")

    assert _check(path) == ["mine/broken.obj2:3: unexpected symbol near 'if'"]


@needs_lua
@pytest.mark.parametrize(("local_count", "fails"), [(198, False), (199, True)])
def test_settings_count_toward_the_200_locals_limit(tmp_path: Path, local_count: int, fails: bool) -> None:
    # AviUtl2 2.1.20 で実測: 設定項目 2 個 + local 198 個は読める、199 個で失敗する。
    lines = ["--track@s1:S1,0,1,0", "--check@s2:S2,0", *(f"local v{i} = {i}" for i in range(local_count))]
    path = _write(tmp_path, "many.obj2", "\n".join(lines) + "\n")

    errors = _check(path)

    if fails:
        assert errors == [f"mine/many.obj2:{len(lines)}: main function has more than 200 local variables"]
    else:
        assert errors == []


@needs_lua
def test_broken_default_of_value_is_reported(tmp_path: Path) -> None:
    # AviUtl2 は --value@ の既定値を、そのまま Lua の式として差し込む。
    path = _write(tmp_path, "value.obj2", "--value@v:値,{1,\nprint(v)\n")

    assert _check(path) == ["mine/value.obj2:1: unexpected symbol near ';'"]


@needs_lua
def test_lua_script_is_checked_with_lua51(tmp_path: Path) -> None:
    # goto は LuaJIT では書けるが、Lua 5.1 では書けない。
    jit = _write(tmp_path, "jit.obj2", "goto done\n::done::\n")
    lua = _write(tmp_path, "lua.obj2", "--script:lua\ngoto done\n::done::\n")

    assert _check(jit) == []
    assert len(_check(lua)) == 1 and _check(lua)[0].startswith("mine/lua.obj2:2:")


@needs_lua
def test_section_errors_have_the_effect_name_and_file_line(tmp_path: Path) -> None:
    path = _write(tmp_path, "@まとめ.obj2", "@one\nx = 1\n@two\n--track@a:A,0,1,0\nlocal y =\nif\n")

    assert _check(path) == ["two@まとめ: mine/@まとめ.obj2:6: unexpected symbol near 'if'"]


def test_missing_dll_is_reported(tmp_path: Path) -> None:
    path = _write(tmp_path, "ok.obj2", "x = 1\n")

    with pytest.raises(LuaUnavailableError, match="見つかりません"):
        check_scripts(read_script_file(path), tmp_path)
