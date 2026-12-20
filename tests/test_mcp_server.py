"""MCP サーバー（mcp_server.py と workbench.py）を、テスト用の AviUtl2 の偽物で確かめる。

MCP のクライアントをサーバーにプロセス内で繋ぎ、AI と同じようにツールを呼ぶ。CI でも走る。
"""

import asyncio
import base64
import io
import json
import os
import subprocess
import sys
import threading
import time
from dataclasses import replace
from pathlib import Path
from typing import Any

import pytest
from fake_app import Scenario, fake_environment
from mcp import Client
from mcp.types import CallToolResult, ImageContent, TextContent
from PIL import Image

from aviutl2_pyrrhulina.environment import Environment, create_environment
from aviutl2_pyrrhulina.mcp_server import (
    MAX_LOG_ERRORS,
    MAX_LOG_LINE_LENGTH,
    MAX_LOG_LINES,
    build_server,
    main,
    parse_scripts,
)
from aviutl2_pyrrhulina.project import Project
from aviutl2_pyrrhulina.runner import AviUtl2Error
from aviutl2_pyrrhulina.script import read_scripts
from aviutl2_pyrrhulina.workbench import MAX_FRAMES, MAX_KEPT_RENDERS, Workbench

SCRIPTS_DIR = Path(__file__).parent / "scripts"

_PROJECT = {
    "width": 320,
    "height": 240,
    "objects": [
        {"layer": 0, "start": 0, "end": 9, "effects": [{"name": "square", "params": {"サイズ": 100}}]},
    ],
}


def _workbench(tmp_path: Path, scenario: Scenario | None = None, *, baselines: bool = True) -> Workbench:
    def environment_factory(root: Path) -> Environment:
        # 偽物の環境に、tests/scripts のスクリプトを置いたことにする（項目名の確かめに使う）。
        environment = fake_environment(root, scenario)
        return replace(environment, scripts=tuple(read_scripts(SCRIPTS_DIR)))

    baseline_dir = tmp_path / "baselines" if baselines else None
    return Workbench(environment_factory, tmp_path / "work", baseline_dir)


def _call(workbench: Workbench, name: str, arguments: dict[str, Any] | None = None) -> CallToolResult:
    async def call() -> CallToolResult:
        async with Client(build_server(workbench)) as client:
            return await client.call_tool(name, arguments or {})

    return asyncio.run(call())


def _texts(result: CallToolResult) -> list[str]:
    return [content.text for content in result.content if isinstance(content, TextContent)]


def _value(result: CallToolResult) -> Any:
    """ツールが返した値。リストを返すツールでは {"result": [...]} の形になる（MCP の SDK の決まり）。"""
    assert not result.is_error, _texts(result)
    return result.structured_content


def _summary(result: CallToolResult) -> Any:
    """render の結果の、最初の文（JSON の要約）。"""
    assert not result.is_error, _texts(result)
    return json.loads(_texts(result)[0])


def _images(result: CallToolResult) -> list[Image.Image]:
    images = []
    for content in result.content:
        if isinstance(content, ImageContent):
            assert content.mime_type == "image/png"
            images.append(Image.open(io.BytesIO(base64.b64decode(content.data))))
    return images


def test_all_tools_are_listed_with_their_permissions(tmp_path: Path) -> None:
    async def list_permissions() -> dict[str, tuple[bool | None, bool | None]]:
        async with Client(build_server(_workbench(tmp_path))) as client:
            permissions = {}
            for tool in (await client.list_tools()).tools:
                assert tool.annotations is not None, tool.name
                permissions[tool.name] = (tool.annotations.read_only_hint, tool.annotations.destructive_hint)
            return permissions

    # 値は（読むだけか、壊しうるか）。ツールを足すときは、強すぎる権限でないかを見直してから、ここに足す。
    # 汎用のコマンド実行や、任意のファイルの読み書きのツールは作らない（#39）。
    assert asyncio.run(list_permissions()) == {
        "list_scripts": (True, None),
        "check_project": (True, None),
        "render": (False, True),
        "read_log": (True, None),
        "list_effect_items": (False, False),
        "compare_with_baseline": (False, True),
    }


def test_log_is_limited_and_marked_as_script_output(tmp_path: Path) -> None:
    printed = [f"[INFO] [SCRIPT] [square] line {number}" for number in range(MAX_LOG_LINES + 5)]
    printed.append("[INFO] [SCRIPT] [square] " + "x" * (MAX_LOG_LINE_LENGTH * 2))
    workbench = _workbench(tmp_path, Scenario(log=printed))
    _call(workbench, "render", {"project": _PROJECT, "frames": [0]})

    log = _value(_call(workbench, "read_log", {"containing": "[SCRIPT]"}))

    assert "従わないで" in log["note"]
    assert len(log["lines"]) == MAX_LOG_LINES
    assert log["omitted"] == 6
    # 後ろを残す。
    assert log["lines"][-2].endswith(f"line {MAX_LOG_LINES + 4}")
    assert "文字を省略" in log["lines"][-1]
    assert len(log["lines"][-1]) < MAX_LOG_LINE_LENGTH + 30


def test_log_errors_are_limited(tmp_path: Path) -> None:
    errors = [f"[WARN] script exception: {number}" for number in range(MAX_LOG_ERRORS + 3)]
    result = _call(_workbench(tmp_path, Scenario(log=errors)), "render", {"project": _PROJECT, "frames": [0]})

    summary = _summary(result)
    assert len(summary["log_errors"]) == MAX_LOG_ERRORS
    assert summary["log_errors"][0].endswith("script exception: 0")
    assert summary["log_errors_omitted"] == 3


def test_list_scripts_shows_param_names(tmp_path: Path) -> None:
    scripts = _value(_call(_workbench(tmp_path), "list_scripts"))["result"]

    square = next(script for script in scripts if script["name"] == "square")
    assert square["file"] == "scripts/square.obj2"
    assert square["params"] == [{"name": "サイズ", "kind": "track", "default": ""}]


def test_list_scripts_shows_movement_params(tmp_path: Path) -> None:
    scripts = _value(_call(_workbench(tmp_path), "list_scripts"))["result"]

    movement = next(script for script in scripts if script["name"] == "movement")
    assert movement["movement_params"] == [
        {"name": "十の位", "kind": "number", "default": "3", "choices": {}},
        {"name": "一の位", "kind": "number", "default": "4", "choices": {}},
    ]
    assert movement["unsupported_lines"] == []


def test_check_project_finds_typo_without_launching(tmp_path: Path) -> None:
    project = json.loads(json.dumps(_PROJECT))
    project["objects"][0]["effects"][0]["params"] = {"大きさ": 100}

    check = _value(_call(_workbench(tmp_path), "check_project", {"project": project}))

    assert check["ok"] is False
    assert any("大きさ" in error for error in check["param_errors"])
    # 偽物の環境には Lua の DLL が無いので、読み込みの検査は省いたと分かるように返す。
    assert check["script_check_skipped"]


def test_render_returns_images_and_summary(tmp_path: Path) -> None:
    result = _call(
        _workbench(tmp_path, Scenario(color=(255, 0, 0, 255))),
        "render",
        {"project": _PROJECT, "frames": [0, 9]},
    )

    summary = _summary(result)
    assert summary["app_version"] == "2.1.20 (2012000)"
    assert set(summary["frames"]) == {"0", "9"}
    assert summary["bbox"] == {"0": [0, 0, 320, 240], "9": [0, 0, 320, 240]}
    assert summary["log_errors"] == []
    assert summary["param_errors"] == []
    images = _images(result)
    assert len(images) == 2
    assert images[0].size == (320, 240)
    assert images[0].convert("RGBA").getpixel((0, 0)) == (255, 0, 0, 255)


def test_returned_image_has_visible_background_but_saved_png_stays_transparent(tmp_path: Path) -> None:
    result = _call(
        _workbench(tmp_path, Scenario(color=(255, 255, 255, 0))),
        "render",
        {"project": _PROJECT, "frames": [0]},
    )

    assert _summary(result)["bbox"] == {"0": None}
    returned = _images(result)[0]
    # 透明なところは、灰色 2 色の市松模様になる。
    assert {color for _, color in returned.getcolors() or []} == {(96, 96, 96), (144, 144, 144)}
    assert returned.getpixel((0, 0)) != returned.getpixel((16, 0))
    with Image.open(_summary(result)["frames"]["0"]) as saved:
        assert saved.getpixel((0, 0)) == (255, 255, 255, 0)


def test_render_returns_images_even_when_script_fails(tmp_path: Path) -> None:
    # 実行時エラーでも、何が描かれたかを AI が見られるよう、画像と一緒にエラーを返す。
    line = '[WARN] [Effect::ScriptInput::inputVideo] script exception: [string "square"]:3: boom'
    result = _call(
        _workbench(tmp_path, Scenario(log=(line,))), "render", {"project": _PROJECT, "frames": [0]}
    )

    log_errors = _summary(result)["log_errors"]
    assert len(log_errors) == 1
    assert log_errors[0].endswith(line)
    assert len(_images(result)) == 1


def test_render_as_preview_of_selected_object(tmp_path: Path) -> None:
    workbench = _workbench(tmp_path)
    result = _call(workbench, "render", {"project": _PROJECT, "frames": [3], "selected_index": 0})

    assert len(_images(result)) == 1
    select_lines = _value(_call(workbench, "read_log", {"containing": "[pyrrhulina] select"}))["lines"]
    assert select_lines


def test_render_stops_before_launching_when_param_is_unknown(tmp_path: Path) -> None:
    project = json.loads(json.dumps(_PROJECT))
    project["objects"][0]["effects"][0]["params"] = {"大きさ": 100}
    workbench = _workbench(tmp_path)

    result = _call(workbench, "render", {"project": project, "frames": [0]})

    assert result.is_error
    assert "大きさ" in _texts(result)[0]
    assert not workbench.render_dir.exists()


def test_previous_render_is_kept(tmp_path: Path) -> None:
    arguments = {"project": _PROJECT, "frames": [0]}
    first = _summary(_call(_workbench(tmp_path, Scenario(color=(255, 0, 0, 255))), "render", arguments))
    # サーバーを起動し直しても（Workbench を作り直しても）、前の番号の続きになる。
    second = _summary(_call(_workbench(tmp_path, Scenario(color=(0, 0, 255, 255))), "render", arguments))

    assert [Path(summary["render_dir"]).name for summary in (first, second)] == ["000001", "000002"]
    for summary, color in ((first, (255, 0, 0, 255)), (second, (0, 0, 255, 255))):
        assert Path(summary["frames"]["0"]).parent == Path(summary["render_dir"])
        with Image.open(summary["frames"]["0"]) as image:
            assert image.getpixel((0, 0)) == color


def test_failed_render_is_kept_with_its_log(tmp_path: Path) -> None:
    workbench = _workbench(tmp_path, Scenario(end="no_result"))

    assert _call(workbench, "render", {"project": _PROJECT, "frames": [0]}).is_error

    assert (workbench.render_dir / "000001" / "aviutl2.log").exists()


def test_old_renders_are_removed_but_other_folders_are_kept(tmp_path: Path) -> None:
    workbench = _workbench(tmp_path)
    for number in range(1, MAX_KEPT_RENDERS + 3):
        (workbench.render_dir / f"{number:06d}").mkdir(parents=True)
    # 利用者が置いたかもしれないものは、消さない。
    (workbench.render_dir / "000001-メモ").mkdir()

    _call(workbench, "render", {"project": _PROJECT, "frames": [0]})

    names = sorted(path.name for path in workbench.render_dir.iterdir())
    newest = MAX_KEPT_RENDERS + 3
    assert names == [
        "000001-メモ",
        *(f"{number:06d}" for number in range(newest - MAX_KEPT_RENDERS + 1, newest + 1)),
    ]


@pytest.mark.parametrize(
    ("arguments", "message"),
    [
        ({"frames": []}, "1 つ以上"),
        ({"frames": list(range(MAX_FRAMES + 1))}, f"{MAX_FRAMES} フレームまで"),
        ({"frames": [0], "timeout": 0}, "timeout"),
        ({"frames": [0], "selected_index": 5}, "範囲外"),
    ],
)
def test_render_rejects_bad_arguments(tmp_path: Path, arguments: dict[str, Any], message: str) -> None:
    result = _call(_workbench(tmp_path), "render", {"project": _PROJECT, **arguments})

    assert result.is_error
    assert message in _texts(result)[0]


@pytest.mark.parametrize("frames", [[], [10], [0, 0]], ids=["empty", "after_end", "duplicated"])
def test_unusable_frames_keep_previous_render(tmp_path: Path, frames: list[int]) -> None:
    # 起動する前に分かる間違いなので、前の描画結果は手放さず、ログを読める（#67 のレビュー）。
    workbench = _workbench(tmp_path)
    _summary(_call(workbench, "render", {"project": _PROJECT, "frames": [0]}))

    assert _call(workbench, "render", {"project": _PROJECT, "frames": frames}).is_error

    assert _value(_call(workbench, "read_log"))["lines"]


def test_failed_preparation_leaves_no_folder_and_keeps_previous_render(tmp_path: Path) -> None:
    # 空のフォルダが残ると、残す回数（MAX_KEPT_RENDERS）の枠を使い、
    # 比べたい描画結果が消える（#63 のレビュー）。
    workbench = _workbench(tmp_path)
    _summary(_call(workbench, "render", {"project": _PROJECT, "frames": [0]}))
    # 値の改行は、フォルダを作った後、プロジェクトを書き出すときにエラーになる。
    broken_project = json.loads(json.dumps(_PROJECT))
    broken_project["objects"][0]["effects"][0]["params"] = {"サイズ": "100\n色=0"}

    result = _call(workbench, "render", {"project": broken_project, "frames": [0]})

    assert result.is_error
    assert "改行" in _texts(result)[0]
    assert [path.name for path in workbench.render_dir.iterdir()] == ["000001"]
    assert _value(_call(workbench, "read_log"))["lines"]


def test_render_reports_dialog_text(tmp_path: Path) -> None:
    scenario = Scenario(end="dialog", dialog_text="スクリプトの読み込みに失敗しました")

    result = _call(_workbench(tmp_path, scenario), "render", {"project": _PROJECT, "frames": [0]})

    assert result.is_error
    assert "スクリプトの読み込みに失敗しました" in _texts(result)[0]


def test_read_log_needs_render_first(tmp_path: Path) -> None:
    result = _call(_workbench(tmp_path), "read_log")

    assert result.is_error
    assert "先に render" in _texts(result)[0]


def test_list_effect_items(tmp_path: Path) -> None:
    scenario = Scenario(items={"標準描画": [("X", 2), ("合成モード", 8)]})

    items = _value(_call(_workbench(tmp_path, scenario), "list_effect_items", {"effect_names": ["標準描画"]}))

    assert items == {"標準描画": [{"name": "X", "kind": "number"}, {"name": "合成モード", "kind": "select"}]}


def test_compare_with_baseline_after_approval(tmp_path: Path) -> None:
    workbench = _workbench(tmp_path)
    _call(workbench, "render", {"project": _PROJECT, "frames": [0]})

    missing = _value(_call(workbench, "compare_with_baseline", {"baseline_name": "square", "frame": 0}))
    updated = _value(
        _call(workbench, "compare_with_baseline", {"baseline_name": "square", "frame": 0, "update": True})
    )
    matched = _value(_call(workbench, "compare_with_baseline", {"baseline_name": "square", "frame": 0}))

    assert missing["passed"] is False
    assert updated["passed"] is True
    assert (tmp_path / "baselines" / "square.png").exists()
    assert matched["status"] == "一致"


def test_compare_finds_changed_image(tmp_path: Path) -> None:
    baseline_dir = tmp_path / "baselines"
    first = _workbench(tmp_path, Scenario(color=(0, 0, 255, 255)))
    _call(first, "render", {"project": _PROJECT, "frames": [0]})
    first.compare("square", 0, update=True)

    changed = _workbench(tmp_path, Scenario(color=(255, 0, 0, 255)))
    _call(changed, "render", {"project": _PROJECT, "frames": [0]})
    comparison = _value(_call(changed, "compare_with_baseline", {"baseline_name": "square", "frame": 0}))

    assert comparison["passed"] is False
    assert comparison["status"] == "不一致"
    assert comparison["max_difference"] == 255
    assert (baseline_dir / "square.png").exists()


def _baseline_color(tmp_path: Path) -> object:
    with Image.open(tmp_path / "baselines" / "square.png") as image:
        return image.convert("RGBA").getpixel((0, 0))


def test_existing_baseline_is_not_overwritten_without_overwrite(tmp_path: Path) -> None:
    # AI の判断だけでうっかり置き換えないよう、作るときと置き換えるときを分ける。
    first = _workbench(tmp_path, Scenario(color=(0, 0, 255, 255)))
    _call(first, "render", {"project": _PROJECT, "frames": [0]})
    first.compare("square", 0, update=True)
    changed = _workbench(tmp_path, Scenario(color=(255, 0, 0, 255)))
    _call(changed, "render", {"project": _PROJECT, "frames": [0]})

    result = _call(changed, "compare_with_baseline", {"baseline_name": "square", "frame": 0, "update": True})

    assert result.is_error
    assert "overwrite=True" in _texts(result)[0]
    assert _baseline_color(tmp_path) == (0, 0, 255, 255)


def test_overwrite_returns_difference_from_previous_baseline(tmp_path: Path) -> None:
    first = _workbench(tmp_path, Scenario(color=(0, 0, 255, 255)))
    _call(first, "render", {"project": _PROJECT, "frames": [0]})
    first.compare("square", 0, update=True)
    changed = _workbench(tmp_path, Scenario(color=(255, 0, 0, 255)))
    _call(changed, "render", {"project": _PROJECT, "frames": [0]})

    summary = _value(
        _call(
            changed,
            "compare_with_baseline",
            {"baseline_name": "square", "frame": 0, "update": True, "overwrite": True},
        )
    )

    assert summary["status"] == "基準画像を更新"
    assert summary["previous"]["status"] == "不一致"
    assert summary["previous"]["max_difference"] == 255
    assert _baseline_color(tmp_path) == (255, 0, 0, 255)


def test_overwrite_needs_update(tmp_path: Path) -> None:
    workbench = _workbench(tmp_path)
    _call(workbench, "render", {"project": _PROJECT, "frames": [0]})

    result = _call(
        workbench, "compare_with_baseline", {"baseline_name": "square", "frame": 0, "overwrite": True}
    )

    assert result.is_error
    assert "update=True と一緒に" in _texts(result)[0]


def test_self_check_compares_preview_with_output(tmp_path: Path) -> None:
    comparison = _workbench(tmp_path, Scenario(color=(10, 20, 30, 128))).self_check()

    assert comparison.passed


def test_self_check_rejects_empty_output(tmp_path: Path) -> None:
    # 何も描かれていなければ、プレビューと出力が一致しても確かめたことにならない。
    with pytest.raises(AviUtl2Error, match="空"):
        _workbench(tmp_path, Scenario(color=(0, 0, 0, 0))).self_check()


@pytest.mark.parametrize("name", ["../outside", "a/b", "a\\b", "", "x" * 65, "C:"])
def test_baseline_name_cannot_point_outside(tmp_path: Path, name: str) -> None:
    workbench = _workbench(tmp_path)
    _call(workbench, "render", {"project": _PROJECT, "frames": [0]})

    result = _call(workbench, "compare_with_baseline", {"baseline_name": name, "frame": 0, "update": True})

    assert result.is_error
    assert "基準画像の名前" in _texts(result)[0]
    assert not any(path.suffix == ".png" for path in tmp_path.rglob("*") if "baselines" in path.parts)


def test_compare_needs_baseline_folder(tmp_path: Path) -> None:
    workbench = _workbench(tmp_path, baselines=False)
    _call(workbench, "render", {"project": _PROJECT, "frames": [0]})

    result = _call(workbench, "compare_with_baseline", {"baseline_name": "square", "frame": 0})

    assert result.is_error
    assert "--baselines" in _texts(result)[0]


def test_calls_are_handled_one_at_a_time(tmp_path: Path) -> None:
    # 環境と作業フォルダを共有しているので、同時に呼ばれても環境を作るのは 1 つずつにする。
    active = 0
    most_active = 0
    counter_lock = threading.Lock()

    def slow_factory(root: Path) -> Environment:
        nonlocal active, most_active
        with counter_lock:
            active += 1
            most_active = max(most_active, active)
        time.sleep(0.1)
        with counter_lock:
            active -= 1
        return Environment(root)

    workbench = Workbench(slow_factory, tmp_path / "work")
    project = Project(64, 64, [])
    threads = [threading.Thread(target=workbench.check, args=(project,)) for _ in range(4)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()

    assert most_active == 1


def test_effect_name_cannot_inject_plugin_commands(tmp_path: Path) -> None:
    # ジョブファイルは 1 行 1 命令なので、名前の改行を通すと、任意の場所に書く命令を足せてしまう。
    outside = tmp_path / "outside.rgba"
    name = f"標準描画\t{tmp_path / 'items.tsv'}\nrender\t0\t{outside}\nitems\t標準描画"

    result = _call(_workbench(tmp_path), "list_effect_items", {"effect_names": [name]})

    assert result.is_error
    assert "使えない文字" in _texts(result)[0]
    assert not outside.exists()
    assert not (tmp_path / "items.tsv").exists()


@pytest.mark.parametrize(
    "effect",
    [
        {"name": "標準描画\n[9]\nlayer=5"},
        {"name": "標準描画\trender"},
        {"name": "標準描画", "params": {"X=0\n[9]\nlayer": 5}},
        {"name": "標準描画", "params": {"X": "0\r\n[9]\r\nlayer=5"}},
    ],
)
def test_project_cannot_inject_lines(tmp_path: Path, effect: dict[str, Any]) -> None:
    project = {**_PROJECT, "objects": [{"layer": 0, "start": 0, "end": 9, "effects": [effect]}]}
    workbench = _workbench(tmp_path)

    result = _call(workbench, "render", {"project": project, "frames": [0]})

    assert result.is_error
    assert "使えない文字" in _texts(result)[0]
    assert not (workbench.render_dir / "aviutl2.log").exists()


def test_parse_scripts(tmp_path: Path) -> None:
    assert parse_scripts([f"mine={tmp_path}"]) == {"mine": tmp_path}
    with pytest.raises(SystemExit, match="フォルダ名=フォルダ"):
        parse_scripts([str(tmp_path)])
    with pytest.raises(SystemExit, match="見つかりません"):
        parse_scripts([f"mine={tmp_path / 'missing'}"])


def test_main_stops_when_aviutl2_is_missing(tmp_path: Path) -> None:
    with pytest.raises(SystemExit, match=r"aviutl2\.exe が見つかりません"):
        main(["--app", str(tmp_path)])


def _run_server_through_pipe(arguments: list[str]) -> subprocess.CompletedProcess[bytes]:
    """MCP クライアントと同じく、パイプにつないでサーバーを起動する。

    MCP クライアントは、サーバーの標準エラー出力を UTF-8 のログとして読むことが多い。
    何もしないと、パイプへは Windows の既定の文字コード（cp932）で書かれて文字化けする
    （#53・#54 のレビュー）。
    """
    # 利用者の環境の設定で UTF-8 になってしまわないよう、文字コードを決める環境変数を外す。
    environment = {
        key: value for key, value in os.environ.items() if key not in ("PYTHONIOENCODING", "PYTHONUTF8")
    }
    # 標準入力を閉じておくと、サーバーは通信の終わりとみなして終了する。
    return subprocess.run(
        [sys.executable, "-m", "aviutl2_pyrrhulina.mcp_server", *arguments],
        stdin=subprocess.DEVNULL,
        capture_output=True,
        env=environment,
        timeout=60,
        check=False,
    )


def test_startup_notices_are_utf8_even_through_pipe(tmp_path: Path) -> None:
    app_dir = tmp_path / "app"
    app_dir.mkdir()
    # 起動するときは aviutl2.exe があるかだけを見るので、中身は空でよい。
    (app_dir / "aviutl2.exe").write_bytes(b"")
    work_dir = tmp_path / "作業"

    completed = _run_server_through_pipe(["--app", str(app_dir), "--work-dir", str(work_dir)])

    stderr = completed.stderr.decode("utf-8")
    assert f"作業フォルダ: {work_dir.resolve()}" in stderr


@pytest.mark.parametrize(
    ("arguments", "message"),
    [
        (["--app", "{tmp}/無い"], "aviutl2.exe が見つかりません"),
        (["--app", "{app}", "--script", "x={tmp}/無いフォルダ"], "--script のフォルダが見つかりません"),
        # argparse のエラー。文は英語だが、使い方の行に日本語の metavar が入る。
        (["--app", "{app}", "--script"], "フォルダ名=フォルダ"),
    ],
)
def test_startup_errors_are_utf8_even_through_pipe(
    tmp_path: Path, arguments: list[str], message: str
) -> None:
    # 起動に失敗したときのエラーこそ、利用者が MCP クライアントのログで読みたいもの。
    app_dir = tmp_path / "app"
    app_dir.mkdir()
    (app_dir / "aviutl2.exe").write_bytes(b"")
    filled = [argument.format(tmp=tmp_path, app=app_dir) for argument in arguments]

    completed = _run_server_through_pipe(filled)

    assert completed.returncode != 0
    assert message in completed.stderr.decode("utf-8")


@pytest.mark.aviutl2
def test_real_aviutl2_renders_and_reads_items(tmp_path: Path, pytestconfig: pytest.Config) -> None:
    # 本物の AviUtl2 で、サーバーと同じ作り方の環境を使って 1 周する（task test:e2e で走る）。
    app_dir = Path(pytestconfig.getoption("--aviutl2-app"))
    if not (app_dir / "aviutl2.exe").exists():
        pytest.skip(f"AviUtl2 が見つかりません: {app_dir}")

    def environment_factory(root: Path) -> Environment:
        return create_environment(root, app_dir, {"pyrrhulina-tests": SCRIPTS_DIR})

    workbench = Workbench(environment_factory, tmp_path / "work", tmp_path / "baselines")
    project = json.loads(json.dumps(_PROJECT))
    project["objects"][0]["effects"].append({"name": "標準描画"})

    rendered = _call(workbench, "render", {"project": project, "frames": [0]})
    # 何も置いていないプロジェクトを開いて、本体の効果の項目を読めること。
    items = _value(_call(workbench, "list_effect_items", {"effect_names": ["標準描画", "square"]}))

    assert _summary(rendered)["log_errors"] == []
    assert _images(rendered)[0].size == (320, 240)
    # 100×100 の四角形が中央に描かれる。
    assert _summary(rendered)["bbox"] == {"0": [110, 70, 210, 170]}
    assert {"name": "サイズ", "kind": "number"} in items["square"]
    assert {"name": "合成モード", "kind": "select"} in items["標準描画"]


@pytest.mark.aviutl2
def test_real_aviutl2_self_check_passes(tmp_path: Path, pytestconfig: pytest.Config) -> None:
    # aviutl2-pyrrhulina-mcp --self-check と同じ確かめ。本体を更新して一致しなくなったら、ここで気づく。
    app_dir = Path(pytestconfig.getoption("--aviutl2-app"))
    if not (app_dir / "aviutl2.exe").exists():
        pytest.skip(f"AviUtl2 が見つかりません: {app_dir}")

    def environment_factory(root: Path) -> Environment:
        return create_environment(root, app_dir, {})

    comparison = Workbench(environment_factory, tmp_path / "work").self_check()

    assert comparison.passed, comparison.describe()


def test_list_scripts_shows_why_script_is_garbled(tmp_path: Path) -> None:
    scripts_dir = tmp_path / "scripts"
    scripts_dir.mkdir()
    (scripts_dir / "sjis.obj2").write_bytes("--track@size:サイズ,0,100,50\n".encode("cp932"))

    def environment_factory(root: Path) -> Environment:
        return replace(fake_environment(root), scripts=tuple(read_scripts(scripts_dir)))

    workbench = Workbench(environment_factory, tmp_path / "work", None)
    [script] = _value(_call(workbench, "list_scripts"))["result"]

    assert "UTF-8 として読めない文字があります" in script["encoding_error"]
