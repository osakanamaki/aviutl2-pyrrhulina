"""pytest-xdist で並列に実行したときの、環境の分け方と証跡の一覧のまとめ方を確かめる。

AviUtl2 は起動しない。
"""

from pathlib import Path
from types import SimpleNamespace
from typing import cast

import pytest
from PIL import Image

from aviutl2_pyrrhulina.pytest_plugin import app_folder_name


def _config(**attributes: object) -> pytest.Config:
    return cast(pytest.Config, SimpleNamespace(**attributes))


def test_environment_folder_is_shared_when_not_parallel() -> None:
    assert app_folder_name(_config()) == "app"


def test_environment_folder_is_separated_for_each_worker() -> None:
    assert app_folder_name(_config(workerinput={"workerid": "gw3", "workercount": 4})) == "app-gw3"


_CONFTEST = """
import pytest
from aviutl2_pyrrhulina.environment import Environment

@pytest.fixture(scope="session")
def aviutl2_environment(tmp_path_factory):
    return Environment(tmp_path_factory.mktemp("app"))
"""

_TESTS = """
from pathlib import Path
from PIL import Image

BASELINE = Path(__file__).parent / "baselines" / "red.png"

def test_red_{index}(aviutl2):
    aviutl2.assert_matches(Image.new("RGBA", (4, 4), (255, 0, 0, 255)), BASELINE)
"""


def _setup(pytester: pytest.Pytester, test_count: int) -> Path:
    pytester.makeconftest(_CONFTEST)
    for index in range(test_count):
        pytester.makepyfile(**{f"test_sample_{index}": _TESTS.format(index=index)})
    baseline = pytester.path / "baselines" / "red.png"
    baseline.parent.mkdir()
    Image.new("RGBA", (4, 4), (255, 0, 0, 255)).save(baseline)
    return pytester.path / ".aviutl2-pyrrhulina" / "evidence"


def test_report_collects_records_from_every_worker(
    pytester: pytest.Pytester, monkeypatch: pytest.MonkeyPatch
) -> None:
    evidence_dir = _setup(pytester, 4)
    # 別のプロセスの出力を UTF-8 で読むため（既定は Windows のコードページになる）。
    monkeypatch.setenv("PYTHONIOENCODING", "utf-8")

    result = pytester.runpytest_subprocess("-n", "2")

    result.assert_outcomes(passed=4)
    text = (evidence_dir / "index.html").read_text(encoding="utf-8")
    assert "テスト 4 件" in text
    for index in range(4):
        assert f"test_red_{index}" in text
    # 一覧の場所は、コントローラーが 1 回だけ出す。
    assert result.stdout.str().count("AviUtl2 の描画結果の一覧") == 1


def test_stale_evidence_is_removed_when_all_tests_run(pytester: pytest.Pytester) -> None:
    evidence_dir = _setup(pytester, 1)
    stale_dir = evidence_dir / "test_renamed.py__test_old"
    stale_dir.mkdir(parents=True)

    pytester.runpytest().assert_outcomes(passed=1)

    assert not stale_dir.exists()
    assert "今回は実行していない" not in (evidence_dir / "index.html").read_text(encoding="utf-8")


def test_stale_evidence_is_kept_and_listed_when_tests_are_narrowed(pytester: pytest.Pytester) -> None:
    evidence_dir = _setup(pytester, 2)
    pytester.runpytest().assert_outcomes(passed=2)
    other_dir = next(path for path in evidence_dir.iterdir() if "test_red_1" in path.name)

    pytester.runpytest("-k", "test_red_0").assert_outcomes(passed=1)

    assert other_dir.exists()
    text = (evidence_dir / "index.html").read_text(encoding="utf-8")
    assert "今回は実行していない" in text
    assert other_dir.name in text


def test_stale_evidence_is_kept_when_files_are_given(pytester: pytest.Pytester) -> None:
    evidence_dir = _setup(pytester, 2)
    pytester.runpytest().assert_outcomes(passed=2)
    other_dir = next(path for path in evidence_dir.iterdir() if "test_red_1" in path.name)

    pytester.runpytest("test_sample_0.py").assert_outcomes(passed=1)

    assert other_dir.exists()


def test_stale_evidence_is_kept_when_last_failed_skips_files(pytester: pytest.Pytester) -> None:
    evidence_dir = _setup(pytester, 1)
    pytester.makepyfile(test_failing="def test_fail(aviutl2):\n    assert False\n")
    pytester.runpytest().assert_outcomes(passed=1, failed=1)
    other_dir = next(path for path in evidence_dir.iterdir() if "test_red_0" in path.name)

    # --lf は、失敗しなかった test_sample_0.py を集めずに飛ばす（外したテストに数えない）。
    pytester.runpytest("--lf").assert_outcomes(failed=1)

    assert other_dir.exists()


def test_stale_evidence_is_kept_when_run_from_subfolder(
    pytester: pytest.Pytester, monkeypatch: pytest.MonkeyPatch
) -> None:
    evidence_dir = _setup(pytester, 1)
    # ルートを pytester.path に固定する（ini が無いと、実行したフォルダがルートになる）。
    pytester.makeini("[pytest]\n")
    sub_dir = pytester.mkpydir("sub")
    (sub_dir / "test_sub.py").write_text("def test_sub(aviutl2):\n    aviutl2.record\n", encoding="utf-8")
    pytester.runpytest().assert_outcomes(passed=2)
    other_dir = next(path for path in evidence_dir.iterdir() if "test_red_0" in path.name)

    monkeypatch.chdir(sub_dir)
    pytester.runpytest().assert_outcomes(passed=1)

    assert other_dir.exists()
