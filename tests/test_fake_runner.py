"""AviUtl2 の偽物（fake_aviutl2.py）を起動して、runner.render の振る舞いを確かめる。

本物の AviUtl2 が要る確かめは test_e2e.py にある。こちらは CI でも走る。
偽物と本物で約束がずれていないことは、test_e2e.py の
test_fake_follows_the_same_contract_as_aviutl2 で確かめる。
"""

import time
from pathlib import Path

import pytest
from fake_app import Scenario, fake_environment

from aviutl2_pyrrhulina import (
    AviUtl2Error,
    Effect,
    EffectItem,
    Project,
    TimelineObject,
    add_preview_capture,
    check_rendered_params,
    prepare_render,
    render,
    render_prepared,
)
from aviutl2_pyrrhulina.evidence import EvidenceRecord
from aviutl2_pyrrhulina.pytest_plugin import AviUtl2
from aviutl2_pyrrhulina.runner import DIALOG_GRACE_SECONDS

_PROJECT = Project(
    320, 240, [TimelineObject(0, 0, 9, [Effect("square", {"サイズ": "100"}), Effect("標準描画")])]
)


def _render(tmp_path: Path, scenario: Scenario | None = None, frames: list[int] | None = None, **options):
    environment = fake_environment(tmp_path / "app", scenario)
    project_path = tmp_path / "project.aup2"
    _PROJECT.write(project_path)
    return render(environment, project_path, frames or [0, 9], tmp_path / "work", **options)


def test_images_log_version_and_render_time_are_read(tmp_path: Path) -> None:
    result = _render(tmp_path, Scenario(color=(255, 0, 0, 128), render_ms=2.5))

    assert set(result.images) == {0, 9}
    assert result.images[9].size == (320, 240)
    assert result.images[9].getpixel((0, 0)) == (255, 0, 0, 128)
    assert result.image_paths[0].exists()
    assert result.app_version == "2.1.20 (2012000)"
    assert result.render_ms == {0: 2.5, 9: 2.5}
    # 渡した命令が、検証用プラグインと同じ形でログに出る。
    assert result.log_lines("[pyrrhulina] render\t9\t")


def test_preview_is_rendered_through_the_same_contract(tmp_path: Path) -> None:
    environment = fake_environment(tmp_path / "app")
    project, target = add_preview_capture(_PROJECT, _PROJECT.objects[0])
    project_path = tmp_path / "project.aup2"
    project.write(project_path)

    result = render(environment, project_path, [3], tmp_path / "work", preview=target)

    assert result.images[3].size == (320, 240)
    assert result.log_lines(f"[pyrrhulina] select\t{target.selected_layer}\t{target.selected_frame}")


def test_effect_items_are_read(tmp_path: Path) -> None:
    scenario = Scenario(items={"square": [("サイズ", 2)], "標準描画": [("X", 2), ("合成モード", 8)]})

    result = _render(tmp_path, scenario, effect_items=["square", "標準描画"])

    assert result.effect_items == {
        "square": (EffectItem("サイズ", "number"),),
        "標準描画": (EffectItem("X", "number"), EffectItem("合成モード", "select")),
    }


def test_unknown_effect_is_reported(tmp_path: Path) -> None:
    with pytest.raises(AviUtl2Error, match="effect not found"):
        _render(tmp_path, Scenario(items={}), effect_items=["square"])


_TYPO = Project(320, 240, [TimelineObject(0, 0, 9, [Effect("square", {"大きさ": "100"})])])
# AviUtl2 は square の「サイズ」しか知らないことにする。
_SIZE_ONLY = Scenario(items={"square": [("サイズ", 2)]})


def test_param_unknown_to_aviutl2_is_reported_by_render_prepared(tmp_path: Path) -> None:
    # 偽物の環境にはスクリプトを置いていないので、起動する前の確かめは素通りし、描いた後に見つかる。
    environment = fake_environment(tmp_path / "app", _SIZE_ONLY)
    prepared = prepare_render(environment, _TYPO, [0], tmp_path / "work")

    with pytest.raises(ValueError, match="効果 square に、AviUtl2 が認識した項目「大きさ」はありません"):
        render_prepared(environment, prepared)


def test_check_after_rendering_can_be_called_separately(tmp_path: Path) -> None:
    environment = fake_environment(tmp_path / "app", _SIZE_ONLY)
    prepared = prepare_render(environment, _TYPO, [0], tmp_path / "work")

    result = render_prepared(environment, prepared, check_after_render=False)

    assert result.images[0].size == (320, 240)
    with pytest.raises(ValueError, match="AviUtl2 が認識した項目「大きさ」はありません"):
        check_rendered_params(prepared, result)


def test_fixture_keeps_rendered_images_as_evidence_when_check_after_rendering_fails(tmp_path: Path) -> None:
    # 確かめで止まっても、何が描かれたかを証跡で見られるようにする（#49 のレビュー）。
    evidence_dir = tmp_path / "evidence"
    record = EvidenceRecord("test_x", evidence_dir)
    aviutl2 = AviUtl2(
        fake_environment(tmp_path / "app", _SIZE_ONLY), evidence_dir, False, record, tmp_path / "baselines"
    )

    with pytest.raises(ValueError, match="AviUtl2 が認識した項目「大きさ」はありません"):
        aviutl2.render(_TYPO, [0, 9])

    assert set(record.frames) == {0, 9}
    assert record.frames[0].exists()
    assert record.app_version == "2.1.20 (2012000)"
    assert record.animation_path is not None


def test_check_after_rendering_is_skipped_when_check_params_is_off(tmp_path: Path) -> None:
    environment = fake_environment(tmp_path / "app", _SIZE_ONLY)
    prepared = prepare_render(environment, _TYPO, [0], tmp_path / "work", check_params=False)

    result = render_prepared(environment, prepared)

    assert result.effect_items == {}


def test_script_exception_in_log_is_reported(tmp_path: Path) -> None:
    # 本物の AviUtl2 が Lua の実行時エラーで出す行の形。
    line = (
        '[WARN] [Effect::ScriptInput::inputVideo] script exception: [string "--label:x"]:3: '
        "attempt to index nil"
    )

    with pytest.raises(AviUtl2Error, match="ログにエラーがあります") as error:
        _render(tmp_path, Scenario(log=[line]))

    assert "attempt to index nil" in str(error.value)


def test_known_log_error_can_be_ignored(tmp_path: Path) -> None:
    line = "[ERROR] [Effect] 既知のエラー"

    result = _render(tmp_path, Scenario(log=[line]), ignore_log_errors=["既知のエラー"])

    assert result.log_errors == [result.log_lines("既知のエラー")[0]]


def test_failed_command_is_reported_with_its_reason(tmp_path: Path) -> None:
    with pytest.raises(AviUtl2Error, match="render\t0\t.*: rendering timeout"):
        _render(tmp_path, Scenario(results={"render": "error\trendering timeout"}))


def test_frame_out_of_range_is_reported(tmp_path: Path) -> None:
    with pytest.raises(AviUtl2Error, match="rendering_scene_video failed"):
        _render(tmp_path, frames=[100])


def test_exit_without_result_is_reported(tmp_path: Path) -> None:
    with pytest.raises(AviUtl2Error, match="結果を書かずに終了しました"):
        _render(tmp_path, Scenario(end="no_result"))


def test_hang_is_stopped_at_time_limit(tmp_path: Path) -> None:
    with pytest.raises(AviUtl2Error, match="2 秒以内に終了しなかった"):
        _render(tmp_path, Scenario(end="hang"), timeout=2)


def test_missing_log_is_reported(tmp_path: Path) -> None:
    with pytest.raises(AviUtl2Error, match="ログファイルが新しく作られませんでした"):
        _render(tmp_path, Scenario(end="no_log"))


def test_dialog_is_reported_without_waiting_for_time_limit(tmp_path: Path) -> None:
    scenario = Scenario(end="dialog", dialog_title="確認", dialog_text="何かが起きました")
    started = time.monotonic()

    with pytest.raises(AviUtl2Error, match="ダイアログを出して止まった") as error:
        _render(tmp_path, scenario, timeout=60)

    assert "題名: 確認" in str(error.value)
    assert "何かが起きました" in str(error.value)
    assert time.monotonic() - started < DIALOG_GRACE_SECONDS + 8


def test_old_aviutl2_is_explained_first(tmp_path: Path) -> None:
    # 本体が古いと、検証用プラグインが読み込まれず、AviUtl2 はダイアログを出して止まる。
    scenario = Scenario(
        end="dialog",
        log=["[ERROR] [Plugin::ModuleService::InitializePlugin] version not supported"],
        dialog_text="Failed to register common plugin.\n\nversion not supported",
    )

    with pytest.raises(AviUtl2Error) as error:
        _render(tmp_path, scenario)

    assert str(error.value).startswith("AviUtl2 本体が古いため")
