import json
from pathlib import Path

import pytest
from PIL import Image

from aviutl2_pyrrhulina import EvidenceRecord, compare_images, write_report


def _save(path: Path, color: tuple[int, int, int, int]) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    Image.new("RGBA", (4, 4), color).save(path)
    return path


def test_report_lists_failed_tests_first(tmp_path: Path) -> None:
    records = [
        EvidenceRecord("tests/test_a.py::test_passed", tmp_path / "a", outcome="passed"),
        EvidenceRecord("tests/test_b.py::test_failed", tmp_path / "b", outcome="failed", failure_text="boom"),
    ]

    text = write_report(tmp_path / "index.html", records).read_text(encoding="utf-8")

    assert text.index("test_failed") < text.index("test_passed")
    assert "boom" in text
    assert "失敗 1 件" in text


def test_report_refers_to_images_by_relative_path(tmp_path: Path) -> None:
    evidence_dir = tmp_path / "evidence" / "test_x"
    frame = _save(evidence_dir / "frame_00003.png", (1, 2, 3, 255))
    record = EvidenceRecord("test_x", evidence_dir, outcome="passed", frames={3: frame})

    text = write_report(tmp_path / "evidence" / "index.html", [record]).read_text(encoding="utf-8")

    assert 'src="test_x/frame_00003.png"' in text
    assert "フレーム 3" in text


def test_report_shows_baseline_actual_and_diff_side_by_side(tmp_path: Path) -> None:
    baseline = _save(tmp_path / "baselines" / "square.png", (1, 2, 3, 255))
    evidence_dir = tmp_path / "evidence" / "test_x"
    comparison = compare_images(Image.new("RGBA", (4, 4), (1, 2, 3, 255)), baseline, evidence_dir)
    record = EvidenceRecord("test_x", evidence_dir, outcome="passed", comparisons=[comparison])

    text = write_report(tmp_path / "evidence" / "index.html", [record]).read_text(encoding="utf-8")

    assert 'src="../baselines/square.png"' in text
    assert 'src="test_x/square.actual.png"' in text
    assert 'src="test_x/square.diff.png"' in text
    assert "一致" in text


def test_report_escapes_test_names(tmp_path: Path) -> None:
    record = EvidenceRecord("test_x[<b>]", tmp_path / "x", outcome="passed")

    text = write_report(tmp_path / "index.html", [record]).read_text(encoding="utf-8")

    assert "test_x[&lt;b&gt;]" in text
    assert "<b>" not in text


def test_report_does_not_load_external_files(tmp_path: Path) -> None:
    text = write_report(tmp_path / "index.html", [EvidenceRecord("t", tmp_path)]).read_text(encoding="utf-8")

    assert "http://" not in text and "https://" not in text


# AviUtl2 を起動せずに、fixture の記録と一覧の作成を確かめる。
_CONFTEST = """
import pytest
from aviutl2_pyrrhulina.environment import Environment

@pytest.fixture(scope="session")
def aviutl2_environment(tmp_path_factory):
    return Environment(tmp_path_factory.mktemp("app"))
"""

_TESTS = """
import json
from pathlib import Path
from PIL import Image

BASELINE = Path(__file__).parent / "baselines" / "red.png"

def test_matches(aviutl2):
    aviutl2.assert_matches(Image.new("RGBA", (4, 4), (255, 0, 0, 255)), BASELINE)

def test_does_not_match(aviutl2):
    aviutl2.assert_matches(Image.new("RGBA", (4, 4), (0, 0, 255, 255)), BASELINE)

def test_without_aviutl2():
    pass
"""


def test_plugin_writes_report_after_session(pytester: pytest.Pytester) -> None:
    pytester.makeconftest(_CONFTEST)
    pytester.makepyfile(test_sample=_TESTS)
    _save(pytester.path / "baselines" / "red.png", (255, 0, 0, 255))

    result = pytester.runpytest()

    result.assert_outcomes(passed=2, failed=1)
    report_path = pytester.path / ".aviutl2-pyrrhulina" / "evidence" / "index.html"
    result.stdout.fnmatch_lines([f"*{report_path}*"])
    text = report_path.read_text(encoding="utf-8")
    assert text.index("test_does_not_match") < text.index("test_matches")
    assert "test_without_aviutl2" not in text
    assert "不一致" in text and "一致" in text


def test_plugin_writes_no_report_without_aviutl2_tests(pytester: pytest.Pytester) -> None:
    pytester.makepyfile("def test_plain():\n    pass\n")

    pytester.runpytest().assert_outcomes(passed=1)

    assert not (pytester.path / ".aviutl2-pyrrhulina" / "evidence" / "index.html").exists()


def test_record_survives_round_trip_through_json(tmp_path: Path) -> None:
    baseline = _save(tmp_path / "baselines" / "square.png", (1, 2, 3, 255))
    comparison = compare_images(Image.new("RGBA", (4, 4), (9, 2, 3, 255)), baseline, tmp_path / "x")
    record = EvidenceRecord(
        "test_x",
        tmp_path / "x",
        outcome="failed",
        failure_text="boom",
        frames={3: tmp_path / "x" / "frame_00003.png"},
        animation_path=tmp_path / "x" / "frames.webp",
        comparisons=[comparison],
        render_ms={3: 3.262},
        frame_labels={3: "negative"},
        app_version="2.1.20 (2012000)",
    )

    restored = EvidenceRecord.from_dict(json.loads(json.dumps(record.to_dict())))

    assert restored == record


def test_report_shows_case_id_and_render_time(tmp_path: Path) -> None:
    evidence_dir = tmp_path / "evidence" / "test_x"
    frame = _save(evidence_dir / "frame_00003.png", (1, 2, 3, 255))
    record = EvidenceRecord(
        "test_x", evidence_dir, frames={3: frame}, render_ms={3: 3.262}, frame_labels={3: "negative"}
    )

    text = write_report(tmp_path / "evidence" / "index.html", [record]).read_text(encoding="utf-8")

    assert "フレーム 3（negative） 3.26 ms" in text


def test_report_shows_aviutl2_version_and_version_change(tmp_path: Path) -> None:
    baseline = tmp_path / "baselines" / "square.png"
    compare_images(
        Image.new("RGBA", (4, 4), (1, 2, 3, 255)),
        baseline,
        tmp_path / "x",
        update=True,
        app_version="2.1.17 (2011700)",
    )
    comparison = compare_images(
        Image.new("RGBA", (4, 4), (9, 2, 3, 255)), baseline, tmp_path / "x", app_version="2.1.20 (2012000)"
    )
    record = EvidenceRecord(
        "test_x", tmp_path / "x", outcome="failed", comparisons=[comparison], app_version="2.1.20 (2012000)"
    )

    text = write_report(tmp_path / "index.html", [record]).read_text(encoding="utf-8")

    assert "AviUtl2 2.1.20 (2012000)" in text
    assert "基準画像は AviUtl2 2.1.17 (2011700) で作成、今は 2.1.20 (2012000) です" in text


def test_report_shows_why_baseline_cannot_be_read(tmp_path: Path) -> None:
    baseline = tmp_path / "baselines" / "square.png"
    baseline.parent.mkdir()
    baseline.write_bytes(b"")
    evidence_dir = tmp_path / "evidence" / "test_x"
    comparison = compare_images(Image.new("RGBA", (4, 4), (1, 2, 3, 255)), baseline, evidence_dir)
    record = EvidenceRecord("test_x", evidence_dir, outcome="failed", comparisons=[comparison])

    text = write_report(tmp_path / "evidence" / "index.html", [record]).read_text(encoding="utf-8")

    assert "基準画像を読めない" in text
    assert "UnidentifiedImageError" in text
    # 表示できない基準画像は載せず、今回の画像だけを載せる。
    assert 'src="../baselines/square.png"' not in text
    assert 'src="test_x/square.actual.png"' in text
