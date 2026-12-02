from pathlib import Path

import pytest
from PIL import Image

from aviutl2_pyrrhulina import ComparisonStatus, ImageMismatch, assert_images_match, compare_images


def _image(color: tuple[int, int, int, int]) -> Image.Image:
    return Image.new("RGBA", (4, 4), color)


def test_same_image_matches(tmp_path: Path) -> None:
    baseline = tmp_path / "baseline.png"
    _image((10, 20, 30, 255)).save(baseline)

    assert_images_match(_image((10, 20, 30, 255)), baseline, tmp_path / "evidence")


def test_difference_within_tolerance_matches(tmp_path: Path) -> None:
    baseline = tmp_path / "baseline.png"
    _image((10, 20, 30, 255)).save(baseline)

    assert_images_match(_image((12, 20, 30, 255)), baseline, tmp_path / "evidence", tolerance=2)


def test_mismatch_leaves_actual_and_diff(tmp_path: Path) -> None:
    baseline = tmp_path / "baseline.png"
    _image((10, 20, 30, 255)).save(baseline)

    with pytest.raises(ImageMismatch):
        assert_images_match(_image((13, 20, 30, 255)), baseline, tmp_path / "evidence", tolerance=2)

    assert (tmp_path / "evidence" / "baseline.actual.png").exists()
    assert (tmp_path / "evidence" / "baseline.diff.png").exists()


def test_missing_baseline_fails_without_creating_it(tmp_path: Path) -> None:
    baseline = tmp_path / "baseline.png"

    with pytest.raises(ImageMismatch):
        assert_images_match(_image((0, 0, 0, 255)), baseline, tmp_path / "evidence")

    assert not baseline.exists()
    assert (tmp_path / "evidence" / "baseline.actual.png").exists()


def test_size_mismatch_fails(tmp_path: Path) -> None:
    baseline = tmp_path / "baseline.png"
    Image.new("RGBA", (8, 4)).save(baseline)

    with pytest.raises(ImageMismatch):
        assert_images_match(_image((0, 0, 0, 0)), baseline, tmp_path / "evidence")


def test_update_writes_baseline(tmp_path: Path) -> None:
    baseline = tmp_path / "new" / "baseline.png"

    assert_images_match(_image((1, 2, 3, 255)), baseline, tmp_path / "evidence", update=True)

    assert Image.open(baseline).getpixel((0, 0)) == (1, 2, 3, 255)


def test_color_of_fully_transparent_pixels_is_ignored(tmp_path: Path) -> None:
    baseline = tmp_path / "baseline.png"
    _image((0, 0, 0, 0)).save(baseline)

    assert_images_match(_image((255, 255, 255, 0)), baseline, tmp_path / "evidence")


def test_match_leaves_actual_and_diff_for_review(tmp_path: Path) -> None:
    baseline = tmp_path / "baseline.png"
    _image((10, 20, 30, 255)).save(baseline)

    comparison = assert_images_match(_image((11, 20, 30, 255)), baseline, tmp_path / "evidence", tolerance=1)

    assert comparison.status == ComparisonStatus.MATCHED
    assert comparison.max_difference == 1
    assert comparison.actual_path == tmp_path / "evidence" / "baseline.actual.png"
    assert comparison.actual_path.exists()
    assert comparison.diff_path is not None and comparison.diff_path.exists()


def test_compare_images_reports_mismatch_without_raising(tmp_path: Path) -> None:
    baseline = tmp_path / "baseline.png"
    _image((10, 20, 30, 255)).save(baseline)

    comparison = compare_images(_image((20, 20, 30, 255)), baseline, tmp_path / "evidence")

    assert comparison.status == ComparisonStatus.MISMATCHED
    assert not comparison.passed
    assert comparison.max_difference == 10


def test_mismatch_exception_carries_comparison(tmp_path: Path) -> None:
    with pytest.raises(ImageMismatch) as error:
        assert_images_match(_image((0, 0, 0, 255)), tmp_path / "none.png", tmp_path / "evidence")

    assert [comparison.status for comparison in error.value.comparisons] == [
        ComparisonStatus.MISSING_BASELINE
    ]


def test_update_records_aviutl2_version_in_png(tmp_path: Path) -> None:
    baseline = tmp_path / "baseline.png"

    compare_images(
        _image((10, 20, 30, 255)),
        baseline,
        tmp_path / "evidence",
        update=True,
        app_version="2.1.17 (2011700)",
    )

    with Image.open(baseline) as written:
        assert written.info["aviutl2-version"] == "2.1.17 (2011700)"
    comparison = compare_images(
        _image((10, 20, 30, 255)), baseline, tmp_path / "evidence", app_version="2.1.17 (2011700)"
    )
    assert comparison.baseline_version == "2.1.17 (2011700)"


def test_mismatch_mentions_that_aviutl2_version_changed(tmp_path: Path) -> None:
    baseline = tmp_path / "baseline.png"
    compare_images(
        _image((10, 20, 30, 255)),
        baseline,
        tmp_path / "evidence",
        update=True,
        app_version="2.1.17 (2011700)",
    )

    with pytest.raises(ImageMismatch) as error:
        assert_images_match(
            _image((99, 20, 30, 255)), baseline, tmp_path / "evidence", app_version="2.1.20 (2012000)"
        )

    assert "基準画像は AviUtl2 2.1.17 (2011700) で作成、今は 2.1.20 (2012000) です" in str(error.value)


@pytest.mark.parametrize(
    ("recorded", "current"),
    [("2.1.20 (2012000)", "2.1.20 (2012000)"), (None, "2.1.20 (2012000)"), ("2.1.17 (2011700)", None)],
)
def test_mismatch_without_known_version_change_is_reported_as_before(
    tmp_path: Path, recorded: str | None, current: str | None
) -> None:
    baseline = tmp_path / "baseline.png"
    compare_images(
        _image((10, 20, 30, 255)), baseline, tmp_path / "evidence", update=True, app_version=recorded
    )

    comparison = compare_images(
        _image((99, 20, 30, 255)), baseline, tmp_path / "evidence", app_version=current
    )

    assert comparison.status == ComparisonStatus.MISMATCHED
    assert not comparison.version_changed
    assert "で作成" not in comparison.describe()
