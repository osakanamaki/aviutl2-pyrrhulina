"""AviUtl2 が認識した効果の設定項目（#41）。

検証用プラグインの items 命令が、EDIT_HANDLE::enum_effect_item で読んだ項目を
「名前<TAB>種別の番号」の 1 行ずつで書く。名前は .aup2 に書く項目名（エイリアスファイルのキー）と同じ。

script.py はスクリプトのソースから項目を推し量るが、こちらは AviUtl2 が実際に作った項目なので、
本体の効果（図形・標準描画など）や、読み方の分からない設定行を持つスクリプトの項目も分かる。
"""

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path

from aviutl2_pyrrhulina.project import Project

# EDIT_HANDLE::EFFECT_ITEM_TYPE_* の番号と名前（plugin2.h）。今後追加される可能性がある。
ITEM_KINDS = {
    1: "integer",  # 整数
    2: "number",  # 数値（トラックバー）
    3: "check",  # チェックボックス
    4: "text",  # テキスト
    5: "string",  # 文字列
    6: "file",  # ファイル
    7: "color",  # 色
    8: "select",  # リスト選択
    9: "scene",  # シーン
    10: "range",  # レイヤー範囲
    11: "combo",  # リストと文字の複合
    12: "mask",  # マスク
    13: "font",  # フォント
    14: "figure",  # 図形
    15: "data",  # データ
    16: "folder",  # フォルダ
    17: "number_group",  # 数値（トラックバー）グループ
    18: "group",  # 設定グループ（設定値無し）
    19: "separator",  # セパレーター（設定値無し）
    20: "color_list",  # 色リスト
}


@dataclass(frozen=True)
class EffectItem:
    """AviUtl2 が認識した設定項目 1 つ。"""

    name: str
    # ITEM_KINDS の名前。知らない番号は「unknown(番号)」。
    kind: str


def parse_items_file(text: str) -> tuple[EffectItem, ...]:
    """検証用プラグインが書いた項目のファイル（名前<TAB>種別の番号）を読む。"""
    items = []
    for line in text.splitlines():
        if not line:
            continue
        name, number = line.rsplit("\t", 1)
        kind = ITEM_KINDS.get(int(number), f"unknown({number})")
        items.append(EffectItem(name, kind))
    return tuple(items)


def effect_names(project: Project) -> tuple[str, ...]:
    """project に使われている効果の名前（重複なし、出てきた順）。"""
    names: list[str] = []
    for timeline_object in project.objects:
        for effect in timeline_object.effects:
            if effect.name not in names:
                names.append(effect.name)
    return tuple(names)


def unrecognized_param_errors(
    project: Project, effect_items: Mapping[str, Sequence[EffectItem]]
) -> list[str]:
    """project の効果に渡した項目名のうち、AviUtl2 が認識していないものを、理由の分かる文にする。

    AviUtl2 は知らない項目を無視して既定値で描くので、打ち間違いに気づけない。
    「effect.」で始まる項目は、効果に共通の項目なので確かめない。
    effect_items に無い効果（項目を読まなかったもの）は確かめない。
    """
    errors = []
    for timeline_object in project.objects:
        for effect in timeline_object.effects:
            if effect.name not in effect_items:
                continue
            known = [item.name for item in effect_items[effect.name]]
            for key in effect.params:
                if key.startswith("effect.") or key in known:
                    continue
                listed = "、".join(known) if known else "（項目なし）"
                errors.append(
                    f"レイヤー {timeline_object.layer} の効果 {effect.name} に、"
                    f"AviUtl2 が認識した項目「{key}」はありません。あるのは: {listed}"
                )
    return errors


def read_items_files(paths: Mapping[str, Path]) -> dict[str, tuple[EffectItem, ...]]:
    """効果の名前と、検証用プラグインが書いた項目のファイルから、項目の一覧を読む。"""
    return {name: parse_items_file(path.read_text(encoding="utf-8")) for name, path in paths.items()}
