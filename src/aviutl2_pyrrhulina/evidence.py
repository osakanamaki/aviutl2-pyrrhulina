"""テストごとの証跡を記録し、まとめて目で確かめるための一覧（index.html）を作る。

一覧は 1 つの HTML ファイルで完結させる（外部の CSS・JavaScript・フォントは読み込まない）。
画像はコピーせず、index.html からの相対パスで参照する。
"""

import html
import os
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from datetime import datetime
from fractions import Fraction
from pathlib import Path
from typing import Any
from urllib.parse import quote

from PIL import Image

from aviutl2_pyrrhulina.compare import ComparisonStatus, ImageComparison
from aviutl2_pyrrhulina.thumbnail import save_animation, shrink

# 一覧で動きを見るためのアニメーションの大きさ（長い辺）。描画結果が大きくても一覧を軽く保つため。
ANIMATION_MAX_SIZE = 320
# 1 フレームの表示時間の範囲。フレームの間隔が空いていても、止まって見えたり速すぎたりしないようにする。
_MIN_FRAME_MS = 20
_MAX_FRAME_MS = 1000


def write_frames_animation(images: Mapping[int, Image.Image], project_fps: Fraction, path: Path) -> Path:
    """描画したフレームを、フレーム番号の間隔どおりの時間で再生するアニメーション WebP にする。

    例えば 0, 5, 10 フレームを描画したときは、5 フレーム分ずつ表示する。
    最後のフレームは、その前のフレームと同じ時間だけ表示する。
    """
    frames = sorted(images)
    if len(frames) < 2:
        raise ValueError("アニメーションには 2 フレーム以上が必要です")
    frame_ms = 1000 / project_fps
    durations = [(after - before) * frame_ms for before, after in zip(frames, frames[1:], strict=False)]
    durations.append(durations[-1])
    clamped = [round(min(max(duration, _MIN_FRAME_MS), _MAX_FRAME_MS)) for duration in durations]
    return save_animation([shrink(images[frame], ANIMATION_MAX_SIZE) for frame in frames], path, clamped)


@dataclass
class EvidenceRecord:
    """1 つのテストで残した証跡。"""

    test_id: str
    evidence_dir: Path
    # pytest の結果（"passed" / "failed" / "skipped"）。テストが終わってから入る。
    outcome: str = ""
    # 失敗したときの pytest の説明。
    failure_text: str = ""
    # 最後に描画したフレーム番号と、その PNG。
    frames: dict[int, Path] = field(default_factory=dict)
    # 最後に描画したフレームを動きとして見るためのアニメーション（2 フレーム以上のとき）。
    animation_path: Path | None = None
    comparisons: list[ImageComparison] = field(default_factory=list)
    # フレームごとの描画時間（ミリ秒）。AviUtl2 のログから読む。
    render_ms: dict[int, float] = field(default_factory=dict)
    # render_cases で描いたときの、フレームごとのケース id。
    frame_labels: dict[int, str] = field(default_factory=dict)
    # 最後に描画した AviUtl2 の版（例: "2.1.20 (2012000)"）。ログから読めなければ None。
    app_version: str | None = None

    def to_dict(self) -> dict[str, Any]:
        """並列実行のワーカーからコントローラーへ渡すための、JSON にできる形。

        フレーム番号は JSON のキーにすると文字列になるので、[番号, 値] の組の並びにする。
        """
        return {
            "test_id": self.test_id,
            "evidence_dir": str(self.evidence_dir),
            "outcome": self.outcome,
            "failure_text": self.failure_text,
            "frames": [[frame, str(path)] for frame, path in self.frames.items()],
            "animation_path": None if self.animation_path is None else str(self.animation_path),
            "comparisons": [comparison.to_dict() for comparison in self.comparisons],
            "render_ms": [[frame, ms] for frame, ms in self.render_ms.items()],
            "frame_labels": [[frame, label] for frame, label in self.frame_labels.items()],
            "app_version": self.app_version,
        }

    @classmethod
    def from_dict(cls, data: Mapping[str, Any]) -> "EvidenceRecord":
        animation_path = data["animation_path"]
        return cls(
            test_id=data["test_id"],
            evidence_dir=Path(data["evidence_dir"]),
            outcome=data["outcome"],
            failure_text=data["failure_text"],
            frames={frame: Path(path) for frame, path in data["frames"]},
            animation_path=None if animation_path is None else Path(animation_path),
            comparisons=[ImageComparison.from_dict(comparison) for comparison in data["comparisons"]],
            render_ms={frame: ms for frame, ms in data["render_ms"]},
            frame_labels={frame: label for frame, label in data["frame_labels"]},
            app_version=data["app_version"],
        )

    @property
    def project_path(self) -> Path:
        return self.evidence_dir / "project.aup2"

    @property
    def log_path(self) -> Path:
        return self.evidence_dir / "aviutl2.log"


_OUTCOME_LABELS = {"failed": "失敗", "passed": "成功", "skipped": "スキップ"}

# 失敗したテストを先頭に出す。
_OUTCOME_ORDER = {"failed": 0, "": 1, "skipped": 2, "passed": 3}

_STYLE = """
body { font-family: sans-serif; margin: 16px; color: #222; background: #fff; }
h1 { font-size: 1.4em; }
section { border: 1px solid #ccc; border-radius: 6px; padding: 8px 12px; margin: 12px 0; }
section.failed { border-color: #c33; }
h2 { font-size: 1.05em; margin: 4px 0; word-break: break-all; }
.outcome { display: inline-block; padding: 0 8px; border-radius: 4px; color: #fff; margin-right: 8px; }
.outcome.failed { background: #c33; }
.outcome.passed { background: #393; }
.outcome.skipped, .outcome.unknown { background: #888; }
pre { background: #f6f6f6; padding: 8px; overflow-x: auto; white-space: pre-wrap; }
.row { display: flex; flex-wrap: wrap; gap: 12px; align-items: flex-start; }
figure { margin: 0; }
figcaption { font-size: 0.85em; color: #555; word-break: break-all; }
img { max-width: 100%; border: 1px solid #ccc; }
/* 透明な部分が分かるよう、背景を市松模様にする。 */
img.checker {
  background-color: #fff;
  background-image:
    linear-gradient(45deg, #ddd 25%, transparent 25%, transparent 75%, #ddd 75%),
    linear-gradient(45deg, #ddd 25%, transparent 25%, transparent 75%, #ddd 75%);
  background-size: 16px 16px;
  background-position: 0 0, 8px 8px;
}
.comparison { border-top: 1px dashed #ccc; padding-top: 6px; margin-top: 6px; }
.status-ng { color: #c33; font-weight: bold; }
.status-ok { color: #393; font-weight: bold; }
section.not-run { color: #666; }
"""


def write_report(path: Path, records: Sequence[EvidenceRecord], not_run_dirs: Sequence[Path] = ()) -> Path:
    """records の一覧を path（index.html）に書く。

    not_run_dirs は、前回までの証跡のうち今回は実行しなかったテストのフォルダ。一覧の終わりに名前だけ載せる。
    """
    path.parent.mkdir(parents=True, exist_ok=True)
    ordered = sorted(records, key=lambda record: (_OUTCOME_ORDER.get(record.outcome, 1), record.test_id))
    failed_count = sum(1 for record in records if record.outcome == "failed")
    sections = [_record_html(record, path.parent) for record in ordered]
    if not_run_dirs:
        sections.append(_not_run_html(not_run_dirs, path.parent))
    document = "\n".join(
        [
            "<!doctype html>",
            '<html lang="ja">',
            "<head>",
            '<meta charset="utf-8">',
            '<meta name="viewport" content="width=device-width, initial-scale=1">',
            "<title>ピルリナの証跡</title>",
            f"<style>{_STYLE}</style>",
            "</head>",
            "<body>",
            "<h1>ピルリナの証跡</h1>",
            f"<p>テスト {len(records)} 件（失敗 {failed_count} 件）。",
            "今回実行したテストだけを載せています。</p>",
            *sections,
            "</body>",
            "</html>",
        ]
    )
    path.write_text(document + "\n", encoding="utf-8")
    return path


def _record_html(record: EvidenceRecord, base_dir: Path) -> str:
    outcome_class = record.outcome if record.outcome in _OUTCOME_LABELS else "unknown"
    outcome_label = _OUTCOME_LABELS.get(record.outcome, "不明")
    parts = [
        f'<section class="{outcome_class}">',
        f'<h2><span class="outcome {outcome_class}">{outcome_label}</span>{_text(record.test_id)}</h2>',
    ]

    links = [
        _link(file_path, file_path.name, base_dir)
        for file_path in (record.project_path, record.log_path)
        if file_path.exists()
    ]
    if record.app_version is not None:
        links.append(_text(f"AviUtl2 {record.app_version}"))
    if links:
        parts.append(f"<p>{' / '.join(links)}</p>")
    if record.failure_text:
        parts.append(f"<pre>{_text(record.failure_text)}</pre>")

    if record.frames:
        parts.append("<h3>描画したフレーム</h3>")
        figures = [
            _figure(image_path, _frame_caption(record, frame), base_dir)
            for frame, image_path in record.frames.items()
        ]
        if record.animation_path is not None and record.animation_path.exists():
            figures.append(_figure(record.animation_path, "アニメーション", base_dir))
        parts.append(f'<div class="row">{"".join(figures)}</div>')

    if record.comparisons:
        parts.append("<h3>基準画像との比較</h3>")
        parts += [_comparison_html(comparison, base_dir) for comparison in record.comparisons]

    parts.append("</section>")
    return "\n".join(parts)


def _frame_caption(record: EvidenceRecord, frame: int) -> str:
    """例: 「フレーム 3（negative） 3.26 ms」"""
    caption = f"フレーム {frame}"
    if frame in record.frame_labels:
        caption += f"（{record.frame_labels[frame]}）"
    if frame in record.render_ms:
        caption += f" {record.render_ms[frame]:.2f} ms"
    return caption


def _not_run_html(not_run_dirs: Sequence[Path], base_dir: Path) -> str:
    items = []
    for folder in sorted(not_run_dirs, key=lambda folder: folder.name):
        updated = datetime.fromtimestamp(folder.stat().st_mtime).strftime("%Y-%m-%d %H:%M")
        items.append(f"<li>{_link(folder, folder.name, base_dir)}（{updated}）</li>")
    return "\n".join(
        [
            '<section class="not-run">',
            "<h2>今回は実行していないテストの証跡</h2>",
            "<p>前回までの結果です。今回の結果と取り違えないよう注意してください。"
            "絞り込まずに全テストを実行すると消えます。</p>",
            f"<ul>{''.join(items)}</ul>",
            "</section>",
        ]
    )


def _comparison_html(comparison: ImageComparison, base_dir: Path) -> str:
    status_class = "status-ok" if comparison.passed else "status-ng"
    summary = f'<span class="{status_class}">{_text(comparison.status.value)}</span>'
    if comparison.max_difference is not None:
        summary += f"（最大差 {comparison.max_difference} / 許容 {comparison.tolerance}）"
    version_note = ""
    if not comparison.passed and comparison.version_changed:
        version_note = f'<p class="status-ng">{_text(comparison.version_note())}</p>'
    if comparison.read_error is not None:
        version_note += f'<p class="status-ng">{_text(comparison.read_error)}</p>'
    figures = []
    # 読めない基準画像は、ブラウザでも表示できないので載せない（理由は上の read_error で伝える）。
    if comparison.baseline_path.exists() and comparison.status != ComparisonStatus.BROKEN_BASELINE:
        figures.append(_figure(comparison.baseline_path, "基準画像", base_dir))
    if comparison.actual_path != comparison.baseline_path:
        figures.append(_figure(comparison.actual_path, "今回", base_dir))
    if comparison.diff_path is not None:
        figures.append(_figure(comparison.diff_path, "差分（白が許容を超えた画素）", base_dir))
    return "\n".join(
        [
            '<div class="comparison">',
            f"<p>{summary} {_text(str(comparison.baseline_path))}</p>",
            version_note,
            f'<div class="row">{"".join(figures)}</div>',
            "</div>",
        ]
    )


def _figure(image_path: Path, caption: str, base_dir: Path) -> str:
    url = _url(image_path, base_dir)
    return (
        f'<figure><a href="{url}"><img class="checker" src="{url}" alt="{_text(caption)}" loading="lazy"></a>'
        f"<figcaption>{_text(caption)}</figcaption></figure>"
    )


def _link(file_path: Path, label: str, base_dir: Path) -> str:
    return f'<a href="{_url(file_path, base_dir)}">{_text(label)}</a>'


def _url(file_path: Path, base_dir: Path) -> str:
    """index.html から file_path を参照する URL。"""
    try:
        relative = os.path.relpath(file_path.resolve(), base_dir.resolve())
    except ValueError:
        # ドライブが違うと相対パスにできないので、絶対パスの URL にする。
        return html.escape(file_path.resolve().as_uri())
    return html.escape(quote(Path(relative).as_posix()))


def _text(text: str) -> str:
    return html.escape(text)
