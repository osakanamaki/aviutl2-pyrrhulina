"""AviUtl2 を起動し、検証用プラグインにフレームを描画させて結果を受け取る。"""

import os
import re
import struct
import subprocess
import time
from collections.abc import Iterable, Sequence
from dataclasses import dataclass, field
from pathlib import Path

from PIL import Image

from aviutl2_pyrrhulina.dialog import Dialog, find_dialogs
from aviutl2_pyrrhulina.effect_items import EffectItem, read_items_files
from aviutl2_pyrrhulina.environment import Environment
from aviutl2_pyrrhulina.project import PreviewTarget

JOB_ENV_VAR = "AVIUTL2_PYRRHULINA_JOB"

# プラグインには、こちらの制限時間よりこれだけ早く諦めさせる。
# こちらが先に AviUtl2 を止めると、どの手順で止まったかが分からなくなるため。
_PLUGIN_MARGIN_SECONDS = 5

# 検証用プラグインが求める一番古い本体（plugin/agent.cpp の kRequiredVersion と合わせる）。
MINIMUM_AVIUTL2_VERSION = "2.1.17"
# 本体が RequiredVersion を満たさないとき、AviUtl2 がログとダイアログに出す文言。
_VERSION_NOT_SUPPORTED = "version not supported"
# 検証用プラグインが結果ファイルを書けなかったとき、ログに出す文言（cannot write / cannot rename）。
_RESULT_NOT_WRITTEN = "result file ("


# 描画のたびに AviUtl2 がログに出す行（FileLogLevel=1 のとき）。例:
# [VERBOSE] [Render::RenderVideoWorker::...] rendered video frame [3](0) 3.262 ms
_RENDERED_FRAME = re.compile(r"rendered video frame \[(\d+)\]\(\d+\) ([\d.]+) ms")

# 起動したときに AviUtl2 がログの最初に出す行。例:
# [12/02 11:19:31] [INFO] [wWinMain] Application Start: AviUtl ExEdit2 2.1.20 (2012000)
_APPLICATION_START = re.compile(r"Application Start: AviUtl ExEdit2 (.+?)\s*$", re.MULTILINE)


# Windows のパスの長さの上限（MAX_PATH の 260 から、終端の NUL を除いたもの）。
# AviUtl2 も検証用プラグインも、これより長いパスのファイルを書けない。
MAX_PATH_LENGTH = 259

# AviUtl2 が終わったか、ダイアログを出したかを、この間隔で確かめる。
_POLL_SECONDS = 0.2
# ダイアログがこれだけ出たままなら、閉じられるのを待たずに止める。
# 検証用の起動では誰もダイアログを閉じないので、制限時間まで待っても結果は変わらない。
DIALOG_GRACE_SECONDS = 2.0

# ShowWindow の SW_HIDE。subprocess には定数が無いので、Win32 の値をそのまま書く。
_SW_HIDE = 0


class AviUtl2Error(Exception):
    pass


def work_paths(work_dir: Path, frames: Sequence[int]) -> list[Path]:
    """render が work_dir の下に作るファイルのうち、AviUtl2 側（検証用プラグイン）が書くもの。

    結果ファイルは「job.txt.result.tmp」に書いてから改名するので、これが一番長い。
    """
    job_path = work_dir / "job.txt"
    return [
        job_path,
        Path(f"{job_path}.result"),
        Path(f"{job_path}.result.tmp"),
        *(work_dir / f"frame_{frame:05d}.rgba" for frame in frames),
    ]


def windows_path_length(path: Path) -> int:
    """Windows が数えるパスの長さ（UTF-16 の単位の数）。

    絵文字など、基本多言語面の外の文字は 2 単位になるので、Python の len より長くなる。
    """
    return len(str(path).encode("utf-16-le")) // 2


def check_path_lengths(paths: Iterable[Path]) -> None:
    """paths に Windows の上限より長いものがあれば、理由が分かる AviUtl2Error にする。"""
    too_long = [path for path in paths if windows_path_length(path) > MAX_PATH_LENGTH]
    if not too_long:
        return
    longest = max(too_long, key=windows_path_length)
    raise AviUtl2Error(
        f"パスが Windows の上限（{MAX_PATH_LENGTH} 文字）を超えるため、AviUtl2 が書き込めません"
        f"（{windows_path_length(longest)} 文字。絵文字などは 1 文字を 2 文字と数えます）: {longest}\n"
        "テスト名や parametrize の id を短くするか、浅いフォルダで実行してください。"
        "日本語の id は、pytest が「_u30b9」のような形に置き換えるため、1 文字が 6 文字になります。"
    )


@dataclass(frozen=True)
class RenderResult:
    images: dict[int, Image.Image]
    log: str
    # 証跡として保存した各フレームの PNG。
    image_paths: dict[int, Path] = field(default_factory=dict)
    # フレームごとの描画時間（ミリ秒）。PC によって大きく変わるので、比べるときは比を使う。
    render_ms: dict[int, float] = field(default_factory=dict)
    # 効果の名前と、AviUtl2 が認識したその設定項目（render の effect_items に渡した効果だけ）。
    effect_items: dict[str, tuple[EffectItem, ...]] = field(default_factory=dict)

    def log_lines(self, containing: str) -> list[str]:
        """スクリプトの print は「[SCRIPT] [スクリプト名] 本文」の形で出る。

        プレビュー表示のためにも描画が走るので、同じ行が複数回出る。回数は当てにできない。
        """
        return [line for line in self.log.splitlines() if containing in line]

    @property
    def app_version(self) -> str | None:
        """描画した AviUtl2 の版（例: "2.1.20 (2012000)"）。ログから読めないときは None。"""
        return parse_app_version(self.log)

    @property
    def log_errors(self) -> list[str]:
        """エラーを示すログ行。Lua の実行時エラーは [WARN] の "script exception" として出る。"""
        return [line for line in self.log.splitlines() if "[ERROR]" in line or "script exception" in line]


@dataclass(frozen=True)
class CaseResult:
    """render_cases の結果。ケース id ごとに、そのケースを描いた画像を引ける。"""

    images: dict[str, Image.Image]
    # ケース id と、そのケースを置いたフレーム番号。
    frames: dict[str, int]
    render_result: RenderResult

    @property
    def render_ms(self) -> dict[str, float]:
        """ケースごとの描画時間（ミリ秒）。"""
        frame_ms = self.render_result.render_ms
        return {case_id: frame_ms[frame] for case_id, frame in self.frames.items() if frame in frame_ms}


def render(
    environment: Environment,
    project_path: Path,
    frames: Sequence[int],
    work_dir: Path,
    timeout: float = 60,
    allow_log_errors: bool = False,
    ignore_log_errors: Sequence[str] = (),
    preview: PreviewTarget | None = None,
    show_window: bool = False,
    effect_items: Sequence[str] = (),
) -> RenderResult:
    """project_path を開いて frames を描画する。画像とログは work_dir にも残す。

    スクリプトがエラーになっても AviUtl2 は止まらず、何も描画されないだけになる。
    見落とさないよう、ログにエラーがあれば例外にする。
    起きると分かっているエラーは、その行に含まれる文字列を ignore_log_errors に渡して除外する。
    allow_log_errors=True なら、どのエラーでも例外にしない。

    preview を渡すと、出力ではなくプレビューとして描画する。そのとき選択したオブジェクトでは
    obj.getoption("gui") が true になる。project_path のプロジェクトは、
    add_preview_capture で受け取り用のオブジェクトを足したものにしておく。

    AviUtl2 のウィンドウは、既定では表示しない（show_window=True で表示する）。
    表示すると、描くたびにウィンドウが前面に出て、利用者の作業からフォーカスを奪うため。
    隠しても、出力とプレビューの画像は変わらない（#43）。ダイアログは隠れずに表示される。

    effect_items に効果の名前を渡すと、AviUtl2 が認識したその設定項目を読み、結果の effect_items に入れる。
    AviUtl2 が知らない効果の名前なら、例外にする。タブや改行を含む名前は、起動する前に ValueError にする。
    """
    _check_effect_names(effect_items)
    # AviUtl2 側は作業フォルダが違うので、渡すパスはすべて絶対パスにする。
    work_dir = work_dir.resolve()
    project_path = project_path.resolve()
    raw_paths = {frame: work_dir / f"frame_{frame:05d}.rgba" for frame in frames}
    items_paths = {name: work_dir / f"items_{index:02d}.tsv" for index, name in enumerate(effect_items)}
    job_path = work_dir / "job.txt"
    result_path = Path(f"{job_path}.result")
    # 長すぎると、AviUtl2 が結果を書けずに終了し、原因の分からないエラーになる。起動する前に確かめる。
    check_path_lengths([project_path, *work_paths(work_dir, frames)])
    work_dir.mkdir(parents=True, exist_ok=True)
    result_path.unlink(missing_ok=True)
    plugin_timeout = max(timeout - _PLUGIN_MARGIN_SECONDS, timeout / 2)
    job_lines = [
        f"timeout\t{round(plugin_timeout * 1000)}",
        f"project\t{project_path}",
    ]
    # 設定項目は、プロジェクトを読み込んだ後（置いたスクリプトも読まれた後）に読む。
    job_lines += [f"items\t{name}\t{path}" for name, path in items_paths.items()]
    if preview is None:
        job_lines += [f"render\t{frame}\t{path}" for frame, path in raw_paths.items()]
    else:
        job_lines.append(f"select\t{preview.selected_layer}\t{preview.selected_frame}")
        job_lines += [
            f"preview\t{frame}\t{preview.marker_layer}\t{path}" for frame, path in raw_paths.items()
        ]
    job_path.write_text("\n".join(job_lines) + "\n", encoding="utf-8")

    logs_before = set(environment.log_dir.glob("*.log"))
    process = subprocess.Popen(
        environment.command_line(project_path),
        cwd=environment.root,
        env={**os.environ, JOB_ENV_VAR: str(job_path)},
        startupinfo=None if show_window else hidden_window_startupinfo(),
    )
    timed_out, dialog = wait_for_exit(process, timeout)

    # AviUtl2 のログは Shift_JIS で書かれる。
    new_logs = sorted(set(environment.log_dir.glob("*.log")) - logs_before)
    log = "".join(path.read_text(encoding="cp932", errors="replace") for path in new_logs)
    log_path = work_dir / "aviutl2.log"
    log_path.write_text(log, encoding="utf-8")

    # 描画が終わらないときは、プラグインが結果を書いた後も AviUtl2 が閉じない。
    # その場合も、どの手順で止まったかを伝えられるよう、結果を先に読む。
    errors = []
    if result_path.exists():
        errors = _result_errors(job_lines, result_path.read_text(encoding="utf-8"))
    elif not timed_out and dialog is None:
        errors = ["AviUtl2 が結果を書かずに終了しました（異常終了の可能性）"]
        # 結果ファイルを書けなかったときは、検証用プラグインがその理由をログに残している。
        errors += [line for line in log.splitlines() if _RESULT_NOT_WRITTEN in line]
    if timed_out:
        errors.append(f"AviUtl2 が {timeout} 秒以内に終了しなかったので、強制終了しました")
        if dialog is not None:
            errors.append("そのとき表示されていたダイアログ:\n" + dialog.describe())
    elif dialog is not None:
        errors.append("AviUtl2 がダイアログを出して止まったので、強制終了しました:\n" + dialog.describe())
    if _VERSION_NOT_SUPPORTED in log or (dialog is not None and dialog.contains(_VERSION_NOT_SUPPORTED)):
        # 本体が古いと、AviUtl2 はダイアログを出して止まる。原因が分かるよう先頭に出す。
        errors.insert(
            0,
            "AviUtl2 本体が古いため、検証用プラグインが読み込まれませんでした。"
            f"AviUtl2 を {MINIMUM_AVIUTL2_VERSION} 以上に更新してください",
        )
    if not new_logs:
        # ログが無いと、ログのエラー検出が何も見つけられずに素通りしてしまう。
        errors.append(f"AviUtl2 のログファイルが新しく作られませんでした: {environment.log_dir}")
    if errors:
        raise AviUtl2Error("\n".join([*errors, f"ログ: {log_path}"]))

    images = {}
    image_paths = {}
    for frame, raw_path in raw_paths.items():
        images[frame] = _read_raw_image(raw_path)
        image_paths[frame] = raw_path.with_suffix(".png")
        images[frame].save(image_paths[frame])
        raw_path.unlink()
    rendered_ms = parse_render_ms(log)
    render_ms = {frame: rendered_ms[frame] for frame in raw_paths if frame in rendered_ms}
    result = RenderResult(images, log, image_paths, render_ms, read_items_files(items_paths))
    unexpected = [
        line for line in result.log_errors if not any(ignored in line for ignored in ignore_log_errors)
    ]
    if unexpected and not allow_log_errors:
        raise AviUtl2Error("\n".join(["ログにエラーがあります:", *unexpected, f"ログ: {log_path}"]))
    return result


def _check_effect_names(names: Sequence[str]) -> None:
    """効果の名前が、ジョブファイルの 1 つの欄に収まるかを確かめる。

    ジョブファイルは 1 行 1 命令のタブ区切りなので、名前のタブや改行をそのまま書くと、
    続きが別の命令（任意の場所にファイルを書くものなど）として実行されてしまう。
    """
    for name in names:
        if any(character in name for character in "\t\r\n\0"):
            raise ValueError(f"効果の名前に使えない文字（タブ・改行・NUL）が含まれています: {name!r}")


def wait_for_exit(process: subprocess.Popen, timeout: float) -> tuple[bool, Dialog | None]:
    """process が終わるのを待つ。戻り値は（時間切れになったか、止めたときに出ていたダイアログ）。

    ダイアログが DIALOG_GRACE_SECONDS 出たままなら、制限時間を待たずに止める。
    時間切れか、ダイアログで止めたときは、process を強制終了してから返す。
    """
    deadline = time.monotonic() + timeout
    # ダイアログのハンドルと、最初に見つけた時刻。
    first_seen: dict[int, float] = {}
    while True:
        try:
            process.wait(_POLL_SECONDS)
            return False, None
        except subprocess.TimeoutExpired:
            pass
        now = time.monotonic()
        dialogs = find_dialogs(process.pid)
        first_seen = {dialog.handle: first_seen.get(dialog.handle, now) for dialog in dialogs}
        for dialog in dialogs:
            if now - first_seen[dialog.handle] >= DIALOG_GRACE_SECONDS:
                _kill(process)
                return False, dialog
        if now >= deadline:
            _kill(process)
            return True, dialogs[0] if dialogs else None


def _kill(process: subprocess.Popen) -> None:
    process.kill()
    process.wait()


def hidden_window_startupinfo() -> subprocess.STARTUPINFO:
    """AviUtl2 のメインウィンドウを表示せずに起動するための STARTUPINFO。

    AviUtl2 は最初の表示で、起動した側が指定した表示のしかた（wShowWindow）に従う。
    """
    startupinfo = subprocess.STARTUPINFO()
    startupinfo.dwFlags |= subprocess.STARTF_USESHOWWINDOW
    startupinfo.wShowWindow = _SW_HIDE
    return startupinfo


def parse_render_ms(log: str) -> dict[int, float]:
    """ログから、フレームごとの描画時間（ミリ秒）を読む。

    プレビューでは、起動直後の表示や隣のフレームを挟むために、同じフレームが何度か描かれる。
    そのときは、最後に描いたときの時間にする（受け取った画像に一番近いもの）。
    """
    render_ms: dict[int, float] = {}
    for match in _RENDERED_FRAME.finditer(log):
        render_ms[int(match.group(1))] = float(match.group(2))
    return render_ms


def parse_app_version(log: str) -> str | None:
    """ログの「Application Start」の行から、AviUtl2 の版（例: "2.1.20 (2012000)"）を読む。"""
    match = _APPLICATION_START.search(log)
    return match.group(1) if match else None


def _result_errors(job_lines: Sequence[str], result_text: str) -> list[str]:
    """プラグインの結果ファイル（命令と同じ順に 1 行ずつ）から、失敗した命令を取り出す。"""
    results = [line.split("\t") for line in result_text.splitlines()]
    errors = [
        f"{command}: {' '.join(result[1:])}"
        for command, result in zip(job_lines, results, strict=False)
        if result[0] != "ok"
    ]
    if len(results) != len(job_lines):
        # プラグインがジョブファイルを読めなかったときなど。
        errors.append(f"プラグインの結果が {len(results)} 行で、命令の {len(job_lines)} 行と合いません")
    return errors


def _read_raw_image(path: Path) -> Image.Image:
    data = path.read_bytes()
    width, height, pitch = struct.unpack_from("<3i", data)
    return Image.frombuffer("RGBA", (width, height), data[12:], "raw", "RGBA", pitch, 1).copy()
