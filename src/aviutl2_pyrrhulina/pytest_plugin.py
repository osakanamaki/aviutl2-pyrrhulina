"""pytest から AviUtl2 を使うための fixture。

利用側の conftest.py で `aviutl2_scripts` を上書きして、検証するスクリプトを指定する:

    @pytest.fixture(scope="session")
    def aviutl2_scripts():
        return {"my-script-dev": Path(__file__).parent.parent / "script"}
"""

import codecs
import io
import json
import os
import re
import shutil
import sys
import warnings
from collections.abc import Generator, Mapping, Sequence
from dataclasses import dataclass, field
from fractions import Fraction
from pathlib import Path
from typing import Any

import pytest
from PIL import Image

from aviutl2_pyrrhulina.compare import ImageComparison, ImageMismatch, compare_images
from aviutl2_pyrrhulina.environment import DEFAULT_APP_DIR, Environment, create_environment
from aviutl2_pyrrhulina.evidence import EvidenceRecord, write_frames_animation, write_report
from aviutl2_pyrrhulina.lua_check import LuaUnavailableError, ScriptLoadError, check_scripts
from aviutl2_pyrrhulina.package import Package
from aviutl2_pyrrhulina.prepare import check_rendered_params, prepare_render, render_prepared
from aviutl2_pyrrhulina.project import Effect, Project, TimelineObject, cases_project
from aviutl2_pyrrhulina.runner import CaseResult, RenderResult

_WORK_DIR_NAME = ".aviutl2-pyrrhulina"
_REPORT_NAME = "index.html"

# テストごとの証跡を、pytest のテスト項目に持たせておく。一覧を作るときに集める。
_RECORD_KEY = pytest.StashKey[EvidenceRecord]()
_REPORT_PATH_KEY = pytest.StashKey[Path]()
# 配布物から置いたファイル（カタログの version.file と同じ形）。
_CATALOG_FILES_KEY = pytest.StashKey[list[dict[str, str]]]()
# 絞り込み（-k・-m・--lf など）で外したテストの数。
_DESELECTED_COUNT_KEY = pytest.StashKey[int]()
# 並列実行のとき、コントローラーがワーカーから受け取ったもの。
_WORKER_OUTPUTS_KEY = pytest.StashKey[list["WorkerOutput"]]()

# 並列実行（pytest-xdist）で、ワーカーがコントローラーへ渡す workeroutput のキー。
_WORKER_OUTPUT_NAME = "aviutl2_pyrrhulina"


@dataclass(frozen=True)
class WorkerOutput:
    """1 つのプロセス（並列でなければ自分自身、並列なら各ワーカー）が実行した結果。

    並列実行では、コントローラーがこれを全ワーカーから集めて、証跡の一覧を 1 回だけ作る。
    """

    records: list[EvidenceRecord]
    # 集めたテストの証跡フォルダの名前（実行しなかったものも含む）。古い証跡を見分けるために使う。
    collected_names: list[str]
    deselected_count: int
    catalog_files: list[dict[str, str]]

    def to_dict(self) -> dict[str, Any]:
        return {
            "records": [record.to_dict() for record in self.records],
            "collected_names": self.collected_names,
            "deselected_count": self.deselected_count,
            "catalog_files": self.catalog_files,
        }

    @classmethod
    def from_dict(cls, data: Mapping[str, Any]) -> "WorkerOutput":
        return cls(
            [EvidenceRecord.from_dict(record) for record in data["records"]],
            list(data["collected_names"]),
            data["deselected_count"],
            list(data["catalog_files"]),
        )


def pytest_addoption(parser: pytest.Parser) -> None:
    group = parser.getgroup("aviutl2")
    group.addoption(
        "--aviutl2-app",
        default=os.environ.get("AVIUTL2_APP", DEFAULT_APP_DIR),
        help=(
            "複製元の AviUtl2 のフォルダ。--aviutl2-app=<フォルダ> と = でつなげて渡す"
            "（既定: 環境変数 AVIUTL2_APP、無ければ %(default)s）"
        ),
    )
    group.addoption(
        "--aviutl2-update-baselines",
        action="store_true",
        help="比較せずに、今回の描画結果で基準画像を書き換える",
    )
    group.addoption(
        "--aviutl2-skip-script-check",
        action="store_true",
        help="置いたスクリプトを、起動する前に AviUtl2 の Lua で読み込んで確かめるのを省く",
    )
    group.addoption(
        "--aviutl2-show-window",
        action="store_true",
        help="AviUtl2 のウィンドウを表示して描く（既定は隠す）。描いている様子を見たいときに使う",
    )


def pytest_configure(config: pytest.Config) -> None:
    # pytest が結果を書き始める前に切り替えて、失敗の文も含めた出力の全体を同じ文字コードにする。
    _use_utf8_for_piped_stdout(config)
    config.addinivalue_line("markers", "aviutl2: AviUtl2 を起動するテスト（fixture の使用で自動的に付く）")
    _check_rootdir_is_not_app_dir(config)


def _use_utf8_for_piped_stdout(config: pytest.Config) -> None:
    """標準出力がパイプやファイルにつながっているとき、UTF-8 で書くようにする。

    端末でないと、Python は Windows の既定の文字コード（cp932）で書くが、AI や CI は出力を
    UTF-8 として読むので、描画結果の一覧の場所や失敗の文が文字化けする。
    次のときは変えない。
    - 並列実行のワーカー（結果を端末に書くのはコントローラーだけ）
    - 利用者が環境変数 PYTHONIOENCODING で文字コードを決めている
    - 端末に直接書いている（Python が文字コードによらず正しく表示する）
    """
    if hasattr(config, "workerinput"):
        return
    if os.environ.get("PYTHONIOENCODING"):
        return
    stdout = sys.stdout
    if not isinstance(stdout, io.TextIOWrapper) or stdout.isatty():
        return
    if codecs.lookup(stdout.encoding).name == "utf-8":
        return
    stdout.reconfigure(encoding="utf-8")


def _check_rootdir_is_not_app_dir(config: pytest.Config) -> None:
    """rootdir が AviUtl2 のフォルダになっていれば、理由の分かる UsageError で止める。

    pytest は、プラグインのオプションを知る前に rootdir を決める。そのため
    「--aviutl2-app <フォルダ>」と値を分けて渡すと、値をテストのパスとみなし、
    設定ファイル（pyproject.toml など）が無いときは rootdir がそのフォルダになる。
    すると作業フォルダを AviUtl2 のフォルダ（Program Files など）に作ろうとして失敗し、
    pytest のキャッシュを書くところで止まってしまうことがある。
    値を分けて渡したときは、rootdir が AviUtl2 のフォルダそのものになるので、一致するかだけを見る。
    その下（ポータブル版の data/Script の中で開発しているときなど）は正しい使い方なので止めない。
    """
    app_dir = Path(config.getoption("--aviutl2-app")).resolve()
    if config.rootpath.resolve() != app_dir:
        return
    raise pytest.UsageError(
        f"pytest の rootdir が AviUtl2 のフォルダになっています: {config.rootpath}\n"
        "「--aviutl2-app <フォルダ>」と値を分けて渡すと、pytest が値をテストのパスとみなすためです。"
        "「--aviutl2-app=<フォルダ>」の形で渡すか、環境変数 AVIUTL2_APP を使ってください。"
    )


def pytest_collection_modifyitems(items: list[pytest.Item]) -> None:
    for item in items:
        if "aviutl2" in getattr(item, "fixturenames", ()):
            item.add_marker(pytest.mark.aviutl2)


def pytest_deselected(items: Sequence[pytest.Item]) -> None:
    if not items:
        return
    config = items[0].config
    config.stash[_DESELECTED_COUNT_KEY] = config.stash.get(_DESELECTED_COUNT_KEY, 0) + len(items)


@pytest.hookimpl(wrapper=True)
def pytest_runtest_makereport(
    item: pytest.Item, call: pytest.CallInfo[None]
) -> Generator[None, object, object]:
    report = yield
    record = item.stash.get(_RECORD_KEY, None)
    if record is not None and isinstance(report, pytest.TestReport):
        # 準備・本体・後片付けのどこかで失敗していれば、失敗として記録する。
        if report.failed:
            record.outcome = "failed"
            record.failure_text += report.longreprtext
        elif report.when == "call" or (report.when == "setup" and report.skipped):
            record.outcome = report.outcome
    return report


@pytest.hookimpl(optionalhook=True)
def pytest_testnodedown(node: Any, error: object) -> None:
    """pytest-xdist のワーカーが終わったとき、コントローラーで呼ばれる。ワーカーの結果を受け取る。"""
    data = getattr(node, "workeroutput", {}).get(_WORKER_OUTPUT_NAME)
    if data is None:
        # ワーカーが異常終了したときなど。
        return
    outputs = node.config.stash.setdefault(_WORKER_OUTPUTS_KEY, [])
    outputs.append(WorkerOutput.from_dict(data))


def pytest_sessionfinish(session: pytest.Session) -> None:
    config = session.config
    own_output = WorkerOutput(
        records=[item.stash[_RECORD_KEY] for item in session.items if _RECORD_KEY in item.stash],
        collected_names=[_safe_name(item.nodeid) for item in session.items],
        deselected_count=config.stash.get(_DESELECTED_COUNT_KEY, 0),
        catalog_files=config.stash.get(_CATALOG_FILES_KEY, []),
    )
    workeroutput = getattr(config, "workeroutput", None)
    if workeroutput is not None:
        # 並列実行のワーカー。一覧はコントローラーが全ワーカーの分をまとめて作る。
        workeroutput[_WORKER_OUTPUT_NAME] = own_output.to_dict()
        return

    outputs = [own_output, *config.stash.get(_WORKER_OUTPUTS_KEY, [])]
    records = [record for output in outputs for record in output.records]
    config.stash[_CATALOG_FILES_KEY] = next(
        (output.catalog_files for output in outputs if output.catalog_files), []
    )
    if not records:
        return
    evidence_dir = config.rootpath / _WORK_DIR_NAME / "evidence"
    collected_names = {name for output in outputs for name in output.collected_names}
    stale_dirs = _stale_evidence_dirs(evidence_dir, collected_names)
    deselected_count = sum(output.deselected_count for output in outputs)
    if stale_dirs and _ran_all_tests(config, deselected_count):
        for stale_dir in stale_dirs:
            shutil.rmtree(stale_dir, ignore_errors=True)
        stale_dirs = []
    report_path = evidence_dir / _REPORT_NAME
    write_report(report_path, records, stale_dirs)
    config.stash[_REPORT_PATH_KEY] = report_path


def _stale_evidence_dirs(evidence_dir: Path, collected_names: set[str]) -> list[Path]:
    """証跡のフォルダのうち、今回集めたどのテストのものでもないもの。

    テストの名前を変えたり、parametrize のケースを減らしたりすると、前の名前のフォルダが残る。
    """
    if not evidence_dir.is_dir():
        return []
    return [path for path in evidence_dir.iterdir() if path.is_dir() and path.name not in collected_names]


def _ran_all_tests(config: pytest.Config, deselected_count: int) -> bool:
    """絞り込まずに全テストを集めたか。古い証跡を消してよいのは、このときだけにする。

    見分けられないときは、ほかのテストの証跡が消えないよう、絞り込みとみなす。
    """
    # -k・-m・--deselect・--sw などで外したテストがある。
    if deselected_count > 0:
        return False
    # --lf は、前回失敗しなかったファイルを、外したテストに数えずに集めない。
    # --ignore・--ignore-glob で外したファイルも、外したテストに数えない。
    for option in ("lf", "ignore", "ignore_glob"):
        if config.getoption(option, None):
            return False
    if config.args_source == pytest.Config.ArgsSource.TESTPATHS:
        return True
    if config.args_source == pytest.Config.ArgsSource.INVOCATION_DIR:
        # 引数なしでも、ルート以外のフォルダから実行すると、testpaths は使われず、
        # そのフォルダの下だけを集める。
        return config.invocation_params.dir == config.rootpath
    # テストのファイルやフォルダを引数で指定した（ArgsSource.ARGS）。
    return False


def pytest_terminal_summary(terminalreporter: pytest.TerminalReporter, config: pytest.Config) -> None:
    if hasattr(config, "workerinput"):
        return
    report_path = config.stash.get(_REPORT_PATH_KEY, None)
    if report_path is not None:
        terminalreporter.write_line(f"AviUtl2 の描画結果の一覧: {report_path}")
    catalog_files = config.stash.get(_CATALOG_FILES_KEY, [])
    if catalog_files:
        # カタログの登録フォームに書き写せるよう、カタログのデータと同じ形で出す。
        terminalreporter.write_line("配布物から置いたファイル（カタログの version.file と同じ形）:")
        terminalreporter.write_line(json.dumps(catalog_files, ensure_ascii=False, indent=2))


@dataclass(frozen=True)
class AviUtl2:
    environment: Environment
    evidence_dir: Path
    update_baselines: bool
    record: EvidenceRecord
    # assert_snapshot の基準画像を置くフォルダ（このテスト専用）。
    snapshot_dir: Path
    # AviUtl2 のウィンドウを表示して描くか（--aviutl2-show-window）。
    show_window: bool = False
    # このテストで assert_snapshot に使った name。同じ基準画像を取り違えないようにするため。
    _snapshot_names: set[str] = field(default_factory=set)

    def render(
        self,
        project: Project,
        frames: Sequence[int],
        *,
        timeout: float = 60,
        allow_log_errors: bool = False,
        ignore_log_errors: Sequence[str] = (),
        selected: TimelineObject | None = None,
        check_params: bool = True,
    ) -> RenderResult:
        """project を開いて frames を描画する。

        selected を渡すと、そのオブジェクトをオブジェクト設定ウィンドウで選択し、プレビューとして描画する。
        selected のオブジェクトでは obj.getoption("gui") が true になる（渡さなければ false）。
        置いたスクリプトの効果に、設定行に無い項目名を渡すと、起動する前に ValueError にする。
        AviUtl2 は知らない項目を無視して既定値で描くので、打ち間違いに気づけないため。
        わざと知らない項目を渡すときは check_params=False にする。
        """
        # 証跡のフォルダに、実際に開いたプロジェクト（selected のときは受け取り用のオブジェクトを
        # 足したもの）を残す。stacklevel=2 で、警告がこの render を呼んだ利用者のテストの行を指すようにする。
        prepared = prepare_render(
            self.environment,
            project,
            frames,
            self.evidence_dir,
            selected=selected,
            check_params=check_params,
            stacklevel=2,
        )
        # 準備で止まったとき（上で例外になったとき）は、前の描画結果を一覧に残したままにする。
        # 1 つのテストで複数回描画したときは、最後の描画結果だけを一覧に載せる。
        self.record.frames = {}
        self.record.animation_path = None
        self.record.render_ms = {}
        self.record.frame_labels = {}
        self.record.app_version = None
        result = render_prepared(
            self.environment,
            prepared,
            timeout=timeout,
            allow_log_errors=allow_log_errors,
            ignore_log_errors=ignore_log_errors,
            show_window=self.show_window,
            check_after_render=False,
        )
        self.record.frames = dict(result.image_paths)
        self.record.render_ms = dict(result.render_ms)
        self.record.app_version = result.app_version
        if len(result.images) >= 2:
            # 動きのある絵柄は、静止画を並べるより動かしたほうが確かめやすい。
            self.record.animation_path = write_frames_animation(
                result.images,
                Fraction(prepared.project.rate, prepared.project.scale),
                self.evidence_dir / "frames.webp",
            )
        # 描いた画像を証跡に残してから、項目名を確かめ直す。確かめで止まっても、何が描かれたかを見られる。
        check_rendered_params(prepared, result)
        return result

    def render_cases(
        self,
        cases: Mapping[str, Sequence[Effect]],
        *,
        width: int = 640,
        height: int = 480,
        timeout: float = 60,
        allow_log_errors: bool = False,
        ignore_log_errors: Sequence[str] = (),
        check_params: bool = True,
    ) -> CaseResult:
        """1 フレームで確かめられるケースを、AviUtl2 を 1 回だけ起動してまとめて描く。

        cases はケース id と、1 つのオブジェクトに付ける効果の並び。
        ケースは並べた順に 1 フレームずつずらして置く（cases_project を参照）。
        同じ起動の中で描くので、Lua の状態（package.loaded など）はケースをまたいで残る。
        """
        _check_case_ids(list(cases))
        frames = {case_id: frame for frame, case_id in enumerate(cases)}
        result = self.render(
            cases_project(cases, width, height),
            list(frames.values()),
            timeout=timeout,
            allow_log_errors=allow_log_errors,
            ignore_log_errors=ignore_log_errors,
            check_params=check_params,
        )
        self.record.frame_labels = {frame: case_id for case_id, frame in frames.items()}
        images = {case_id: result.images[frame] for case_id, frame in frames.items()}
        return CaseResult(images, frames, result)

    def assert_matches(
        self, actual: Image.Image, baseline_path: Path, *, tolerance: int = 0
    ) -> ImageComparison:
        """actual を baseline_path の基準画像と比べる。

        actual を描いた AviUtl2 の版は分からないので、このテストで最後に描画したときの版とみなす。
        """
        comparison = compare_images(
            actual,
            baseline_path,
            self.evidence_dir,
            tolerance=tolerance,
            update=self.update_baselines,
            app_version=self.record.app_version,
        )
        # 一致しなくても一覧に載せられるよう、例外にする前に記録する。
        self.record.comparisons.append(comparison)
        if not comparison.passed:
            raise ImageMismatch(comparison.describe(), [comparison])
        return comparison

    def assert_snapshot(
        self, result: RenderResult | CaseResult, *, name: str = "", tolerance: int = 0
    ) -> list[ImageComparison]:
        """描画した全フレームを、テスト名から決まる基準画像と比べる。

        基準画像は <snapshot_dir>/frame_00005.png（name を付けたときは <snapshot_dir>/<name>/ の下）。
        render_cases の結果を渡したときは <snapshot_dir>/<ケース id>.png にする。
        ケースを足したり並べ替えたりしても、基準画像がずれないようにするため。
        1 つのテストで複数回描画したときは、name を付けて区別する。
        一致しないフレームがあっても途中で止めず、全フレームを比べてからまとめて報告する。
        """
        if name != _safe_name(name):
            raise ValueError(f"name にファイル名に使えない文字が含まれています: {name!r}")
        if name in self._snapshot_names:
            label = f"name={name!r} の" if name else "name を付けない"
            raise ValueError(
                f"このテストで {label} assert_snapshot が 2 回呼ばれました。name で区別してください"
            )
        self._snapshot_names.add(name)

        baseline_dir = self.snapshot_dir / name if name else self.snapshot_dir
        evidence_dir = self.evidence_dir / "snapshot" / name if name else self.evidence_dir / "snapshot"
        # 基準画像のファイル名と、比べる画像。
        if isinstance(result, CaseResult):
            targets = {f"{case_id}.png": image for case_id, image in result.images.items()}
            app_version = result.render_result.app_version
        else:
            targets = {f"frame_{frame:05d}.png": image for frame, image in sorted(result.images.items())}
            app_version = result.app_version
        comparisons = []
        for baseline_name, image in targets.items():
            comparison = compare_images(
                image,
                baseline_dir / baseline_name,
                evidence_dir,
                tolerance=tolerance,
                update=self.update_baselines,
                app_version=app_version,
            )
            # 一致しなくても一覧に載せられるよう、例外にする前に記録する。
            self.record.comparisons.append(comparison)
            comparisons.append(comparison)

        failures = [comparison for comparison in comparisons if not comparison.passed]
        if failures:
            summary = f"{len(comparisons)} フレーム中 {len(failures)} フレームが基準画像と一致しません"
            raise ImageMismatch("\n".join([summary, *(failure.describe() for failure in failures)]), failures)
        return comparisons


@pytest.fixture(scope="session")
def aviutl2_scripts() -> Mapping[str, Path]:
    """Script フォルダの下に置くフォルダ名と、その中身にするフォルダ。"""
    return {}


@pytest.fixture(scope="session")
def aviutl2_plugins() -> Sequence[Path]:
    """Plugin フォルダに置くファイルかフォルダ（.auf2 など）。"""
    return ()


@pytest.fixture(scope="session")
def aviutl2_package() -> Package | None:
    """配布物とインストール手順。指定すると、手順どおりに置いてから検査する。"""
    return None


@pytest.fixture(scope="session")
def aviutl2_environment(
    pytestconfig: pytest.Config,
    aviutl2_scripts: Mapping[str, Path],
    aviutl2_plugins: Sequence[Path],
    aviutl2_package: Package | None,
) -> Environment:
    app_dir = Path(pytestconfig.getoption("--aviutl2-app"))
    if not (app_dir / "aviutl2.exe").exists():
        pytest.skip(f"AviUtl2 が見つかりません: {app_dir}")
    environment = create_environment(
        pytestconfig.rootpath / _WORK_DIR_NAME / app_folder_name(pytestconfig),
        app_dir,
        aviutl2_scripts,
        plugins=aviutl2_plugins,
        package=aviutl2_package,
    )
    pytestconfig.stash[_CATALOG_FILES_KEY] = [
        installed_file.to_catalog() for installed_file in environment.installed_files
    ]
    _warn_non_utf8_scripts(environment)
    # 差し込み方が AviUtl2 と違って誤検出したときなどのために、オプションで外せるようにする。
    if not pytestconfig.getoption("--aviutl2-skip-script-check"):
        _check_scripts_load(environment)
    return environment


def _warn_non_utf8_scripts(environment: Environment) -> None:
    """UTF-8 として読めないスクリプトを警告する（ファイルごとに 1 回）。

    AviUtl2 も UTF-8 として読むので、Shift_JIS などで保存したスクリプトは、エラーにならずに
    項目名や文字列（obj.load の図形の名前など）が文字化けしたまま動いてしまう。
    """
    for message in dict.fromkeys(definition.encoding_error for definition in environment.scripts):
        if message:
            warnings.warn(message, stacklevel=2)


def _check_scripts_load(environment: Environment) -> None:
    """置いたスクリプトを AviUtl2 の Lua で読み込み、読み込めないものがあれば描画する前に止める。

    構文エラーや local の上限は、AviUtl2 では描画したときのログにしか出ない。
    セッションの fixture で止めるので、AviUtl2 を使うテストはすべて同じ理由でエラーになる。
    """
    try:
        errors = check_scripts(environment.scripts, environment.root)
    except LuaUnavailableError as error:
        warnings.warn(f"スクリプトの読み込みの検査を省きました: {error}", stacklevel=2)
        return
    if errors:
        raise ScriptLoadError("\n".join(["AviUtl2 が読み込めないスクリプトがあります:", *errors]))


def app_folder_name(config: pytest.Config) -> str:
    """検証用の環境を作るフォルダの名前。

    pytest-xdist で並列に実行するときは、ワーカーごとに分ける（例: app-gw0）。
    同じフォルダを共有すると、ワーカー同士が環境を作り直して消し合うため。
    """
    # xdist のワーカーでは、config に workerinput（ワーカー ID などを持つ dict）が付く。
    worker_input = getattr(config, "workerinput", None)
    if worker_input is None:
        return "app"
    return f"app-{worker_input['workerid']}"


def _safe_name(text: str) -> str:
    """ファイル名に使えない文字を _ に置き換える。"""
    return re.sub(r'[<>:"/\\|?*\[\]]+', "_", text)


# Windows で、拡張子を付けてもファイル名に使えない名前。
_RESERVED_FILE_NAMES = {
    "CON",
    "PRN",
    "AUX",
    "NUL",
    *(f"COM{number}" for number in range(1, 10)),
    *(f"LPT{number}" for number in range(1, 10)),
}


def _check_case_ids(case_ids: Sequence[str]) -> None:
    """ケース id が、そのまま基準画像のファイル名（<ケース id>.png）に使えるかを確かめる。"""
    seen: dict[str, str] = {}
    for case_id in case_ids:
        if not case_id or case_id != _safe_name(case_id) or any(ord(char) < 32 for char in case_id):
            raise ValueError(f"ケース id は、空でなく、ファイル名に使える文字にしてください: {case_id!r}")
        if case_id != case_id.rstrip(" ."):
            # Windows は、ファイル名の末尾の空白とピリオドを取り除いてしまう。
            raise ValueError(f"ケース id の末尾に空白やピリオドは使えません: {case_id!r}")
        if case_id.split(".")[0].upper() in _RESERVED_FILE_NAMES:
            raise ValueError(f"ケース id に Windows の予約名は使えません: {case_id!r}")
        # Windows はファイル名の大文字と小文字を区別しないので、同じ基準画像になってしまう。
        key = case_id.casefold()
        if key in seen:
            raise ValueError(
                f"ケース id {seen[key]!r} と {case_id!r} は、大文字と小文字の違いだけです。"
                "基準画像が同じファイルになるので、名前を変えてください"
            )
        seen[key] = case_id


@pytest.fixture
def aviutl2_baselines(request: pytest.FixtureRequest) -> Path:
    """assert_snapshot の基準画像を置くフォルダ。既定はテストファイルと同じ場所の baselines。

    この下に <テストファイル名>/<テスト名>/ を作って基準画像を置く。
    """
    return request.path.parent / "baselines"


@pytest.fixture
def aviutl2(
    request: pytest.FixtureRequest,
    aviutl2_environment: Environment,
    aviutl2_baselines: Path,
) -> AviUtl2:
    test_name = _safe_name(request.node.nodeid)
    evidence_dir = request.config.rootpath / _WORK_DIR_NAME / "evidence" / test_name
    # 前回の失敗で残った画像を、今回の結果と取り違えないようにする。
    shutil.rmtree(evidence_dir, ignore_errors=True)
    record = EvidenceRecord(request.node.nodeid, evidence_dir)
    request.node.stash[_RECORD_KEY] = record
    # テスト名にはパラメータ化の [...] も含める。
    snapshot_dir = aviutl2_baselines / request.path.stem / _safe_name(request.node.name)
    return AviUtl2(
        aviutl2_environment,
        evidence_dir,
        request.config.getoption("--aviutl2-update-baselines"),
        record,
        snapshot_dir,
        show_window=request.config.getoption("--aviutl2-show-window"),
    )
