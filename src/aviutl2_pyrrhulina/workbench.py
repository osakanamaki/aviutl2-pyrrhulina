"""AI（MCP サーバー）から使う、検証用の AviUtl2 の作業台。MCP に依存しない。

MCP サーバー（mcp_server.py）は、ここにある Workbench を呼ぶだけにする。
こうしておくと、MCP の SDK を入れなくても、振る舞いをテストで確かめられる。

決めごと（#34）:
- AI が渡すのはプロジェクトの中身と名前だけで、パスは受け取らない。
  ファイルを書くのは、サーバーを起動するときに利用者が決めたフォルダ（作業フォルダと基準画像のフォルダ）の中だけ。
- 描くたびに検証用の環境を作り直す。直したスクリプトを、AviUtl2 を起動し直して読ませるため（#31）。
- 同時に呼ばれたら、1 つずつ順番に処理する（環境と作業フォルダを共有しているため）。
- 時間切れは、AviUtl2 を強制終了してエラーで返す（runner.render と同じ）。
"""

import re
import shutil
import threading
import warnings
from collections.abc import Callable, Sequence
from dataclasses import dataclass, field
from pathlib import Path

from PIL import Image

from aviutl2_pyrrhulina.compare import ImageComparison, compare_images
from aviutl2_pyrrhulina.effect_items import EffectItem
from aviutl2_pyrrhulina.environment import Environment
from aviutl2_pyrrhulina.lua_check import LuaUnavailableError, ScriptLoadError, check_scripts
from aviutl2_pyrrhulina.prepare import check_rendered_params, prepare_render, render_prepared
from aviutl2_pyrrhulina.project import Project
from aviutl2_pyrrhulina.runner import RenderResult, render
from aviutl2_pyrrhulina.script import ScriptDefinition, unchecked_param_reasons, unknown_param_errors

# 1 回で描けるフレームの数の上限。画像はすべて AI に返すので、多すぎると応答が大きくなりすぎる。
MAX_FRAMES = 16
# 時間切れまでの秒数の上限。AI が大きな値を渡しても、サーバーが長く止まらないようにする。
MAX_TIMEOUT_SECONDS = 300
# 基準画像の名前に使える文字（英数字・漢字・かなと「_」「-」）。パスの区切りや「..」を通さない。
_BASELINE_NAME = re.compile(r"^[\w\-]{1,64}$")

# 環境を作る関数。引数は環境を作るフォルダ。
EnvironmentFactory = Callable[[Path], Environment]


@dataclass(frozen=True)
class StaticCheck:
    """AviUtl2 を起動せずに分かる間違い。"""

    # 置いたスクリプトの効果に、設定行に無い項目名を渡したもの。
    param_errors: list[str]
    # 項目名を確かめられなかった効果と、その理由。
    unchecked_reasons: list[str]
    # AviUtl2 の Lua で読み込めないスクリプト。
    script_load_errors: list[str]
    # 読み込みの検査を省いたときの理由（Lua の DLL が無いときなど）。空なら検査した。
    script_check_skipped: str = ""

    @property
    def ok(self) -> bool:
        return not self.param_errors and not self.script_load_errors


@dataclass(frozen=True)
class RenderReport:
    """描画した結果。ログにエラーがあっても、AI が画像と一緒に見られるよう、例外にせずに返す。"""

    result: RenderResult
    # 描いた後に、AviUtl2 が認識した設定項目で確かめた間違い。
    param_errors: list[str]
    # 項目名を確かめられなかった効果と、その理由。
    unchecked_reasons: list[str] = field(default_factory=list)

    @property
    def log_errors(self) -> list[str]:
        return self.result.log_errors


class Workbench:
    def __init__(
        self,
        environment_factory: EnvironmentFactory,
        work_dir: Path,
        baseline_dir: Path | None = None,
        *,
        show_window: bool = False,
    ) -> None:
        self._environment_factory = environment_factory
        self._work_dir = work_dir.resolve()
        self._baseline_dir = baseline_dir.resolve() if baseline_dir is not None else None
        self._show_window = show_window
        self._lock = threading.Lock()
        self._last_result: RenderResult | None = None

    @property
    def render_dir(self) -> Path:
        """最後に描いたプロジェクト・画像・ログを置くフォルダ。描くたびに作り直す。"""
        return self._work_dir / "render"

    def scripts(self) -> list[ScriptDefinition]:
        """置いたスクリプト（効果）と、その設定項目。"""
        with self._lock:
            return list(self._new_environment().scripts)

    def check(self, project: Project) -> StaticCheck:
        """AviUtl2 を起動せずに、項目名とスクリプトの読み込みを確かめる。"""
        with self._lock:
            environment = self._new_environment()
            return _static_check(environment, project)

    def render(
        self,
        project: Project,
        frames: Sequence[int],
        *,
        selected_index: int | None = None,
        timeout: float = 60,
    ) -> RenderReport:
        """project を描く。selected_index を渡すと、そのオブジェクトを選択してプレビューとして描く。

        起動する前に分かる間違い（項目名、読み込めないスクリプト）は、起動せずに例外にする。
        AviUtl2 が止まったとき（ダイアログ、時間切れ、結果なし）は AviUtl2Error。
        """
        if not frames:
            raise ValueError("描くフレームを 1 つ以上指定してください")
        if len(frames) > MAX_FRAMES:
            raise ValueError(f"1 回で描けるのは {MAX_FRAMES} フレームまでです（{len(frames)} フレーム）")
        if not 0 < timeout <= MAX_TIMEOUT_SECONDS:
            raise ValueError(f"timeout は 0 より大きく {MAX_TIMEOUT_SECONDS} 以下にしてください: {timeout}")
        selected = None
        if selected_index is not None:
            if not 0 <= selected_index < len(project.objects):
                raise ValueError(f"selected_index がオブジェクトの範囲外です: {selected_index}")
            selected = project.objects[selected_index]

        with self._lock:
            environment = self._new_environment()
            static_check = _static_check(environment, project)
            if static_check.script_load_errors:
                raise ScriptLoadError(
                    "\n".join(
                        ["AviUtl2 が読み込めないスクリプトがあります:", *static_check.script_load_errors]
                    )
                )
            if static_check.param_errors:
                raise ValueError("\n".join(static_check.param_errors))
            # 前の描画結果を、今回のものと取り違えないようにする。
            self._last_result = None
            shutil.rmtree(self.render_dir, ignore_errors=True)
            # 確かめられなかった効果は static_check で返すので、警告としては出さない。
            with warnings.catch_warnings():
                warnings.simplefilter("ignore")
                prepared = prepare_render(environment, project, frames, self.render_dir, selected=selected)
            result = render_prepared(
                environment,
                prepared,
                timeout=timeout,
                # ログのエラーは、画像と一緒に返す（例外にすると画像を見られない）。
                allow_log_errors=True,
                show_window=self._show_window,
                check_after_render=False,
            )
            self._last_result = result
            param_errors = []
            try:
                check_rendered_params(prepared, result)
            except ValueError as error:
                param_errors = str(error).splitlines()
            return RenderReport(result, param_errors, static_check.unchecked_reasons)

    def effect_items(self, effect_names: Sequence[str]) -> dict[str, tuple[EffectItem, ...]]:
        """AviUtl2 が認識した、効果の設定項目を読む（本体の効果も読める）。

        AviUtl2 が知らない効果の名前なら AviUtl2Error。
        """
        if not effect_names:
            raise ValueError("効果の名前を 1 つ以上指定してください")
        with self._lock:
            environment = self._new_environment()
            items_dir = self._work_dir / "items"
            shutil.rmtree(items_dir, ignore_errors=True)
            items_dir.mkdir(parents=True)
            # 何も置いていないプロジェクトを開いて、項目だけを読む（フレームは描かない）。
            project_path = items_dir / "project.aup2"
            Project(64, 64, []).write(project_path)
            result = render(
                environment,
                project_path,
                [],
                items_dir,
                show_window=self._show_window,
                effect_items=effect_names,
            )
            return result.effect_items

    def log_lines(self, containing: str = "") -> list[str]:
        """最後に描いたときのログの行。containing を渡すと、それを含む行だけにする。"""
        with self._lock:
            result = self._require_last_result()
            return result.log_lines(containing)

    def compare(
        self, baseline_name: str, frame: int, *, tolerance: int = 0, update: bool = False
    ) -> ImageComparison:
        """最後に描いた frame の画像を、基準画像 <baseline_name>.png と比べる。

        update=True なら、比べずに今回の画像で基準画像を書く（人が画像を見て承認した後に使う）。
        """
        with self._lock:
            if self._baseline_dir is None:
                raise ValueError(
                    "基準画像のフォルダが指定されていません。"
                    "サーバーを --baselines <フォルダ> で起動してください"
                )
            if not _BASELINE_NAME.fullmatch(baseline_name):
                raise ValueError(
                    "基準画像の名前は、英数字・漢字・かなと「_」「-」の 64 文字以内にしてください: "
                    f"{baseline_name!r}"
                )
            if not 0 <= tolerance <= 255:
                raise ValueError(f"tolerance は 0〜255 にしてください: {tolerance}")
            result = self._require_last_result()
            if frame not in result.images:
                raise ValueError(f"最後の描画に、フレーム {frame} はありません: {sorted(result.images)}")
            baseline_path = self._baseline_dir / f"{baseline_name}.png"
            # 名前は上で確かめているが、念のため、基準画像のフォルダの外を指していないことも確かめる。
            if baseline_path.resolve().parent != self._baseline_dir:
                raise ValueError(f"基準画像のフォルダの外は指定できません: {baseline_name!r}")
            image: Image.Image = result.images[frame]
            return compare_images(
                image,
                baseline_path,
                self.render_dir / "compare" / baseline_name,
                tolerance=tolerance,
                update=update,
                app_version=result.app_version,
            )

    def _new_environment(self) -> Environment:
        return self._environment_factory(self._work_dir / "app")

    def _require_last_result(self) -> RenderResult:
        if self._last_result is None:
            raise ValueError("まだ描いていません。先に render を呼んでください")
        return self._last_result


def _static_check(environment: Environment, project: Project) -> StaticCheck:
    skipped = ""
    try:
        load_errors = check_scripts(environment.scripts, environment.root)
    except LuaUnavailableError as error:
        load_errors = []
        skipped = str(error)
    return StaticCheck(
        unknown_param_errors(project, environment.scripts),
        unchecked_param_reasons(project, environment.scripts),
        load_errors,
        skipped,
    )
