"""描画結果を基準画像と比べる。"""

from collections.abc import Mapping
from dataclasses import dataclass
from enum import Enum
from pathlib import Path
from typing import Any

from PIL import Image, ImageChops
from PIL.PngImagePlugin import PngInfo

# 基準画像の PNG に、作ったときの AviUtl2 の版を記録するテキスト情報（tEXt）のキー。
# 別のファイルにしないのは、基準画像ごとに版が分かり、並列に更新しても書き合わないようにするため。
BASELINE_VERSION_KEY = "aviutl2-version"

# 基準画像が壊れているときに Pillow が出す例外。
# 空・画像でない・途中で切れた・チェックサムが合わない・大きすぎる（展開爆弾の疑い）。
_UNREADABLE_IMAGE_ERRORS = (OSError, SyntaxError, ValueError, Image.DecompressionBombError)


class ComparisonStatus(Enum):
    MATCHED = "一致"
    MISMATCHED = "不一致"
    MISSING_BASELINE = "基準画像なし"
    BROKEN_BASELINE = "基準画像を読めない"
    SIZE_MISMATCH = "サイズ違い"
    UPDATED = "基準画像を更新"


@dataclass(frozen=True)
class ImageComparison:
    """基準画像と比べた結果。証跡の一覧（index.html）にもこの内容を載せる。"""

    status: ComparisonStatus
    baseline_path: Path
    # 今回の画像。基準画像を更新したときは、基準画像そのものになる。
    actual_path: Path
    # 差分画像。大きさが同じ基準画像と比べたときだけ作る。
    diff_path: Path | None = None
    # 各画素・各チャンネルの差のうち最大のもの。比べられなかったときは None。
    max_difference: int | None = None
    tolerance: int = 0
    # 基準画像を作ったときの AviUtl2 の版（基準画像の PNG に記録したもの）。記録が無ければ None。
    baseline_version: str | None = None
    # 今回の画像を描いた AviUtl2 の版。分からなければ None。
    actual_version: str | None = None
    # 基準画像を読めなかった理由（BROKEN_BASELINE のときだけ）。
    read_error: str | None = None

    @property
    def passed(self) -> bool:
        return self.status in (ComparisonStatus.MATCHED, ComparisonStatus.UPDATED)

    @property
    def version_changed(self) -> bool:
        """基準画像を作ったときと今回とで、AviUtl2 の版が違うか（どちらかが分からなければ False）。"""
        if self.baseline_version is None or self.actual_version is None:
            return False
        return self.baseline_version != self.actual_version

    def version_note(self) -> str:
        """版が違うときの説明。一致しない原因が、スクリプトではなく本体の更新かもしれないことを知らせる。"""
        return (
            f"基準画像は AviUtl2 {self.baseline_version} で作成、今は {self.actual_version} です"
            "（本体の更新で描画が変わった可能性があります）"
        )

    def describe(self) -> str:
        if self.status == ComparisonStatus.MISSING_BASELINE:
            return f"基準画像がありません: {self.baseline_path}\n今回の画像: {self.actual_path}"
        if self.status == ComparisonStatus.BROKEN_BASELINE:
            return (
                f"基準画像を画像として読めません（壊れているか、PNG ではありません）: {self.baseline_path}\n"
                f"理由: {self.read_error}\n今回の画像: {self.actual_path}\n"
                "今回の画像が正しければ、基準画像を更新して作り直してください"
            )
        if self.status == ComparisonStatus.SIZE_MISMATCH:
            text = f"画像サイズが基準画像と違います: {self.baseline_path}\n今回の画像: {self.actual_path}"
        elif self.status == ComparisonStatus.MISMATCHED:
            text = (
                f"基準画像と一致しません（最大差 {self.max_difference} > 許容 {self.tolerance}）: "
                f"{self.baseline_path}\n今回の画像: {self.actual_path}\n差分: {self.diff_path}"
            )
        else:
            return f"{self.status.value}: {self.baseline_path}"
        if self.version_changed:
            text += "\n" + self.version_note()
        return text

    def to_dict(self) -> dict[str, object]:
        """並列実行のワーカーからコントローラーへ渡すための、JSON にできる形。"""
        return {
            "status": self.status.name,
            "baseline_path": str(self.baseline_path),
            "actual_path": str(self.actual_path),
            "diff_path": None if self.diff_path is None else str(self.diff_path),
            "max_difference": self.max_difference,
            "tolerance": self.tolerance,
            "baseline_version": self.baseline_version,
            "actual_version": self.actual_version,
            "read_error": self.read_error,
        }

    @classmethod
    def from_dict(cls, data: Mapping[str, Any]) -> "ImageComparison":
        diff_path = data["diff_path"]
        return cls(
            ComparisonStatus[data["status"]],
            Path(data["baseline_path"]),
            Path(data["actual_path"]),
            None if diff_path is None else Path(diff_path),
            data["max_difference"],
            data["tolerance"],
            data["baseline_version"],
            data["actual_version"],
            data.get("read_error"),
        )


class ImageMismatch(AssertionError):
    def __init__(self, message: str, comparisons: list[ImageComparison] | None = None) -> None:
        super().__init__(message)
        self.comparisons = comparisons or []


def compare_images(
    actual: Image.Image,
    baseline_path: Path,
    evidence_dir: Path,
    *,
    tolerance: int = 0,
    update: bool = False,
    app_version: str | None = None,
) -> ImageComparison:
    """actual を基準画像と比べた結果を返す。一致しなくても例外にはしない。

    tolerance は、各画素・各チャンネルで許す差の最大値（0〜255）。
    完全に透明な画素は、色が違っていても同じとみなす。
    今回の画像と差分画像は、一致したときも evidence_dir に残す（目で確かめられるようにするため）。
    基準画像を書き換えるのは update=True のときだけ（人が見て承認した後に使う）。
    app_version は actual を描いた AviUtl2 の版。基準画像を書くときは PNG に記録し、
    一致しないときは、記録した版と違えばそのことを説明に加える。
    """
    if update:
        baseline_path.parent.mkdir(parents=True, exist_ok=True)
        actual.save(baseline_path, pnginfo=_version_info(app_version))
        return ImageComparison(
            ComparisonStatus.UPDATED,
            baseline_path,
            baseline_path,
            tolerance=tolerance,
            baseline_version=app_version,
            actual_version=app_version,
        )

    evidence_dir.mkdir(parents=True, exist_ok=True)
    actual_path = evidence_dir / f"{baseline_path.stem}.actual.png"
    actual.save(actual_path)
    if not baseline_path.exists():
        return ImageComparison(
            ComparisonStatus.MISSING_BASELINE,
            baseline_path,
            actual_path,
            tolerance=tolerance,
            actual_version=app_version,
        )

    try:
        with Image.open(baseline_path) as baseline_file:
            baseline_version = read_baseline_version(baseline_file)
            # convert で画素を読むので、途中で切れたファイルはここで分かる。
            baseline = baseline_file.convert("RGBA")
    except _UNREADABLE_IMAGE_ERRORS as error:
        return ImageComparison(
            ComparisonStatus.BROKEN_BASELINE,
            baseline_path,
            actual_path,
            tolerance=tolerance,
            actual_version=app_version,
            read_error=f"{type(error).__name__}: {error}",
        )
    if baseline.size != actual.size:
        return ImageComparison(
            ComparisonStatus.SIZE_MISMATCH,
            baseline_path,
            actual_path,
            tolerance=tolerance,
            baseline_version=baseline_version,
            actual_version=app_version,
        )

    # チャンネルごとの差のうち最大のものを、画素ごとに 1 つの値にまとめる。
    bands = ImageChops.difference(_clear_invisible(actual), _clear_invisible(baseline)).split()
    difference = bands[0]
    for band in bands[1:]:
        difference = ImageChops.lighter(difference, band)
    max_difference = max(value for value, count in enumerate(difference.histogram()) if count)

    diff_path = evidence_dir / f"{baseline_path.stem}.diff.png"
    # 許容を超えた画素を白、それ以外を黒にする。差が小さくても見えるようにするため。
    difference.point(lambda value: 255 if value > tolerance else 0).save(diff_path)
    status = ComparisonStatus.MISMATCHED if max_difference > tolerance else ComparisonStatus.MATCHED
    return ImageComparison(
        status,
        baseline_path,
        actual_path,
        diff_path,
        max_difference,
        tolerance,
        baseline_version,
        app_version,
    )


def assert_images_match(
    actual: Image.Image,
    baseline_path: Path,
    evidence_dir: Path,
    *,
    tolerance: int = 0,
    update: bool = False,
    app_version: str | None = None,
) -> ImageComparison:
    """actual が基準画像と一致することを確かめる。比べ方は compare_images と同じ。

    基準画像が無いとき、または一致しないときは ImageMismatch で失敗する。
    """
    comparison = compare_images(
        actual, baseline_path, evidence_dir, tolerance=tolerance, update=update, app_version=app_version
    )
    if not comparison.passed:
        raise ImageMismatch(comparison.describe(), [comparison])
    return comparison


def read_baseline_version(image: Image.Image) -> str | None:
    """基準画像の PNG に記録した、AviUtl2 の版。記録が無ければ None。"""
    value = image.info.get(BASELINE_VERSION_KEY)
    return value if isinstance(value, str) else None


def _version_info(app_version: str | None) -> PngInfo | None:
    """基準画像の PNG に書く、AviUtl2 の版のテキスト情報（tEXt）。"""
    if app_version is None:
        return None
    info = PngInfo()
    info.add_text(BASELINE_VERSION_KEY, app_version)
    return info


def _clear_invisible(image: Image.Image) -> Image.Image:
    """完全に透明な画素の色を 0 にそろえる。見えない色の違いで失敗させないため。"""
    image = image.convert("RGBA")
    visible = image.getchannel("A").point(lambda alpha: 255 if alpha else 0)
    return Image.composite(image, Image.new("RGBA", image.size), visible)
