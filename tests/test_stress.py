"""大きな負荷をかけても、本物の AviUtl2 で正しく描けるかを確かめる（#39 の①量）。

時間がかかるので毎回は実行せず、リリース前に `uv run task test:stress` で実行する。
どの負荷でも、描いた画像が正しいことに加えて、AviUtl2 のプロセスと、
途中で書いた大きなファイルが残らないことを確かめる。
"""

from pathlib import Path

import pytest

from aviutl2_pyrrhulina import Effect, Project, TimelineObject
from aviutl2_pyrrhulina.pytest_plugin import AviUtl2

pytestmark = [pytest.mark.aviutl2, pytest.mark.stress]

# 同時に起動する AviUtl2 の数と、並列で描くテストの数。
PARALLEL_WORKERS = 8
PARALLEL_TESTS = 32
# 同じ環境で続けて描く回数。
REPEATED_RENDERS = 50
# 1 回の起動で描くフレームの数。
MANY_FRAMES = 1000
# 大きな画像の幅と高さ。RGBA の生データで 256 MiB になる。
LARGE_IMAGE_SIZE = 8192

SCRIPTS_DIR = Path(__file__).parent / "scripts"


def _square_project(width: int, height: int, last_frame: int, size: str) -> Project:
    """中央に、1 辺が size の四角形を描くプロジェクト。"""
    effects = [Effect("square", {"サイズ": size}), Effect("標準描画")]
    return Project(width, height, [TimelineObject(0, 0, last_frame, effects)])


def _centered_box(width: int, height: int, size: int) -> tuple[int, int, int, int]:
    """中央に置いた、1 辺が size（偶数）の四角形の範囲。"""
    left = (width - size) // 2
    top = (height - size) // 2
    return (left, top, left + size, top + size)


def _assert_aviutl2_is_not_running(app_root: Path) -> None:
    """app_root の AviUtl2 が起動したまま残っていないことを確かめる。

    Windows では、起動中の実行ファイルを書き込み用に開けない。この環境の実行ファイルだけを見るので、
    利用者が普段使っている AviUtl2 には触れない。
    """
    with (app_root / "aviutl2.exe").open("r+b"):
        pass


def _assert_no_raw_images(folder: Path) -> None:
    """検証用プラグインが書いた、圧縮していない画像が残っていないことを確かめる。"""
    assert list(folder.rglob("*.rgba")) == []


def test_running_aviutl2_would_be_noticed(aviutl2: AviUtl2, monkeypatch: pytest.MonkeyPatch) -> None:
    # 上の確かめが、起動中の AviUtl2 を本当に見分けられることを確かめる。
    app_root = aviutl2.environment.root
    noticed = []

    def check_while_running(process_id: int) -> list:
        try:
            _assert_aviutl2_is_not_running(app_root)
        except PermissionError:
            noticed.append(process_id)
        return []

    monkeypatch.setattr("aviutl2_pyrrhulina.runner.find_dialogs", check_while_running)
    aviutl2.render(_square_project(320, 240, 0, "100.00"), [0])

    assert noticed
    _assert_aviutl2_is_not_running(app_root)


_PARALLEL_CONFTEST = f"""
from pathlib import Path
import pytest

@pytest.fixture(scope="session")
def aviutl2_scripts():
    return {{"pyrrhulina-tests": Path({str(SCRIPTS_DIR)!r})}}
"""

# 並列で描くテスト。大きさをテストごとに変え、ほかのワーカーの画像と取り違えたら分かるようにする。
_PARALLEL_TESTS = f"""
import pytest
from aviutl2_pyrrhulina import Effect, Project, TimelineObject

@pytest.mark.parametrize("size", [10 + 2 * index for index in range({PARALLEL_TESTS})])
def test_square(aviutl2, size):
    effects = [Effect("square", {{"サイズ": f"{{size}}.00"}}), Effect("標準描画")]
    result = aviutl2.render(Project(320, 240, [TimelineObject(0, 0, 0, effects)]), [0])
    half = size // 2
    assert result.images[0].getbbox() == (160 - half, 120 - half, 160 + half, 120 + half)
"""


def test_many_workers_render_at_the_same_time(
    pytester: pytest.Pytester, pytestconfig: pytest.Config, monkeypatch: pytest.MonkeyPatch
) -> None:
    app_dir = Path(pytestconfig.getoption("--aviutl2-app"))
    if not (app_dir / "aviutl2.exe").exists():
        pytest.skip(f"AviUtl2 が見つかりません: {app_dir}")
    pytester.makeconftest(_PARALLEL_CONFTEST)
    pytester.makepyfile(test_parallel_square=_PARALLEL_TESTS)
    # 別のプロセスの出力を UTF-8 で読むため（既定は Windows のコードページになる）。
    monkeypatch.setenv("PYTHONIOENCODING", "utf-8")

    result = pytester.runpytest_subprocess(
        f"--aviutl2-app={app_dir}", "-n", str(PARALLEL_WORKERS), timeout=600
    )

    result.assert_outcomes(passed=PARALLEL_TESTS)
    work_dir = pytester.path / ".aviutl2-pyrrhulina"
    report = (work_dir / "evidence" / "index.html").read_text(encoding="utf-8")
    assert f"テスト {PARALLEL_TESTS} 件" in report
    app_roots = sorted(work_dir.glob("app-gw*"))
    assert len(app_roots) == PARALLEL_WORKERS
    for app_root in app_roots:
        _assert_aviutl2_is_not_running(app_root)
    _assert_no_raw_images(work_dir)


def test_many_renders_in_a_row(aviutl2: AviUtl2) -> None:
    for index in range(REPEATED_RENDERS):
        # 前の回の画像と取り違えたら分かるよう、毎回大きさを変える。
        size = 10 + 2 * index
        result = aviutl2.render(_square_project(320, 240, 0, f"{size}.00"), [0])
        assert result.images[0].getbbox() == _centered_box(320, 240, size), f"{index + 1} 回目"

    _assert_aviutl2_is_not_running(aviutl2.environment.root)
    _assert_no_raw_images(aviutl2.evidence_dir)


def test_many_frames_in_one_launch(aviutl2: AviUtl2) -> None:
    # 四角形を 10 から 110 まで、少しずつ大きくする。フレームの取り違えや抜けがあれば、大きさの順が崩れる。
    project = _square_project(160, 120, MANY_FRAMES - 1, "10.00,110.00,直線移動,0")

    result = aviutl2.render(project, list(range(MANY_FRAMES)), timeout=300)

    assert list(result.images) == list(range(MANY_FRAMES))
    widths = []
    for image in result.images.values():
        box = image.getbbox()
        assert box is not None
        widths.append(box[2] - box[0])
    assert widths == sorted(widths)
    assert widths[0] == 10
    assert abs(widths[MANY_FRAMES // 2] - 60) <= 2
    assert abs(widths[-1] - 110) <= 2
    assert set(result.render_ms) == set(range(MANY_FRAMES))
    _assert_aviutl2_is_not_running(aviutl2.environment.root)
    _assert_no_raw_images(aviutl2.evidence_dir)


def test_large_image(aviutl2: AviUtl2) -> None:
    project = _square_project(LARGE_IMAGE_SIZE, LARGE_IMAGE_SIZE, 0, "200.00")

    result = aviutl2.render(project, [0], timeout=300)

    image = result.images[0]
    assert image.size == (LARGE_IMAGE_SIZE, LARGE_IMAGE_SIZE)
    assert image.getbbox() == _centered_box(LARGE_IMAGE_SIZE, LARGE_IMAGE_SIZE, 200)
    _assert_aviutl2_is_not_running(aviutl2.environment.root)
    _assert_no_raw_images(aviutl2.evidence_dir)
