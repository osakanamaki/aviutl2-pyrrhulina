from pathlib import Path
from random import Random

from aviutl2_pyrrhulina import Effect, Project, TimelineObject
from aviutl2_pyrrhulina.script import (
    MovementParam,
    SettingItem,
    parse_script,
    read_script_file,
    read_scripts,
    unchecked_param_reasons,
    unknown_param_errors,
)

# 確かめを省いたときの警告の、理由の前の部分。
_NOT_CHECKED_BEFORE_LAUNCH = (
    "起動する前には確かめませんでした（描いた後に、AviUtl2 が認識した項目で確かめます）。"
)


def _parse(text: str, name: str = "my-effect"):
    return parse_script(name, Path(f"{name}.obj2"), 1, text.splitlines())


def _project(*effects: Effect) -> Project:
    return Project(320, 240, [TimelineObject(0, 0, 0, [*effects, Effect("標準描画")])])


def test_labels_are_the_aup2_keys_of_each_kind() -> None:
    # 項目名（.aup2 のキー）は、AviUtl2 2.1.20 で保存した .aup2 と突き合わせたもの。
    definition = _parse(
        "\n".join(
            [
                "--label:加工",
                "--track@tr:トラック,0,100,10",
                "--track@tr2:グループ名::表示名,0,100,10",
                "--track@gx:GX,0,100,0",
                "--track@gy:GY,0,100,0",
                "--trackgroup@gx,gy:GXY",
                "--check@ck:チェック,0",
                "--checksection@cs:セクション,true,false",
                "--color@col:色,0xffffff",
                "--colorlist@cl:基準色|中間色,0xffffff|0x888888,4,undefined|position",
                "--file@fl:ファイル",
                "--folder@fd:フォルダ",
                "--font@fn:フォント,MS UI Gothic",
                "--figure@fg:図形,三角形",
                "--select@sl:選択=1,A=0,B=1",
                "--text@tx:テキスト,abc",
                '--string@st:文字列,"x"',
                "--value@vl:数値,{1,2}",
                "--data@dt:8",
                "--group@ck:グループ",
                "--separator:区切り",
                "--hide@tr:ck==1",
                "--group",
                "obj.load('figure', '四角形', col, 100)",
                "--track@late:後,0,100,0",
            ]
        )
    )

    assert definition.param_names == [
        "トラック",
        "グループ名::表示名",
        "GX",
        "GY",
        "GXY",
        "チェック",
        "セクション",
        "色",
        "基準色",
        "ファイル",
        "フォルダ",
        "フォント",
        "図形",
        "選択",
        "テキスト",
        "文字列",
        "数値",
        "data.dt",
        "後",
    ]
    assert definition.unsupported_lines == ()


def test_only_valued_items_become_locals() -> None:
    # 実測: --trackgroup・--data・--track0 などは local を作らない。旧形式の --color: と --file: は作る。
    definition = _parse(
        "\n".join(
            [
                "--track@a:A,0,1,0",
                "--trackgroup@a,a:G",
                "--data@d:8",
                "--track0:速度,0,1,0",
                "--check0:旧,0",
                "--color:0xff0000",
                "--file:",
                "--value@v:値,{1,2}",
            ]
        )
    )

    assert [item.variable for item in definition.local_items] == ["a", "color", "file", "v"]
    assert definition.local_items[-1] == SettingItem("value", "値", "v", "{1,2}")
    assert definition.param_names == ["A", "G", "data.d", "速度", "旧", "色", "ファイル", "値"]


def test_dialog_and_unknown_settings_are_marked_unsupported() -> None:
    definition = _parse("--dialog:名前,dv=1;\n--TODO:あとで\n-- ふつうのコメント\n---- 区切り ----\n")

    assert definition.unsupported_lines == ("--dialog:名前,dv=1;", "--TODO:あとで")


def test_script_kind_is_read() -> None:
    assert _parse("--track@a:A,0,1,0\n").language == "luajit"
    assert _parse("--script:lua\n").language == "lua"


def test_multi_script_file_is_split_into_sections(tmp_path: Path) -> None:
    path = tmp_path / "@まとめ.obj2"
    path.write_text(
        "-- 最初の節より前\n@one\n--track@a:A,0,1,0\nx = 1\n@two\n--check@b:B,0\n", encoding="utf-8"
    )

    one, two = read_script_file(path)

    # 効果の名前は「節名@ファイル名」。本文は「@名前」の次の行から。
    assert (one.name, one.first_line, one.text, one.param_names) == (
        "one@まとめ",
        3,
        "--track@a:A,0,1,0\nx = 1",
        ["A"],
    )
    assert (two.name, two.first_line, two.param_names) == ("two@まとめ", 6, ["B"])


def test_scripts_are_read_down_to_one_subfolder(tmp_path: Path) -> None:
    (tmp_path / "sub" / "deeper").mkdir(parents=True)
    (tmp_path / "top.obj2").write_text("", encoding="utf-8")
    (tmp_path / "sub" / "inner.anm2").write_text("﻿--track@a:A,0,1,0\n", encoding="utf-8")
    (tmp_path / "sub" / "deeper" / "ignored.obj2").write_text("", encoding="utf-8")
    (tmp_path / "sub" / "note.txt").write_text("", encoding="utf-8")

    definitions = read_scripts(tmp_path)

    assert [definition.name for definition in definitions] == ["inner", "top"]
    assert definitions[0].param_names == ["A"]


def test_movement_params_are_read_in_order() -> None:
    # 形は AviUtl2 の lua.txt「トラックバー移動スクリプト」の 4 つ。
    lines = [
        "--twopoint",
        "--speed:1,0",
        "--timecontrol",
        "--param:15",
        "--param:最小,-300",
        "--param:加速/check,0",
        "--param:種別/select/直線=1/a=b=2,1",
        "return 0",
    ]

    definition = parse_script("move", Path("move.tra2"), 1, lines)

    assert definition.movement_params == (
        MovementParam("", "number", "15"),
        MovementParam("最小", "number", "-300"),
        MovementParam("加速", "check", "0"),
        MovementParam("種別", "select", "1", (("直線", "1"), ("a=b", "2"))),
    )
    # 移動方法の設定値は、効果の項目名ではない。
    assert definition.param_names == []
    assert definition.unsupported_lines == ()


def test_param_line_is_still_unsupported_in_other_scripts() -> None:
    definition = _parse("--param:a=1\n--twopoint")

    assert definition.movement_params == ()
    assert definition.unsupported_lines == ("--param:a=1", "--twopoint")


def test_misspelled_param_is_reported_with_known_names() -> None:
    scripts = [_parse("--track@size:サイズ,0,200,50,1\n--color@col:色,0xffffff\n", "square")]

    errors = unknown_param_errors(_project(Effect("square", {"大きさ": "100.00", "色": "ffffff"})), scripts)

    assert errors == ["レイヤー 0 の効果 square に項目「大きさ」はありません。あるのは: サイズ、色"]


def test_known_and_common_params_pass() -> None:
    scripts = [_parse("--track@size:サイズ,0,200,50,1\n", "square")]

    project = _project(Effect("square", {"サイズ": "100.00", "effect.hide": "1"}))

    assert unknown_param_errors(project, scripts) == []


def test_effects_that_cannot_be_checked_are_skipped() -> None:
    scripts = [
        _parse("--track@a:A,0,1,0\n", "twin"),
        _parse("--track@b:B,0,1,0\n", "twin"),
        _parse("--dialog:名前,dv=1;\n", "old"),
    ]
    project = _project(
        # 本体の効果（スクリプトの一覧に無い）
        Effect("図形", {"なんでも": "1"}),
        # 同じ名前のスクリプトが 2 つある
        Effect("twin", {"C": "1"}),
        # 読み方の分からない設定行がある
        Effect("old", {"なんでも": "1"}),
    )

    assert unknown_param_errors(project, scripts) == []


def test_skipped_check_is_explained_with_the_line() -> None:
    scripts = [_parse("--track@size:サイズ,0,100,50\n--TODO: あとで直す\n", "todo")]
    project = _project(Effect("todo", {"サイズ ": "1"}))

    # 項目名の誤り（末尾の空白）は確かめないが、そのことと理由の行を知らせる。
    assert unknown_param_errors(project, scripts) == []
    assert unchecked_param_reasons(project, scripts) == [
        f"効果 todo の項目名は、{_NOT_CHECKED_BEFORE_LAUNCH}"
        "読み方の分からない設定行があります: --TODO: あとで直す（todo.obj2）"
    ]


def test_comment_with_space_after_dashes_does_not_skip_check() -> None:
    scripts = [_parse("--track@size:サイズ,0,100,50\n-- TODO: あとで直す\n", "todo")]
    project = _project(Effect("todo", {"サイズ ": "1"}))

    assert unchecked_param_reasons(project, scripts) == []
    assert len(unknown_param_errors(project, scripts)) == 1


def test_skipped_check_of_twin_scripts_is_explained_once() -> None:
    scripts = [_parse("--track@a:A,0,1,0\n", "twin"), _parse("--track@b:B,0,1,0\n", "twin")]
    project = Project(
        320, 240, [TimelineObject(layer, 0, 0, [Effect("twin", {"C": "1"})]) for layer in (0, 1)]
    )

    assert unchecked_param_reasons(project, scripts) == [
        f"効果 twin の項目名は、{_NOT_CHECKED_BEFORE_LAUNCH}"
        "同じ名前のスクリプトが複数あります: twin.obj2、twin.obj2"
    ]


def test_effects_without_params_or_scripts_are_not_explained() -> None:
    scripts = [_parse("--TODO:\n", "todo")]
    project = _project(Effect("todo"), Effect("図形", {"サイズ": "1"}))

    assert unchecked_param_reasons(project, scripts) == []


def test_script_saved_in_shift_jis_is_read_with_reason(tmp_path: Path) -> None:
    # AviUtl2 も UTF-8 として読むので、Shift_JIS のスクリプトは項目名が文字化けしたまま動く（#39 の②）。
    path = tmp_path / "sjis.obj2"
    path.write_bytes(
        '-- 四角形を描く\n--track@size:サイズ,0,100,50\nobj.load("figure", "四角形")\n'.encode("cp932")
    )

    [definition] = read_script_file(path)

    assert "UTF-8 として読めない文字があります（1 行目）" in definition.encoding_error
    assert str(path) in definition.encoding_error
    assert definition.local_items[0].variable == "size"
    # 項目名は確かめず、確かめなかった理由として伝える。
    project = _project(Effect("sjis", {"サイズ": "10"}))
    assert unknown_param_errors(project, [definition]) == []
    assert unchecked_param_reasons(project, [definition]) == [
        f"効果 sjis の項目名は、{_NOT_CHECKED_BEFORE_LAUNCH}{definition.encoding_error}"
    ]


def test_encoding_error_points_to_first_unreadable_line_in_every_section(tmp_path: Path) -> None:
    path = tmp_path / "@multi.anm2"
    path.write_bytes(b"@a\n--track@x:X,0,1,0\n@b\n-- \x82\xa0\n")

    definitions = read_script_file(path)

    assert [definition.name for definition in definitions] == ["a@multi", "b@multi"]
    assert all("（4 行目）" in definition.encoding_error for definition in definitions)


def test_utf8_script_with_bom_has_no_encoding_error(tmp_path: Path) -> None:
    path = tmp_path / "bom.obj2"
    path.write_bytes("--track@size:サイズ,0,100,50\n".encode("utf-8-sig"))

    [definition] = read_script_file(path)

    assert definition.encoding_error == ""
    assert definition.param_names == ["サイズ"]


def test_encoding_error_line_is_correct_with_bom(tmp_path: Path) -> None:
    # BOM の 3 バイトの分だけ位置がずれると、1 つ前の行を指してしまう。
    path = tmp_path / "bom.obj2"
    path.write_bytes(b"\xef\xbb\xbf-- ok\n-- ok\n\x82\xa0\n")

    [definition] = read_script_file(path)

    assert "（3 行目）" in definition.encoding_error


def test_very_long_lines_are_read() -> None:
    long_text = "あ" * 1_000_000
    definition = _parse(f"--track@size:サイズ{long_text},0,100,50\n-- {long_text}\n--{long_text}\n")

    assert definition.param_names == [f"サイズ{long_text}"]
    assert definition.unsupported_lines == ()


# ファジングで使う文字。設定行の区切りになる文字を多めにして、設定行の形に近い行を作る。
_FUZZ_CHARACTERS = "--@@::,,||==//\\[]\t \"'a1Zあ\r\x00"


def test_random_setting_lines_do_not_raise(tmp_path: Path) -> None:
    # 種を固定して、失敗したときに同じ入力で再現できるようにする。
    random = Random(39)
    for _ in range(3000):
        lines = [
            random.choice(["--", "--track@", "--param:", "--select@a:", "@"])
            + "".join(random.choice(_FUZZ_CHARACTERS) for _ in range(random.randint(0, 24)))
            for _ in range(random.randint(0, 6))
        ]
        for file_name in ("fuzz.obj2", "fuzz.tra2"):
            parse_script("fuzz", Path(file_name), 1, lines)
    for index in range(200):
        path = tmp_path / f"@fuzz{index}.anm2"
        path.write_bytes(random.randbytes(random.randint(0, 200)))
        read_script_file(path)
