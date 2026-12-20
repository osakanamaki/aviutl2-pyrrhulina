import warnings
from collections.abc import Mapping, Sequence
from pathlib import Path

import pytest

from aviutl2_pyrrhulina import (
    AviUtl2Error,
    Effect,
    EffectItem,
    EvidenceRecord,
    PreparedRender,
    Project,
    RenderResult,
    TimelineObject,
    prepare_render,
    pytest_plugin,
    render_prepared,
)
from aviutl2_pyrrhulina import prepare as prepare_module
from aviutl2_pyrrhulina.environment import Environment
from aviutl2_pyrrhulina.project import PREVIEW_CAPTURE_EFFECT
from aviutl2_pyrrhulina.runner import MAX_PATH_LENGTH
from aviutl2_pyrrhulina.script import parse_script, read_script_file

# 項目名の確かめに使うスクリプト。
SIZE_SCRIPT = parse_script("my-effect", Path("my-effect.obj2"), 1, ["--track@size:サイズ,0,100,50"])
# 読み方の分からない設定行があるので、項目名の確かめを省くスクリプト。
TODO_SCRIPT = parse_script(
    "todo", Path("todo.obj2"), 1, ["--track@size:サイズ,0,100,50", "--TODO: あとで直す"]
)


def _environment(tmp_path: Path) -> Environment:
    # 起動しないので、AviUtl2 は要らない。
    return Environment(tmp_path / "no-such-app", scripts=(SIZE_SCRIPT, TODO_SCRIPT))


def _project(*effects: Effect) -> Project:
    return Project(320, 240, [TimelineObject(0, 0, 9, [*effects, Effect("標準描画")])])


def test_project_is_written_into_work_dir(tmp_path: Path) -> None:
    project = _project(Effect("my-effect", {"サイズ": "10"}))
    work_dir = tmp_path / "work"

    prepared = prepare_render(_environment(tmp_path), project, [0, 9], work_dir)

    assert prepared == PreparedRender(
        project, work_dir / "project.aup2", [0, 9], work_dir, None, ("my-effect", "標準描画")
    )
    assert prepared.project_path.read_text(encoding="utf-8") == project.to_text()


def test_effects_are_not_checked_after_rendering_when_check_params_is_off(tmp_path: Path) -> None:
    prepared = prepare_render(_environment(tmp_path), _project(), [0], tmp_path / "work", check_params=False)

    assert prepared.checked_effects == ()


def test_unknown_param_is_an_error_before_writing(tmp_path: Path) -> None:
    project = _project(Effect("my-effect", {"サイス": "10"}))
    work_dir = tmp_path / "work"

    with pytest.raises(ValueError, match="サイス"):
        prepare_render(_environment(tmp_path), project, [0], work_dir)

    assert not work_dir.exists()


def test_unknown_param_is_allowed_without_check(tmp_path: Path) -> None:
    project = _project(Effect("my-effect", {"サイス": "10"}), Effect("todo", {"サイス": "10"}))

    with warnings.catch_warnings():
        # 確かめを省くので、確かめを省いた効果の警告も出さない。
        warnings.simplefilter("error")
        prepared = prepare_render(_environment(tmp_path), project, [0], tmp_path / "work", check_params=False)

    assert prepared.project_path.exists()


def test_skipped_check_warning_points_at_the_caller(tmp_path: Path) -> None:
    project = _project(Effect("todo", {"サイズ ": "1"}))

    with pytest.warns(UserWarning, match="--TODO: あとで直す") as record:
        prepare_render(_environment(tmp_path), project, [0], tmp_path / "work")

    assert [Path(warning.filename) for warning in record] == [Path(__file__)]


def test_too_long_work_dir_is_an_error_before_creating_it(tmp_path: Path) -> None:
    work_dir = tmp_path / ("d" * (MAX_PATH_LENGTH - len(str(tmp_path))))

    with pytest.raises(AviUtl2Error, match="Windows の上限"):
        prepare_render(_environment(tmp_path), _project(), [0], work_dir)

    assert not work_dir.exists()


def test_selected_adds_preview_capture_to_written_project(tmp_path: Path) -> None:
    project = _project()
    selected = project.objects[0]

    prepared = prepare_render(_environment(tmp_path), project, [0], tmp_path / "work", selected=selected)

    # 書き出すのは、受け取り用のオブジェクトを足したプロジェクト。
    assert len(prepared.project.objects) == len(project.objects) + 2
    assert prepared.preview is not None
    assert prepared.preview.selected_layer == selected.layer
    assert PREVIEW_CAPTURE_EFFECT in prepared.project_path.read_text(encoding="utf-8")


def test_render_prepared_passes_everything_to_runner(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    calls = []
    expected = RenderResult({}, "")

    def fake_render(*args: object) -> RenderResult:
        calls.append(args)
        return expected

    monkeypatch.setattr(prepare_module, "render", fake_render)
    environment = _environment(tmp_path)
    project = _project()
    prepared = prepare_render(environment, project, [3], tmp_path / "work", selected=project.objects[0])

    result = render_prepared(
        environment, prepared, timeout=5, allow_log_errors=True, ignore_log_errors=["x"], show_window=True
    )

    assert result is expected
    assert calls == [
        (
            environment,
            prepared.project_path,
            [3],
            prepared.work_dir,
            5,
            True,
            ["x"],
            prepared.preview,
            True,
            prepared.checked_effects,
        )
    ]


def _render_returning_items(items: Mapping[str, Sequence[EffectItem]]) -> object:
    """AviUtl2 が items の設定項目を認識した、とする runner.render の代わり。"""

    def fake_render(*args: object) -> RenderResult:
        return RenderResult({}, "", effect_items={name: tuple(found) for name, found in items.items()})

    return fake_render


def test_param_unknown_to_aviutl2_is_reported_after_rendering(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # 本体の効果は起動する前には確かめないが、描いた後に AviUtl2 が認識した項目で確かめる。
    items = {"標準描画": (EffectItem("X", "number"), EffectItem("透明度", "number"))}
    monkeypatch.setattr(prepare_module, "render", _render_returning_items(items))
    environment = _environment(tmp_path)
    project = Project(320, 240, [TimelineObject(0, 0, 9, [Effect("標準描画", {"透明率": "50"})])])
    prepared = prepare_render(environment, project, [0], tmp_path / "work")

    with pytest.raises(ValueError, match="AviUtl2 が認識した項目「透明率」はありません") as error:
        render_prepared(environment, prepared)

    assert "あるのは: X、透明度" in str(error.value)


def test_known_params_pass_the_check_after_rendering(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    items = {"標準描画": (EffectItem("透明度", "number"),)}
    monkeypatch.setattr(prepare_module, "render", _render_returning_items(items))
    environment = _environment(tmp_path)
    project = Project(320, 240, [TimelineObject(0, 0, 9, [Effect("標準描画", {"透明度": "50"})])])

    render_prepared(environment, prepare_render(environment, project, [0], tmp_path / "work"))


def test_fixture_passes_show_window_option_to_runner(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    # --aviutl2-show-window は、fixture の show_window として runner.render まで届く。
    shown = []

    def fake_render(*args: object) -> RenderResult:
        # 引数の並びは runner.render と同じ（show_window は 9 番目）。
        shown.append(args[8])
        return RenderResult({}, "")

    monkeypatch.setattr(prepare_module, "render", fake_render)
    evidence_dir = tmp_path / "evidence"
    for show_window in (False, True):
        aviutl2 = pytest_plugin.AviUtl2(
            _environment(tmp_path),
            evidence_dir,
            False,
            EvidenceRecord("test", evidence_dir),
            tmp_path / "snapshot",
            show_window=show_window,
        )
        aviutl2.render(_project(), [0])

    assert shown == [False, True]


def test_fixture_warning_points_at_the_test(tmp_path: Path) -> None:
    # pytest の fixture から描いたときも、警告は利用者のテストの行を指す。
    evidence_dir = tmp_path / "evidence"
    aviutl2 = pytest_plugin.AviUtl2(
        _environment(tmp_path),
        evidence_dir,
        False,
        EvidenceRecord("test", evidence_dir),
        tmp_path / "snapshot",
    )
    project = _project(Effect("todo", {"サイズ ": "1"}))

    # 警告の後は、存在しない aviutl2.exe を起動しようとして失敗する。
    with (
        pytest.warns(UserWarning, match="--TODO: あとで直す") as record,
        pytest.raises(AviUtl2Error, match="AviUtl2 を起動できません"),
    ):
        aviutl2.render(project, [0])

    assert [Path(warning.filename) for warning in record] == [Path(__file__)]


def test_fixture_keeps_previous_evidence_when_preparation_fails(tmp_path: Path) -> None:
    evidence_dir = tmp_path / "evidence"
    record = EvidenceRecord("test", evidence_dir, frames={0: evidence_dir / "frame_00000.png"})
    aviutl2 = pytest_plugin.AviUtl2(
        _environment(tmp_path), evidence_dir, False, record, tmp_path / "snapshot"
    )

    with pytest.raises(ValueError, match="サイス"):
        aviutl2.render(_project(Effect("my-effect", {"サイス": "10"})), [0])

    # 描画を始める前に止まったので、前の描画結果を一覧に残す。
    assert record.frames == {0: evidence_dir / "frame_00000.png"}


@pytest.mark.parametrize(
    ("frames", "message"),
    [
        ([], "1 つ以上"),
        ([-1], r"範囲（0〜9）の外.*\[-1\]"),
        ([3, 10], r"範囲（0〜9）の外.*\[10\]"),
        ([0, 3, 0], r"重ねて指定されています: \[0\]"),
    ],
    ids=["empty", "negative", "after_end", "duplicated"],
)
def test_unusable_frames_are_rejected_before_writing(tmp_path: Path, frames: list[int], message: str) -> None:
    # AviUtl2 に渡すと「rendering_scene_video failed」とだけ返るか、画像の数が合わなくなる（#39 の②）。
    with pytest.raises(ValueError, match=message):
        prepare_render(_environment(tmp_path), _project(Effect("my-effect")), frames, tmp_path / "work")

    assert not (tmp_path / "work").exists()


def test_first_and_last_frames_of_project_are_accepted(tmp_path: Path) -> None:
    prepared = prepare_render(
        _environment(tmp_path), _project(Effect("my-effect")), [0, 9], tmp_path / "work"
    )

    assert prepared.frames == [0, 9]


def test_only_frame_zero_is_accepted_for_project_without_objects(tmp_path: Path) -> None:
    empty = Project(320, 240, [])

    prepare_render(_environment(tmp_path), empty, [0], tmp_path / "work")
    with pytest.raises(ValueError, match="範囲（0〜0）の外"):
        prepare_render(_environment(tmp_path), empty, [1], tmp_path / "work")


def test_scripts_not_in_utf8_are_warned_once_per_file(tmp_path: Path) -> None:
    path = tmp_path / "@multi.anm2"
    path.write_bytes("@a\n--track@x:幅,0,1,0\n@b\n--track@y:高さ,0,1,0\n".encode("cp932"))
    environment = Environment(tmp_path / "app", scripts=tuple(read_script_file(path)))

    with pytest.warns(UserWarning, match="UTF-8 として読めない文字があります") as record:
        pytest_plugin._warn_non_utf8_scripts(environment)

    assert len(record) == 1
