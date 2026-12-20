import pytest

from aviutl2_pyrrhulina import (
    Effect,
    PreviewTarget,
    Project,
    TimelineObject,
    add_preview_capture,
    cases_project,
)
from aviutl2_pyrrhulina.project import PREVIEW_CAPTURE_EFFECT


@pytest.mark.parametrize("character", ["\n", "\r", "\0"])
@pytest.mark.parametrize("place", ["name", "key", "value"])
def test_line_breaks_are_rejected(character: str, place: str) -> None:
    broken = f"a{character}b"
    effects = {
        "name": Effect(broken),
        "key": Effect("図形", {broken: 1}),
        "value": Effect("図形", {"サイズ": broken}),
    }

    with pytest.raises(ValueError, match="使えない文字"):
        Project(64, 64, [TimelineObject(0, 0, 0, [effects[place]])]).to_text()


def test_tab_is_kept_in_value() -> None:
    project = Project(64, 64, [TimelineObject(0, 0, 0, [Effect("テキスト", {"テキスト": "a\tb"})])])

    assert "テキスト=a\tb" in project.to_text().splitlines()


def test_to_text_numbers_objects_and_effects() -> None:
    project = Project(
        320,
        240,
        [
            TimelineObject(0, 0, 9, [Effect("図形", {"サイズ": 100}), Effect("標準描画")]),
            TimelineObject(2, 10, 19, [Effect("テキスト")]),
        ],
    )

    lines = project.to_text().splitlines()

    assert "video.width=320" in lines
    assert lines[lines.index("[0]") :] == [
        "[0]",
        "layer=0",
        "frame=0,9",
        "[0.0]",
        "effect.name=図形",
        "サイズ=100",
        "[0.1]",
        "effect.name=標準描画",
        "[1]",
        "layer=2",
        "frame=10,19",
        "[1.0]",
        "effect.name=テキスト",
    ]


def test_midpoints_are_written_between_start_and_end() -> None:
    project = Project(320, 240, [TimelineObject(0, 0, 20, [Effect("図形")], midpoints=[5, 10])])

    assert "frame=0,5,10,20" in project.to_text().splitlines()


@pytest.mark.parametrize("midpoints", [[0], [20], [10, 5], [5, 5], [25]])
def test_midpoints_out_of_order_are_rejected(midpoints: list[int]) -> None:
    with pytest.raises(ValueError, match="中間点"):
        TimelineObject(0, 0, 20, [Effect("図形")], midpoints=midpoints)


def test_one_frame_object_is_allowed() -> None:
    project = Project(320, 240, [TimelineObject(0, 5, 5, [Effect("図形")])])

    assert "frame=5,5" in project.to_text().splitlines()


def test_end_before_start_is_rejected() -> None:
    with pytest.raises(ValueError, match="開始が終了より後"):
        TimelineObject(0, 6, 5, [Effect("図形")])


def test_midpoint_in_one_frame_object_is_rejected() -> None:
    with pytest.raises(ValueError, match="中間点"):
        TimelineObject(0, 5, 5, [Effect("図形")], midpoints=[5])


def test_preview_capture_is_added_below_every_layer() -> None:
    square = TimelineObject(2, 0, 9, [Effect("square"), Effect("標準描画")])
    text = TimelineObject(0, 5, 20, [Effect("テキスト"), Effect("標準描画")])
    project = Project(320, 240, [square, text])

    captured, target = add_preview_capture(project, square)

    marker, capture = captured.objects[2:]
    assert captured.objects[:2] == [square, text]
    assert (marker.layer, capture.layer) == (3, 4)
    # 同じフレームを続けて描かせるとき、隣のフレームが必ずあるよう、最後より 1 フレーム長くする。
    assert (marker.start, marker.end) == (0, 21)
    assert (capture.start, capture.end) == (0, 21)
    assert [effect.name for effect in capture.effects] == [PREVIEW_CAPTURE_EFFECT]
    assert target == PreviewTarget(selected_layer=2, selected_frame=0, marker_layer=3)


def test_preview_capture_rejects_object_not_in_project() -> None:
    square = TimelineObject(0, 0, 9, [Effect("square"), Effect("標準描画")])
    other = TimelineObject(1, 0, 9, [Effect("square"), Effect("標準描画")])

    with pytest.raises(ValueError, match="project.objects"):
        add_preview_capture(Project(320, 240, [square]), other)


def test_cases_are_placed_one_frame_apart_in_given_order() -> None:
    project = cases_project({"b": [Effect("図形")], "a": [Effect("テキスト")]}, 320, 240)

    assert [(o.layer, o.start, o.end) for o in project.objects] == [(0, 0, 0), (0, 1, 1)]
    assert [o.effects[0].name for o in project.objects] == ["図形", "テキスト"]
    assert (project.width, project.height) == (320, 240)


def test_empty_cases_are_an_error() -> None:
    with pytest.raises(ValueError, match="空"):
        cases_project({}, 320, 240)


@pytest.mark.parametrize(("width", "height"), [(0, 240), (320, 0), (-1, 240)])
def test_size_must_be_at_least_one(width: int, height: int) -> None:
    # 0 にすると、AviUtl2 は結果を書かずに終了し、原因が分からない（#39 の②）。
    with pytest.raises(ValueError, match="1 以上"):
        Project(width, height, [])


def test_one_pixel_project_is_allowed() -> None:
    assert "video.width=1" in Project(1, 1, []).to_text()
