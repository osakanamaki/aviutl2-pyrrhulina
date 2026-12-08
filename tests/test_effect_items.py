"""AviUtl2 が認識した設定項目の読み取りと、項目名の確かめ。AviUtl2 は起動しない。"""

from aviutl2_pyrrhulina import Effect, EffectItem, Project, TimelineObject
from aviutl2_pyrrhulina.effect_items import effect_names, parse_items_file, unrecognized_param_errors


def test_items_file_is_read_with_kind_names() -> None:
    # 検証用プラグインは「名前<TAB>種別の番号」を 1 行ずつ書く（標準描画の一部を実測した形）。
    text = "X\t2\nGroup\t17\n合成モード\t8\n"

    assert parse_items_file(text) == (
        EffectItem("X", "number"),
        EffectItem("Group", "number_group"),
        EffectItem("合成モード", "select"),
    )


def test_unknown_kind_number_is_kept_as_unknown() -> None:
    assert parse_items_file("新しい項目\t99\n") == (EffectItem("新しい項目", "unknown(99)"),)


def test_effect_without_items_is_read_as_empty() -> None:
    assert parse_items_file("") == ()


def test_effect_names_are_listed_once_in_order() -> None:
    project = Project(
        320,
        240,
        [
            TimelineObject(0, 0, 9, [Effect("図形"), Effect("標準描画")]),
            TimelineObject(1, 0, 9, [Effect("ぼかし"), Effect("標準描画")]),
        ],
    )

    assert effect_names(project) == ("図形", "標準描画", "ぼかし")


def _figure_project(params: dict[str, object]) -> Project:
    return Project(320, 240, [TimelineObject(2, 0, 9, [Effect("図形", params)])])


_FIGURE_ITEMS = {"図形": (EffectItem("サイズ", "number"), EffectItem("色", "color"))}


def test_param_unknown_to_aviutl2_is_explained_with_known_items() -> None:
    errors = unrecognized_param_errors(_figure_project({"大きさ": "10"}), _FIGURE_ITEMS)

    assert errors == [
        "レイヤー 2 の効果 図形 に、AviUtl2 が認識した項目「大きさ」はありません。あるのは: サイズ、色"
    ]


def test_known_params_and_common_params_pass() -> None:
    project = _figure_project({"サイズ": "10", "色": "ff0000", "effect.hide": "0"})

    assert unrecognized_param_errors(project, _FIGURE_ITEMS) == []


def test_effects_whose_items_were_not_read_are_not_checked() -> None:
    assert unrecognized_param_errors(_figure_project({"大きさ": "10"}), {}) == []
