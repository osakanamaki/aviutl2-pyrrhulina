"""スクリプトファイル（.obj2 など）の設定行を読む。

AviUtl2 2.1.20 で実測した動き（lua.txt の「設定項目」も参照）:

- 設定行は、ファイルの先頭に限らず、行頭が「--種類@変数名:」「--種類:」の行ならどこにあっても読まれる。
- 値を持つ設定項目（--track@ など）は、本文の 1 行目の前に、同じ行で「local 変数名=既定値;」として
  差し込まれる。改行を足さないので、エラーの行番号は元のファイルと同じになる。
  --value@ の既定値は Lua の式としてそのまま差し込まれるので、壊れていると構文エラーになる。
- 旧形式の --color: と --file: は、それぞれ local color と local file になる。
  --track0: や --check0: は obj.track0 などで読むので local を作らない。--dialog: はグローバル変数を作る。
- .aup2 の項目名（キー）は、設定行の項目名そのもの（「yyy::xxx」も「::」を含めたまま）。
  --colorlist@ は最初の項目名（「|」の前）、--data@ は「data.登録名」。
- ファイル名が「@」で始まるファイルは、行頭の「@名前」で区切った節ごとに 1 つのスクリプトになる。
  効果の名前は「名前@ファイル名（@ と拡張子を除く）」。節の 1 行目は「@名前」の次の行。
- 移動方法のスクリプト（.tra2）の --param: は、効果の項目ではなく、移動方法の設定値を作る。
  .aup2 では、動かすトラックバーの値の後ろに「0,100,移動方法,0|設定値1,設定値2」と、定義した順に書く。
"""

import codecs
import re
from collections.abc import Sequence
from dataclasses import dataclass, replace
from pathlib import Path

from aviutl2_pyrrhulina.project import Project

# AviUtl2 が読むスクリプトファイルの拡張子。
SCRIPT_SUFFIXES = {".anm2", ".obj2", ".cam2", ".scn2", ".tra2", ".mod2"}

# 値を持ち、local 変数として差し込まれる設定項目（--種類@変数名:項目名,...）。
_LOCAL_KINDS = {
    "track",
    "check",
    "checksection",
    "color",
    "colorlist",
    "file",
    "folder",
    "font",
    "figure",
    "select",
    "text",
    "string",
    "value",
}
# 旧形式の、番号で読む設定項目（--track0:項目名,... / --check0:項目名,...）。
_NUMBERED_KINDS = {"track", "check"}
# 旧形式で、決まった名前の local と項目名になるもの（--color:既定値 / --file:）。
_OLD_LOCALS = {"color": ("color", "色"), "file": ("file", "ファイル")}
# 項目を作らない設定行。
_NO_ITEM_KINDS = {
    "group",
    "separator",
    "hide",
    "label",
    "information",
    "script",
    "require",
    "filter",
    "hidemenu",
}
# 移動方法のスクリプト（.tra2）だけで使う、項目を作らない設定行。
_MOVEMENT_NO_ITEM_KINDS = {"twopoint", "speed", "timecontrol"}
_MOVEMENT_SUFFIX = ".tra2"
# 対応していない旧形式。1 行から複数の項目ができ、名前の規則が込み入っている。
_UNSUPPORTED_KINDS = {"dialog", "param"}

# 「--種類」「--種類@変数名」の後に「:」以降が続く（続かない --filter などもある）。
_SETTING_LINE = re.compile(r"^--([A-Za-z]+)(\d*)(?:@([^:]*))?(?::(.*))?$")
# 複数登録のファイルで、節の始まりの行。
_SECTION_LINE = re.compile(r"^@(.+)$")


@dataclass(frozen=True)
class SettingItem:
    """設定行 1 行から読んだ設定項目。"""

    kind: str
    # .aup2 に書く項目名（キー）。
    label: str
    # AviUtl2 が差し込む local 変数の名前。local を作らないときは None。
    variable: str | None = None
    # --value@ の既定値（Lua の式としてそのまま差し込まれる）。
    default: str = ""


@dataclass(frozen=True)
class MovementParam:
    """移動方法のスクリプト（.tra2）の --param: 1 行から読んだ設定値。"""

    # 項目名。「--param:初期値」の形では付けられないので、空になる。
    label: str
    # "number"（数値）、"check"（チェックボックス。0 か 1）、"select"（リスト選択）。
    kind: str
    default: str
    # リスト選択の、選択肢の名前と値。
    choices: tuple[tuple[str, str], ...] = ()


@dataclass(frozen=True)
class ScriptDefinition:
    """1 つのスクリプト（効果）。複数登録のファイルでは、節ごとに 1 つ。"""

    # 効果の名前（.aup2 の effect.name）。
    name: str
    path: Path
    # 本文の 1 行目が、ファイルの何行目か。
    first_line: int
    # 本文（複数登録のファイルでは、その節の「@名前」の次の行から）。
    text: str
    items: tuple[SettingItem, ...]
    # "luajit" か "lua"（--script:lua のとき）。
    language: str = "luajit"
    # 読み方の分からない設定行。あれば項目名の一覧は不完全なので、項目名を確かめない。
    unsupported_lines: tuple[str, ...] = ()
    # 移動方法の設定値（.tra2 だけ）。効果の項目名ではないので、items とは分ける。
    # 並びは定義した順で、.aup2 に書く順と同じ。
    movement_params: tuple[MovementParam, ...] = ()
    # UTF-8 として読めなかったときの説明（読めたときは空）。AviUtl2 も UTF-8 として読むので、
    # Shift_JIS などで保存すると、項目名や文字列が文字化けしたまま、エラーにならずに動いてしまう。
    encoding_error: str = ""

    @property
    def param_names(self) -> list[str]:
        """.aup2 に書ける項目名（重複を除き、設定行の順）。"""
        return list(dict.fromkeys(item.label for item in self.items))

    @property
    def local_items(self) -> list[SettingItem]:
        """AviUtl2 が本文の前に local として差し込む設定項目。"""
        return [item for item in self.items if item.variable is not None]


def read_scripts(script_dir: Path) -> list[ScriptDefinition]:
    """script_dir の直下と、一つ下のフォルダにあるスクリプトを読む（AviUtl2 が読むのはそこまで）。"""
    candidates = [*script_dir.glob("*"), *script_dir.glob("*/*")]
    paths = sorted(path for path in candidates if path.is_file() and path.suffix.lower() in SCRIPT_SUFFIXES)
    definitions = []
    for path in paths:
        definitions += read_script_file(path)
    return definitions


def read_script_file(path: Path) -> list[ScriptDefinition]:
    """1 つのファイルを読む。複数登録のファイル（名前が @ で始まる）は、節ごとに分ける。"""
    text, encoding_error = _read_utf8(path)
    lines = text.splitlines()
    if not path.name.startswith("@"):
        return [replace(parse_script(path.stem, path, 1, lines), encoding_error=encoding_error)]

    file_name = path.stem.removeprefix("@")
    definitions = []
    section_name: str | None = None
    section_first_line = 0
    section_lines: list[str] = []
    for line_number, line in enumerate(lines, start=1):
        match = _SECTION_LINE.match(line)
        if match is None:
            section_lines.append(line)
            continue
        if section_name is not None:
            definitions.append(
                parse_script(f"{section_name}@{file_name}", path, section_first_line, section_lines)
            )
        # 最初の節より前の行は、どのスクリプトにも入らない。
        section_name = match.group(1).strip()
        section_first_line = line_number + 1
        section_lines = []
    if section_name is not None:
        definitions.append(
            parse_script(f"{section_name}@{file_name}", path, section_first_line, section_lines)
        )
    return [replace(definition, encoding_error=encoding_error) for definition in definitions]


def _read_utf8(path: Path) -> tuple[str, str]:
    """path を UTF-8 として読む。戻り値は（本文、読めなかったときの説明）。

    読めない文字があっても止めずに「\ufffd」に置き換えて読み、説明に最初の行番号を入れる。
    """
    # 読めない文字の位置（error.start）と行の数え方がずれないよう、BOM を先に外す。
    data = path.read_bytes().removeprefix(codecs.BOM_UTF8)
    try:
        return data.decode("utf-8"), ""
    except UnicodeDecodeError as error:
        line_number = data[: error.start].count(b"\n") + 1
        message = (
            f"UTF-8 として読めない文字があります（{line_number} 行目）。"
            f"AviUtl2 も UTF-8 として読むので、項目名や文字列が文字化けします。"
            f"UTF-8 で保存し直してください: {path}"
        )
        return data.decode("utf-8", errors="replace"), message


def parse_script(name: str, path: Path, first_line: int, lines: Sequence[str]) -> ScriptDefinition:
    """本文の行から設定行を読み、ScriptDefinition にする。"""
    items: list[SettingItem] = []
    unsupported: list[str] = []
    movement_params: list[MovementParam] = []
    is_movement = path.suffix.lower() == _MOVEMENT_SUFFIX
    language = "luajit"
    for line in lines:
        match = _SETTING_LINE.match(line.rstrip())
        if match is None:
            continue
        kind, number, variable, rest = match.groups()
        if kind == "script" and rest is not None and rest.strip().lower() == "lua":
            language = "lua"
        if is_movement and variable is None and not number:
            if kind == "param" and rest is not None:
                movement_params.append(_movement_param(rest))
                continue
            if kind in _MOVEMENT_NO_ITEM_KINDS:
                continue
        item = _setting_item(kind, number, variable, rest)
        if item is not None:
            items.append(item)
        elif _is_unsupported(kind, number, variable):
            unsupported.append(line)
    return ScriptDefinition(
        name,
        path,
        first_line,
        "\n".join(lines),
        tuple(items),
        language,
        tuple(unsupported),
        tuple(movement_params),
    )


def _movement_param(text: str) -> MovementParam:
    """--param: の後ろを読む。形は次の 4 つ（AviUtl2 の lua.txt「トラックバー移動スクリプト」）。

    - 初期値
    - 項目名,初期値
    - 項目名/check,初期値
    - 項目名/select/選択肢=値/選択肢=値,初期値
    """
    definition, _, default = text.rpartition(",")
    label, *options = definition.split("/")
    if options == ["check"]:
        return MovementParam(label, "check", default.strip())
    if options and options[0] == "select":
        choices = []
        for option in options[1:]:
            # 選択肢の名前にも「=」を使えるので、最後の「=」で分ける。
            name, _, value = option.rpartition("=")
            choices.append((name, value.strip()))
        return MovementParam(label, "select", default.strip(), tuple(choices))
    # 知らない指定が付いていても、名前を失わないよう、そのまま項目名にする。
    return MovementParam(definition, "number", default.strip())


def _setting_item(kind: str, number: str, variable: str | None, rest: str | None) -> SettingItem | None:
    """設定行 1 行を SettingItem にする。項目を作らない行や、読み方の分からない行は None。"""
    text = rest or ""
    # 項目名は最初の「,」の前。
    label = text.split(",")[0]
    if variable is not None and not number:
        if kind in _LOCAL_KINDS:
            if kind == "colorlist":
                label = label.split("|")[0]
            if kind == "select":
                # --select@変数名:項目名=既定値,選択肢=値,...
                label = label.split("=")[0]
            default = text.split(",", 1)[1] if kind == "value" and "," in text else ""
            return SettingItem(kind, label, variable, default)
        if kind == "trackgroup":
            return SettingItem(kind, label)
        if kind == "data":
            return SettingItem(kind, f"data.{variable}")
        return None
    if variable is None and number and kind in _NUMBERED_KINDS:
        return SettingItem(f"{kind}{number}", label)
    if variable is None and not number and kind in _OLD_LOCALS:
        local_name, old_label = _OLD_LOCALS[kind]
        return SettingItem(kind, old_label, local_name)
    return None


def _is_unsupported(kind: str, number: str, variable: str | None) -> bool:
    """項目を作るかもしれないのに、読み方が分からない設定行か。"""
    # 項目を作らないと分かっている種類のほかは、読み方が分からないものとする。
    # 知らない種類はコメント（例: --TODO:）の可能性もあるが、項目かもしれないので確かめを省く側に倒す。
    is_known_no_item = kind in _NO_ITEM_KINDS and not number
    return not is_known_no_item


def unknown_param_errors(project: Project, scripts: Sequence[ScriptDefinition]) -> list[str]:
    """project の効果の項目名のうち、スクリプトの設定行に無いものを、理由の分かる文にする。

    確かめるのは、名前が 1 つのスクリプトだけに当たり、設定行をすべて読めた効果だけ。
    本体の効果（図形・標準描画など）や、同じ名前のスクリプトが複数あるものは確かめない。
    「effect.」で始まる項目は、効果に共通の項目なので確かめない。
    """
    by_name: dict[str, list[ScriptDefinition]] = {}
    for definition in scripts:
        by_name.setdefault(definition.name, []).append(definition)

    errors = []
    for timeline_object in project.objects:
        for effect in timeline_object.effects:
            definitions = by_name.get(effect.name, [])
            if len(definitions) != 1 or definitions[0].unsupported_lines or definitions[0].encoding_error:
                continue
            known = definitions[0].param_names
            for key in effect.params:
                if key.startswith("effect.") or key in known:
                    continue
                listed = "、".join(known) if known else "（項目なし）"
                errors.append(
                    f"レイヤー {timeline_object.layer} の効果 {effect.name} に項目「{key}」はありません。"
                    f"あるのは: {listed}"
                )
    return errors


def unchecked_param_reasons(project: Project, scripts: Sequence[ScriptDefinition]) -> list[str]:
    """項目を渡したのに、unknown_param_errors が確かめを省いたスクリプトの効果と、その理由。

    確かめが効いていないことに気づけるよう、警告に使う。
    「--TODO:」のようなコメントも、読み方の分からない設定行として確かめを省く理由になる。
    本体の効果（スクリプトの一覧に無いもの）は、もともと確かめないので含めない。
    """
    by_name: dict[str, list[ScriptDefinition]] = {}
    for definition in scripts:
        by_name.setdefault(definition.name, []).append(definition)

    reasons: list[str] = []
    for timeline_object in project.objects:
        for effect in timeline_object.effects:
            definitions = by_name.get(effect.name, [])
            if not effect.params or not definitions:
                continue
            if len(definitions) > 1:
                paths = "、".join(str(definition.path) for definition in definitions)
                reason = f"同じ名前のスクリプトが複数あります: {paths}"
            elif definitions[0].encoding_error:
                reason = definitions[0].encoding_error
            elif definitions[0].unsupported_lines:
                lines = "、".join(definitions[0].unsupported_lines)
                reason = f"読み方の分からない設定行があります: {lines}（{definitions[0].path}）"
            else:
                continue
            message = (
                f"効果 {effect.name} の項目名は、起動する前には確かめませんでした"
                f"（描いた後に、AviUtl2 が認識した項目で確かめます）。{reason}"
            )
            if message not in reasons:
                reasons.append(message)
    return reasons
