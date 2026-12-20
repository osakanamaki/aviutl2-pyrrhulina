import io
import json
from pathlib import Path

import pytest
from PIL import Image

from aviutl2_pyrrhulina import ComparisonStatus, ImageMismatch, assert_images_match, compare_images
from aviutl2_pyrrhulina.compare import ImageComparison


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


def _noisy_png() -> bytes:
    """画素データが圧縮で小さくならない PNG。途中で切ったとき、画素データの途中で切れるようにする。"""
    pixels = bytes((index * 7919) % 251 for index in range(128 * 128 * 4))
    buffer = io.BytesIO()
    Image.frombytes("RGBA", (128, 128), pixels).save(buffer, format="PNG")
    return buffer.getvalue()


def _broken_png(damage: str) -> bytes:
    data = _noisy_png()
    if damage == "empty":
        return b""
    if damage == "not_png":
        return "基準画像ではないテキスト".encode()
    if damage == "truncated":
        return data[: len(data) // 2]
    # IHDR（幅と高さ）の 1 バイトを変えて、チェックサムを合わなくする。
    return data[:20] + bytes([data[20] ^ 0xFF]) + data[21:]


@pytest.mark.parametrize("damage", ["empty", "not_png", "truncated", "bad_checksum"])
def test_broken_baseline_is_reported_with_its_path(tmp_path: Path, damage: str) -> None:
    # 壊れた基準画像でも、Pillow の例外のまま止めず、どのファイルかと直し方を伝える（#39 の②）。
    baseline = tmp_path / "baseline.png"
    baseline.write_bytes(_broken_png(damage))
    actual = Image.new("RGBA", (128, 128), (10, 20, 30, 255))

    comparison = compare_images(actual, baseline, tmp_path / "evidence")

    assert comparison.status == ComparisonStatus.BROKEN_BASELINE
    assert not comparison.passed
    assert comparison.read_error
    description = comparison.describe()
    assert str(baseline) in description
    assert "基準画像を更新" in description
    assert (tmp_path / "evidence" / "baseline.actual.png").exists()
    with pytest.raises(ImageMismatch, match="基準画像を画像として読めません"):
        assert_images_match(actual, baseline, tmp_path / "evidence")


def test_broken_baseline_can_be_replaced_by_update(tmp_path: Path) -> None:
    baseline = tmp_path / "baseline.png"
    baseline.write_bytes(b"")
    actual = _image((10, 20, 30, 255))

    assert compare_images(actual, baseline, tmp_path / "evidence", update=True).passed
    assert compare_images(actual, baseline, tmp_path / "evidence").status == ComparisonStatus.MATCHED


def test_broken_baseline_survives_round_trip_from_worker(tmp_path: Path) -> None:
    baseline = tmp_path / "baseline.png"
    baseline.write_bytes(b"")
    comparison = compare_images(_image((10, 20, 30, 255)), baseline, tmp_path / "evidence")

    assert ImageComparison.from_dict(json.loads(json.dumps(comparison.to_dict()))) == comparison
