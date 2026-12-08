"""テスト用の AviUtl2 の偽物（#42）。AviUtl2 の無い CI で runner.render を動かすために使う。

検証用プラグイン（plugin/agent.cpp）と Python 側の間の約束を、同じ形で真似る。
- ジョブファイル（環境変数 AVIUTL2_PYRRHULINA_JOB）を読み、1 行 1 命令で実行する。
- 結果を「<ジョブファイル>.result」に、命令と同じ順に書く（.tmp に書いてから改名する）。
- 画像は int32 の 幅・高さ・pitch に続けて RGBA、設定項目は「名前<TAB>種別の番号」。
- ログは data/Log の下に、AviUtl2 と同じ行の形（Shift_JIS）で書く。

振る舞いは、起動引数で渡す JSON（シナリオ）で決める。項目と既定値は fake_app.py の Scenario を参照。

AviUtl2 の代わりに、標準ライブラリだけで動く Python として起動する。
使い方: fake_aviutl2.py <シナリオ> <プロジェクト>
仮想環境の python.exe は元の Python を子プロセスとして起動するので、ダイアログを探すプロセス番号がずれる。
そのため、元の Python で直接起動する（fake_app.py）。
"""

import ctypes
import json
import os
import struct
import sys
import time
from datetime import datetime
from pathlib import Path

JOB_ENV_VAR = "AVIUTL2_PYRRHULINA_JOB"
PLUGIN_LOG_PREFIX = "[INFO] [Plugin::aviutl2_pyrrhulina.aux2] [pyrrhulina] "


class Log:
    """AviUtl2 のログファイル（data/Log/aviutl2_<日時>.log、Shift_JIS）。"""

    def __init__(self, enabled: bool) -> None:
        self.path = None
        if enabled:
            log_dir = Path("data") / "Log"
            log_dir.mkdir(parents=True, exist_ok=True)
            self.path = log_dir / f"aviutl2_{datetime.now():%Y-%m-%d_%H-%M-%S-%f}.log"

    def write(self, line: str) -> None:
        if self.path is None:
            return
        with self.path.open("a", encoding="cp932", errors="replace", newline="\r\n") as file:
            file.write(f"[{datetime.now():%m/%d %H:%M:%S}] {line}\n")


def read_project(path: Path) -> dict:
    """.aup2 から、偽物が使うところ（大きさ、最後のフレーム、効果と項目名）だけを読む。"""
    project = {"width": 0, "height": 0, "last_frame": -1, "effects": {}}
    effect = None
    for line in path.read_text(encoding="utf-8").splitlines():
        if line.startswith("[") or "=" not in line:
            effect = None
            continue
        key, value = line.split("=", 1)
        if key == "video.width":
            project["width"] = int(value)
        elif key == "video.height":
            project["height"] = int(value)
        elif key == "frame":
            project["last_frame"] = max(project["last_frame"], int(value.split(",")[-1]))
        elif key == "effect.name":
            effect = project["effects"].setdefault(value, [])
        elif effect is not None and key not in effect:
            effect.append(key)
    return project


def write_image(path: Path, width: int, height: int, color: list[int]) -> None:
    pixels = bytes(color) * (width * height)
    path.write_bytes(struct.pack("<3i", width, height, width * 4) + pixels)


def run_command(args: list[str], scenario: dict, project_path: Path, log: Log) -> str:
    name = args[0]
    if name in scenario["results"]:
        return scenario["results"][name]
    if name == "timeout":
        return "ok"
    if name == "project":
        return "ok" if Path(args[1]).resolve() == project_path.resolve() else "error\tproject load timeout"
    if name == "select":
        return "ok"
    if name in ("render", "preview"):
        project = read_project(project_path)
        frame = int(args[1])
        if frame > project["last_frame"]:
            return "error\trendering_scene_video failed"
        write_image(Path(args[-1]), project["width"], project["height"], scenario["color"])
        log.write(
            "[VERBOSE] [Render::RenderVideoWorker::requestRenderingFrame] "
            f"rendered video frame [{frame}](0) {scenario['render_ms']:.3f} ms"
        )
        return f"ok\t{project['width']}\t{project['height']}"
    if name == "items":
        effect = args[1]
        items = scenario["items"]
        if items is None:
            # 既定では、プロジェクトに書いた項目名をすべて認識したことにする（種別は数値）。
            known = read_project(project_path)["effects"]
            items = {name: [[key, 2] for key in keys] for name, keys in known.items()}
        if effect not in items:
            return "error\teffect not found"
        lines = "".join(f"{item_name}\t{item_type}\n" for item_name, item_type in items[effect])
        Path(args[2]).write_bytes(lines.encode("utf-8"))
        return f"ok\t{len(items[effect])}"
    return "error\tunknown command"


def show_dialog(title: str, text: str) -> None:
    """MessageBox を出して、閉じられるまで止まる（AviUtl2 がダイアログを出したときと同じ）。"""
    ctypes.windll.user32.MessageBoxW(None, text, title, 0)


def main() -> int:
    scenario = json.loads(Path(sys.argv[1]).read_text(encoding="utf-8"))
    project_path = Path(sys.argv[2])
    log = Log(scenario["end"] != "no_log")
    log.write(f"[INFO] [wWinMain] Application Start: AviUtl ExEdit2 {scenario['version']}")
    for line in scenario["log"]:
        log.write(line)

    if scenario["end"] == "dialog":
        show_dialog(scenario["dialog_title"], scenario["dialog_text"])
        return 0

    job_path = Path(os.environ[JOB_ENV_VAR])
    results = []
    for line in job_path.read_text(encoding="utf-8").splitlines():
        if not line:
            continue
        log.write(PLUGIN_LOG_PREFIX + line)
        results.append(run_command(line.split("\t"), scenario, project_path, log))

    if scenario["end"] == "hang":
        # 結果を書かずに止まる（終わらないスクリプトで、描画が返ってこないときなど）。
        time.sleep(3600)
        return 0
    if scenario["end"] == "no_result":
        # 結果を書かずに終了する（異常終了）。
        return 1

    result_path = Path(f"{job_path}.result")
    temp_path = Path(f"{result_path}.tmp")
    temp_path.write_bytes("".join(f"{result}\n" for result in results).encode("utf-8"))
    temp_path.replace(result_path)
    return 0


if __name__ == "__main__":
    sys.exit(main())
