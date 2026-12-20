"""テスト用の AviUtl2 の偽物（fake_aviutl2.py）を使う環境を作る（#42）。"""

import json
import sys
from collections.abc import Mapping, Sequence
from dataclasses import asdict, dataclass, field
from pathlib import Path

from aviutl2_pyrrhulina.environment import Environment

FAKE_AVIUTL2 = Path(__file__).parent / "fake_aviutl2.py"
# 仮想環境の python.exe は、元の Python を子プロセスとして起動する。偽物のプロセス番号と、
# 起動したプロセスの番号を合わせる（ダイアログを探せるようにする）ため、元の Python を直接起動する。
# 偽物は標準ライブラリしか使わない。
BASE_PYTHON = getattr(sys, "_base_executable", sys.executable)


@dataclass(frozen=True)
class Scenario:
    """偽物の振る舞い。既定は、正常に描いて結果を書き、終了する。"""

    # ログの「Application Start」の行に書く版。
    version: str = "2.1.20 (2012000)"
    # 描く画像の色（RGBA）。全面をこの色で塗る。
    color: tuple[int, int, int, int] = (40, 140, 210, 255)
    # ログに書く、描画時間（ミリ秒）。
    render_ms: float = 1.5
    # ログに足す行（日時の後ろの部分。例: "[WARN] [Effect::ScriptInput::inputVideo] script exception: ..."）。
    log: Sequence[str] = ()
    # 命令の名前と、そのまま返す結果（例: {"render": "error\trendering timeout"}）。
    results: Mapping[str, str] = field(default_factory=dict)
    # 効果の名前と、認識した設定項目（名前, 種別の番号）。
    # None なら、プロジェクトに書いた項目をすべて認識する。
    items: Mapping[str, Sequence[tuple[str, int]]] | None = None
    # 終わり方。
    # "normal": 結果を書いて終了する。"no_result": 結果を書かずに異常終了する。
    # "hang": 結果を書かずに止まる。"dialog": 起動してすぐダイアログを出して止まる。
    # "no_log": ログを書かずに、結果を書いて終了する。
    end: str = "normal"
    # わざと起こす障害（fake_aviutl2.py の FAULTS にある名前）。空なら何も壊さない（#39 の③）。
    fault: str = ""
    dialog_title: str = "AviUtl ExEdit2"
    dialog_text: str = ""


def fake_environment(root: Path, scenario: Scenario | None = None) -> Environment:
    """root に、偽物を起動する検証用の環境を作る。"""
    (root / "data" / "Log").mkdir(parents=True, exist_ok=True)
    scenario_path = root / "fake_scenario.json"
    scenario_path.write_text(json.dumps(asdict(scenario or Scenario()), ensure_ascii=False), encoding="utf-8")
    return Environment(root, launch_command=(BASE_PYTHON, str(FAKE_AVIUTL2), str(scenario_path)))
