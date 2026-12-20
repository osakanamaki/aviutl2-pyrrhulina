import os
import subprocess
import time
import zipfile
from pathlib import Path

import pytest
from fake_app import Scenario, fake_environment
from PIL import Image, ImageSequence

from aviutl2_pyrrhulina import (
    AviUtl2Error,
    Effect,
    EffectItem,
    InstallStep,
    Package,
    Project,
    TimelineObject,
    add_preview_capture,
    compare_images,
    create_environment,
    make_thumbnail,
    prepare_render,
    render,
    render_prepared,
)
from aviutl2_pyrrhulina.effect_items import ITEM_KINDS
from aviutl2_pyrrhulina.environment import Environment
from aviutl2_pyrrhulina.pytest_plugin import AviUtl2
from aviutl2_pyrrhulina.runner import (
    JOB_ENV_VAR,
    MAX_PATH_LENGTH,
    hidden_window_startupinfo,
    windows_path_length,
)
from aviutl2_pyrrhulina.thumbnail import main as thumbnail_main

BASELINES = Path(__file__).parent / "baselines"


def _project(script: str, params: dict[str, object] | None = None) -> Project:
    return Project(320, 240, [TimelineObject(0, 0, 9, [Effect(script, params or {}), Effect("標準描画")])])


def test_script_draws_with_given_parameter(aviutl2: AviUtl2) -> None:
    result = aviutl2.render(_project("square", {"サイズ": "100.00"}), [0, 9])

    # 100×100 の四角形が中央に描かれる。
    # 色は R・G・B がすべて違う値にしてある。チャンネルの取り違えを見つけるため。
    assert result.images[0].getbbox() == (110, 70, 210, 170)
    assert result.images[0].getpixel((160, 120)) == (0x28, 0x8C, 0xD2, 255)
    assert result.images[0].getpixel((0, 0)) == (0, 0, 0, 0)
    assert result.log_lines("[SCRIPT] [square] size=100")
    aviutl2.assert_matches(result.images[9], BASELINES / "square_100.png")


@pytest.mark.parametrize(("settings", "size"), [("", 34), ("|10,5", 105)])
def test_movement_params_are_passed_in_order(aviutl2: AviUtl2, settings: str, size: int) -> None:
    # movement.tra2 は「十の位 × 10 + 一の位」を返す。「|」の後ろに書いた値が、定義した順に届く。
    result = aviutl2.render(_project("square", {"サイズ": f"0.00,0.00,movement,0{settings}"}), [0])

    assert result.log_lines(f"[SCRIPT] [square] size={size}")


def test_script_error_is_reported(aviutl2: AviUtl2) -> None:
    with pytest.raises(AviUtl2Error, match="script exception"):
        aviutl2.render(_project("broken"), [0])


def test_misspelled_param_is_reported_before_launch(aviutl2: AviUtl2) -> None:
    with pytest.raises(ValueError, match="効果 square に項目「大きさ」はありません。あるのは: サイズ"):
        aviutl2.render(_project("square", {"大きさ": "100.00"}), [0])

    # 起動していないので、プロジェクトもログも残らない。
    assert not (aviutl2.evidence_dir / "aviutl2.log").exists()


def test_param_check_can_be_turned_off(aviutl2: AviUtl2) -> None:
    # AviUtl2 は知らない項目を無視して、既定値（50）で描く。
    result = aviutl2.render(_project("square", {"大きさ": "100.00"}), [0], check_params=False)

    assert result.log_lines("[SCRIPT] [square] size=50")


def test_setting_items_recognized_by_aviutl2_are_read(aviutl2: AviUtl2) -> None:
    result = aviutl2.render(_project("square", {"サイズ": "100.00"}), [0])

    assert result.effect_items["square"] == (EffectItem("サイズ", "number"),)
    # 本体の効果の項目も読める。
    assert EffectItem("透明度", "number") in result.effect_items["標準描画"]


def test_misspelled_param_of_builtin_effect_is_reported_after_rendering(aviutl2: AviUtl2) -> None:
    # 本体の効果は起動する前には確かめられないが、描いた後に AviUtl2 が認識した項目で確かめる。
    project = Project(
        320, 240, [TimelineObject(0, 0, 9, [Effect("square"), Effect("標準描画", {"透明率": "50"})])]
    )

    with pytest.raises(ValueError, match="効果 標準描画 に、AviUtl2 が認識した項目「透明率」はありません"):
        aviutl2.render(project, [0])


def test_unknown_effect_name_is_reported(aviutl2: AviUtl2) -> None:
    with pytest.raises(AviUtl2Error, match="effect not found"):
        aviutl2.render(_project("squar"), [0])


def test_frame_out_of_range_is_rejected_before_launching(aviutl2: AviUtl2) -> None:
    with pytest.raises(ValueError, match="範囲（0〜9）の外"):
        aviutl2.render(_project("square"), [1000])


def test_frame_out_of_range_is_reported_by_plugin(aviutl2_environment: Environment, tmp_path: Path) -> None:
    # 確かめを通さずに渡したときの、AviUtl2 側の振る舞い。check_frames で先に止める理由。
    project_path = tmp_path / "project.aup2"
    _project("square").write(project_path)

    with pytest.raises(AviUtl2Error, match="rendering_scene_video failed"):
        render(aviutl2_environment, project_path, [1000], tmp_path / "work")


def test_endless_script_reports_the_step_that_timed_out(aviutl2: AviUtl2) -> None:
    with pytest.raises(AviUtl2Error) as error:
        aviutl2.render(_project("endless"), [0, 1], timeout=6)

    assert "render\t0\t" in str(error.value) and "rendering timeout" in str(error.value)
    assert "skipped because the time limit was reached" in str(error.value)


def test_track_value_follows_midpoints(aviutl2: AviUtl2) -> None:
    square = Effect("square", {"サイズ": "20.00,100.00,60.00,直線移動,0"})
    project = Project(320, 240, [TimelineObject(0, 0, 20, [square, Effect("標準描画")], midpoints=[10])])

    result = aviutl2.render(project, [0, 5, 10, 15, 20])

    # 四角形は画面（320×240）の中央に描かれるので、描画範囲から大きさが分かる。
    expected_sizes = {0: 20, 5: 60, 10: 100, 15: 80, 20: 60}
    for frame, size in expected_sizes.items():
        left, top = 160 - size // 2, 120 - size // 2
        assert result.images[frame].getbbox() == (left, top, left + size, top + size), f"frame {frame}"


def test_known_log_error_can_be_ignored(aviutl2: AviUtl2) -> None:
    with pytest.raises(AviUtl2Error, match="canLoadFile"):
        aviutl2.render(_project("missing_image"), [0])

    aviutl2.render(_project("missing_image"), [0], ignore_log_errors=["ImageService::canLoadFile"])


def test_ignoring_one_error_does_not_hide_others(aviutl2: AviUtl2) -> None:
    with pytest.raises(AviUtl2Error, match="script exception"):
        aviutl2.render(_project("broken"), [0], ignore_log_errors=["ImageService::canLoadFile"])


def test_image_is_not_flipped(aviutl2: AviUtl2) -> None:
    result = aviutl2.render(_project("corner"), [0])

    # 中央（160, 120）から左に 100、上に 80 ずれた、40×40 の四角形。
    assert result.images[0].getbbox() == (40, 20, 80, 60)


def test_one_frame_object_can_be_rendered(aviutl2: AviUtl2) -> None:
    square = TimelineObject(0, 0, 0, [Effect("square", {"サイズ": "100.00"}), Effect("標準描画")])

    result = aviutl2.render(Project(320, 240, [square]), [0])

    assert result.images[0].getbbox() == (110, 70, 210, 170)


# aviutl2 fixture を使わないので、マーカーは自動では付かない。
@pytest.mark.aviutl2
def test_plugin_reports_exception_instead_of_crashing(
    aviutl2_environment: Environment, tmp_path: Path
) -> None:
    # Python 側の render() は正しい命令しか作らないので、ジョブファイルを直接書く。
    project_path = tmp_path / "project.aup2"
    _project("square").write(project_path)
    job_path = tmp_path / "job.txt"
    job_path.write_text(
        f"timeout\t20000\nproject\t{project_path}\nrender\tnot-a-number\t{tmp_path / 'frame.rgba'}\n",
        encoding="utf-8",
    )

    process = subprocess.run(
        [str(aviutl2_environment.exe), str(project_path)],
        cwd=aviutl2_environment.root,
        env={**os.environ, JOB_ENV_VAR: str(job_path)},
        # render() と同じく、ウィンドウを隠して起動する（テストの間にフォーカスを奪わないため）。
        startupinfo=hidden_window_startupinfo(),
        timeout=60,
    )

    results = Path(f"{job_path}.result").read_text(encoding="utf-8").splitlines()
    assert results[:2] == ["ok", "ok"]
    assert results[2].startswith("error\texception: ")
    assert process.returncode == 0


def test_snapshot_compares_every_frame(aviutl2: AviUtl2) -> None:
    square = Effect("square", {"サイズ": "20.00,100.00,直線移動,0"})
    project = Project(320, 240, [TimelineObject(0, 0, 10, [square, Effect("標準描画")])])

    result = aviutl2.render(project, [0, 5, 10])

    aviutl2.assert_snapshot(result)


def test_animation_of_rendered_frames_is_left_as_evidence(aviutl2: AviUtl2) -> None:
    aviutl2.render(_project("square"), [0, 9])

    assert aviutl2.record.animation_path == aviutl2.evidence_dir / "frames.webp"
    assert aviutl2.record.animation_path.exists()


def _growing_square() -> Project:
    square = Effect("square", {"サイズ": "20.00,200.00,直線移動,0"})
    return Project(320, 240, [TimelineObject(0, 0, 29, [square, Effect("標準描画")])])


@pytest.mark.aviutl2
def test_thumbnail_is_made_with_aviutl2(aviutl2_environment: Environment, tmp_path: Path) -> None:
    path = make_thumbnail(aviutl2_environment, _growing_square(), tmp_path / "thumb.webp", seconds=1, fps=15)

    with Image.open(path) as saved:
        assert saved.size == (206, 206)
        # Iterator は同じ画像を読み進めるので、その場で四角形の範囲を取り出す。
        boxes = [frame.convert("RGBA").getbbox() for frame in ImageSequence.Iterator(saved)]
    assert len(boxes) == 15
    # 四角形は 1 フレーム目が小さく、最後が大きい。
    first, last = boxes[0], boxes[-1]
    assert first is not None and last is not None
    assert (first[2] - first[0]) < (last[2] - last[0])


@pytest.mark.aviutl2
def test_thumbnail_command_reads_project_file(
    aviutl2_environment: Environment, tmp_path: Path, pytestconfig: pytest.Config
) -> None:
    project_path = tmp_path / "project.aup2"
    _growing_square().write(project_path)
    output = tmp_path / "thumb.gif"
    scripts = Path(__file__).parent / "scripts"

    exit_code = thumbnail_main(
        [
            str(project_path),
            str(output),
            "--app",
            pytestconfig.getoption("--aviutl2-app"),
            "--script",
            f"pyrrhulina-tests={scripts}",
            "--seconds",
            "0.5",
            "--background",
            "#000000",
            "--work-dir",
            str(tmp_path / "work"),
        ]
    )

    assert exit_code == 0
    with Image.open(output) as saved:
        assert saved.size == (206, 206)
        assert saved.convert("RGBA").getpixel((0, 0)) == (0, 0, 0, 255)


# 種別の名前から、検証用プラグインが書く番号へ。
_KIND_NUMBERS = {kind: number for number, kind in ITEM_KINDS.items()}


def _result_shape(work_dir: Path) -> list[tuple[str, int]]:
    """結果ファイルの各行の、成否と項目の数。値（幅・項目の数など）は比べない。"""
    lines = Path(f"{work_dir / 'job.txt'}.result").read_text(encoding="utf-8").splitlines()
    return [(line.split("\t")[0], len(line.split("\t"))) for line in lines]


@pytest.mark.aviutl2
@pytest.mark.parametrize("preview", [False, True], ids=["output", "preview"])
def test_fake_follows_the_same_contract_as_aviutl2(
    aviutl2_environment: Environment, tmp_path: Path, preview: bool
) -> None:
    # CI で使う AviUtl2 の偽物（tests/fake_aviutl2.py）が、本物と同じ約束で動いているかを確かめる。
    # 同じジョブを本物と偽物に渡し、結果ファイルの形と、Python 側で読み取れるものを比べる。
    project = _project("square", {"サイズ": "100.00"})
    preview_target = None
    if preview:
        project, preview_target = add_preview_capture(project, project.objects[0])
    project_path = tmp_path / "project.aup2"
    project.write(project_path)
    effects = ["square", "標準描画"]
    real = render(
        aviutl2_environment,
        project_path,
        [0, 9],
        tmp_path / "real",
        preview=preview_target,
        effect_items=effects,
    )
    items = {
        name: [(item.name, _KIND_NUMBERS[item.kind]) for item in found]
        for name, found in real.effect_items.items()
    }
    fake_env = fake_environment(tmp_path / "fake-app", Scenario(items=items))

    fake = render(
        fake_env, project_path, [0, 9], tmp_path / "fake", preview=preview_target, effect_items=effects
    )

    assert _result_shape(tmp_path / "fake") == _result_shape(tmp_path / "real")
    assert {frame: image.size for frame, image in fake.images.items()} == {
        frame: image.size for frame, image in real.images.items()
    }
    assert fake.images[0].mode == real.images[0].mode == "RGBA"
    # 版と描画時間は、どちらのログからも読める。
    assert real.app_version is not None and fake.app_version is not None
    assert set(fake.render_ms) == set(real.render_ms) == {0, 9}
    assert fake.effect_items == real.effect_items
    # 検証用プラグインが命令をログに出す形も同じ。
    assert fake.log_lines("[pyrrhulina] render\t") or fake.log_lines("[pyrrhulina] preview\t")
    assert len(fake.log_lines("[pyrrhulina] ")) <= len(real.log_lines("[pyrrhulina] "))


@pytest.mark.aviutl2
def test_dialog_text_is_reported_without_waiting_for_time_limit(
    tmp_path: Path, pytestconfig: pytest.Config
) -> None:
    app_dir = Path(pytestconfig.getoption("--aviutl2-app"))
    # 共有の検証用環境を壊さないよう、別の場所に作る。
    environment = create_environment(tmp_path / "env" / "app", app_dir, {})
    # 信頼済みの登録を消すと、起動時に確認のダイアログが出て止まる。
    (environment.data_dir / "module.ini").write_text("", encoding="utf-8")
    project_path = tmp_path / "project.aup2"
    Project(320, 240, [TimelineObject(0, 0, 9, [Effect("図形"), Effect("標準描画")])]).write(project_path)
    started = time.monotonic()

    with pytest.raises(AviUtl2Error, match="ダイアログを出して止まった") as error:
        render(environment, project_path, [0], tmp_path / "out", timeout=60)

    # どのファイルについてのダイアログかが分かる。
    assert "aviutl2_pyrrhulina.aux2" in str(error.value)
    # 時間切れまで待たずに止めた（時間切れのエラー文が無い）。
    assert "秒以内に終了しなかった" not in str(error.value)
    assert time.monotonic() - started < 30


@pytest.mark.aviutl2
def test_package_is_installed_as_install_steps_say(tmp_path: Path, pytestconfig: pytest.Config) -> None:
    archive = tmp_path / "dist" / "pkg.zip"
    archive.parent.mkdir()
    with zipfile.ZipFile(archive, "w") as zip_file:
        zip_file.write(Path(__file__).parent / "scripts" / "square.obj2", "pkg/pkg-square.obj2")
    steps = [
        {"action": "download"},
        {"action": "extract"},
        {"action": "copy", "from": "{tmp}/pkg", "to": "{scriptsDir}/pkg"},
    ]
    package = Package(archive, [InstallStep.from_dict(step) for step in steps])
    app_dir = Path(pytestconfig.getoption("--aviutl2-app"))
    # 共有の検証用環境を壊さないよう、別の場所に作る。
    environment = create_environment(tmp_path / "env" / "app", app_dir, {}, package=package)
    square = TimelineObject(0, 0, 0, [Effect("pkg-square", {"サイズ": "100.00"}), Effect("標準描画")])
    project_path = tmp_path / "project.aup2"
    Project(320, 240, [square]).write(project_path)

    # 信頼済みとして登録されていないと、確認ダイアログが出て時間切れになる。
    result = render(environment, project_path, [0], tmp_path / "out", timeout=30)

    assert result.images[0].getbbox() == (110, 70, 210, 170)
    assert [file.catalog_path for file in environment.installed_files] == ["{scriptsDir}/pkg/pkg-square.obj2"]


def test_selected_object_is_rendered_as_preview_with_gui(aviutl2: AviUtl2) -> None:
    guide = TimelineObject(0, 0, 9, [Effect("gui"), Effect("標準描画")])
    project = Project(320, 240, [guide])

    preview = aviutl2.render(project, [0, 5], selected=guide)
    output = aviutl2.render(project, [5])

    # 選択したオブジェクトは、プレビューでだけ gui が true（赤）になる。
    # 0 はプロジェクトを開いた直後の表示フレームと同じなので、隣のフレームを挟んで描き直させている。
    assert preview.images[0].getpixel((160, 120)) == (255, 0, 0, 255)
    assert preview.images[5].getpixel((160, 120)) == (255, 0, 0, 255)
    assert output.images[5].getpixel((160, 120)) == (0, 0, 255, 255)
    # 受け取り用の目印は写らない。
    assert preview.images[5].getbbox() == (110, 70, 210, 170)
    assert preview.log_lines("[SCRIPT] [gui] gui=true")


def test_preview_matches_output_including_translucent_pixels(aviutl2: AviUtl2, tmp_path: Path) -> None:
    square = TimelineObject(
        0, 0, 9, [Effect("square", {"サイズ": "100.00"}), Effect("標準描画", {"透明度": "50.00"})]
    )
    corner = TimelineObject(1, 0, 9, [Effect("corner"), Effect("標準描画")])
    project = Project(320, 240, [square, corner])

    preview = aviutl2.render(project, [3], selected=square)
    output = aviutl2.render(project, [3])

    # gui を使わないスクリプトなら、プレビューと出力は同じ画像になる。
    # プレビューは不透明度を掛けた半精度浮動小数から割り戻すので、半透明の部分は丸めの差を許す。
    assert preview.images[3].getpixel((160, 120)) == output.images[3].getpixel((160, 120))
    output_path = tmp_path / "output.png"
    output.images[3].save(output_path)
    comparison = compare_images(preview.images[3], output_path, tmp_path / "comparison", tolerance=1)
    assert comparison.passed, comparison.describe()


def test_one_frame_object_can_be_rendered_as_preview(aviutl2: AviUtl2) -> None:
    # シーンが 1 フレームでも、受け取り用のオブジェクトが 1 フレーム長いので、隣のフレームを挟める。
    guide = TimelineObject(0, 0, 0, [Effect("gui"), Effect("標準描画")])

    result = aviutl2.render(Project(320, 240, [guide]), [0], selected=guide)

    assert result.images[0].getpixel((160, 120)) == (255, 0, 0, 255)


def test_render_time_of_each_frame_is_read_from_log(aviutl2: AviUtl2) -> None:
    result = aviutl2.render(_project("square"), [0, 9])

    assert set(result.render_ms) == {0, 9}
    assert all(ms > 0 for ms in result.render_ms.values())
    assert aviutl2.record.render_ms == result.render_ms


def test_render_time_is_read_for_preview(aviutl2: AviUtl2) -> None:
    project = _project("square")

    result = aviutl2.render(project, [0, 5], selected=project.objects[0])

    assert set(result.render_ms) == {0, 5}


def test_cases_are_rendered_by_one_launch_and_named_by_id(aviutl2: AviUtl2) -> None:
    def square(size: int) -> list[Effect]:
        return [Effect("square", {"サイズ": f"{size}.00"}), Effect("標準描画")]

    result = aviutl2.render_cases({"small": square(20), "large": square(100)}, width=320, height=240)

    assert result.frames == {"small": 0, "large": 1}
    assert result.images["small"].getbbox() == (150, 110, 170, 130)
    assert result.images["large"].getbbox() == (110, 70, 210, 170)
    assert set(result.render_ms) == {"small", "large"}
    assert aviutl2.record.frame_labels == {0: "small", 1: "large"}
    aviutl2.assert_snapshot(result)


_BROKEN_SCRIPT_CONFTEST = """
from pathlib import Path

import pytest


@pytest.fixture(scope="session")
def aviutl2_scripts():
    return {"mine": Path(__file__).parent / "scripts"}
"""

_BROKEN_SCRIPT_TESTS = """
def test_first(aviutl2):
    raise AssertionError("ここまで来ない")


def test_second(aviutl2):
    raise AssertionError("ここまで来ない")
"""


@pytest.mark.aviutl2
def test_script_that_cannot_load_stops_before_rendering(
    pytester: pytest.Pytester, pytestconfig: pytest.Config, monkeypatch: pytest.MonkeyPatch
) -> None:
    app_dir = Path(pytestconfig.getoption("--aviutl2-app"))
    if not (app_dir / "aviutl2.exe").exists():
        pytest.skip(f"AviUtl2 が見つかりません: {app_dir}")
    pytester.makeconftest(_BROKEN_SCRIPT_CONFTEST)
    pytester.makepyfile(test_broken=_BROKEN_SCRIPT_TESTS)
    scripts = pytester.path / "scripts"
    scripts.mkdir()
    (scripts / "broken.obj2").write_text("--track@a:A,0,1,0\nlocal x =\nif\n", encoding="utf-8")

    # 別のプロセスの出力を UTF-8 で読むため（既定は Windows のコードページになる）。
    monkeypatch.setenv("PYTHONIOENCODING", "utf-8")

    # 「--aviutl2-app <フォルダ>」と分けて渡すと、pytest は rootdir を決めるときに値をテストのパスとみなし、
    # rootdir が AviUtl2 のフォルダになってしまう。「=」でつなげて渡す。
    result = pytester.runpytest_subprocess(f"--aviutl2-app={app_dir}", timeout=120)

    # セッションの fixture で止まるので、どのテストも同じ理由でエラーになる（AviUtl2 は起動しない）。
    result.assert_outcomes(errors=2)
    result.stdout.fnmatch_lines(["*ScriptLoadError: AviUtl2 が読み込めないスクリプトがあります:*"])
    result.stdout.fnmatch_lines(["*mine/broken.obj2:3: unexpected symbol near 'if'*"])

    # 誤検出したときなどのために、オプションで検査を外せる。外すとテストの本体まで進む。
    skipped = pytester.runpytest_subprocess(
        f"--aviutl2-app={app_dir}", "--aviutl2-skip-script-check", timeout=120
    )

    skipped.assert_outcomes(failed=2)
    assert "ScriptLoadError" not in skipped.stdout.str()


# 記号・空白と、cp932（Shift_JIS）に無い文字（アクセント付きの文字・絵文字・ハングル）。
_UNUSUAL_NAME = "a b&c'(1)%!^,;=+#$@~[x]{y} café 絵😀 한글"


@pytest.mark.aviutl2
@pytest.mark.parametrize("place", ["environment", "script_folder", "work_dir"])
def test_unusual_characters_in_paths_are_rendered(
    tmp_path: Path, pytestconfig: pytest.Config, place: str
) -> None:
    # パスや Script フォルダの名前に、記号や cp932 に無い文字があっても描ける（#39 の②）。
    app_dir = Path(pytestconfig.getoption("--aviutl2-app"))
    environment_root = tmp_path / (_UNUSUAL_NAME if place == "environment" else "env") / "app"
    script_folder = _UNUSUAL_NAME if place == "script_folder" else "tests"
    work_dir = tmp_path / (_UNUSUAL_NAME if place == "work_dir" else "work")
    environment = create_environment(
        environment_root, app_dir, {script_folder: Path(__file__).parent / "scripts"}
    )

    prepared = prepare_render(environment, _project("square", {"サイズ": "50.00"}), [0], work_dir)
    result = render_prepared(environment, prepared)

    assert result.images[0].getbbox() == (135, 95, 185, 145)
    assert result.log_lines("[SCRIPT] [square] size=50")


def _work_dir_whose_longest_path_is(base: Path, length: int, character: str) -> Path:
    """一番長いパス（job.txt.result.tmp）が、Windows の数え方でちょうど length 文字になる作業フォルダ。"""
    room = length - windows_path_length(base) - len("\\") - len("\\job.txt.result.tmp")
    width = windows_path_length(Path(character))
    return base / (character * (room // width) + "e" * (room % width))


@pytest.mark.aviutl2
@pytest.mark.parametrize("character", ["d", "😀"], ids=["ascii", "emoji"])
def test_longest_path_at_windows_limit_is_rendered(
    aviutl2_environment: Environment, tmp_path: Path, character: str
) -> None:
    # 上限ちょうど（259 文字）までは描ける。絵文字は 1 文字を 2 文字と数える（#39 の②）。
    work_dir = _work_dir_whose_longest_path_is(tmp_path, MAX_PATH_LENGTH, character)
    assert windows_path_length(Path(f"{work_dir}\\job.txt.result.tmp")) == MAX_PATH_LENGTH

    prepared = prepare_render(aviutl2_environment, _project("square", {"サイズ": "50.00"}), [0], work_dir)
    result = render_prepared(aviutl2_environment, prepared)

    assert result.images[0].getbbox() == (135, 95, 185, 145)
