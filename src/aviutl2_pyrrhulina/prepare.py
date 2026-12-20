"""描画する前の準備（間違いの確かめとプロジェクトの書き出し）。pytest に依存しない。

pytest の fixture（pytest_plugin.AviUtl2.render）も、pytest 以外の呼び出し元も、同じ確かめを通してから描く。
準備（prepare_render）と描画（render_prepared）を分けているのは、呼び出し元が
準備で止まったときと、描画を始めたときとで、別のことをできるようにするため
（pytest の fixture は、描画を始めるときだけ前の証跡を消す）。
"""

import warnings
from collections import Counter
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path

from aviutl2_pyrrhulina.effect_items import effect_names, unrecognized_param_errors
from aviutl2_pyrrhulina.environment import Environment
from aviutl2_pyrrhulina.project import PreviewTarget, Project, TimelineObject, add_preview_capture
from aviutl2_pyrrhulina.runner import (
    RenderResult,
    check_path_lengths,
    file_errors_as_aviutl2_error,
    render,
    work_paths,
)
from aviutl2_pyrrhulina.script import unchecked_param_reasons, unknown_param_errors

PROJECT_FILE_NAME = "project.aup2"


@dataclass(frozen=True)
class PreparedRender:
    """prepare_render で書き出した、描画できる状態のプロジェクト。"""

    # 実際に開くプロジェクト。selected を渡したときは、受け取り用のオブジェクトを足したもの。
    project: Project
    # project を書き出したファイル（work_dir / "project.aup2"）。
    project_path: Path
    frames: Sequence[int]
    # プロジェクト・描画結果・ログを置くフォルダ。
    work_dir: Path
    # selected を渡したときだけ、プレビューとして描くための目印。
    preview: PreviewTarget | None
    # 描いた後に、AviUtl2 が認識した設定項目で項目名を確かめる効果（check_params=False なら空）。
    checked_effects: tuple[str, ...] = ()


def prepare_render(
    environment: Environment,
    project: Project,
    frames: Sequence[int],
    work_dir: Path,
    *,
    selected: TimelineObject | None = None,
    check_params: bool = True,
    stacklevel: int = 1,
) -> PreparedRender:
    """AviUtl2 を起動する前に間違いを確かめ、project を work_dir / "project.aup2" に書き出す。

    - 置いたスクリプトの効果に、設定行に無い項目名を渡すと ValueError にする。
      AviUtl2 は知らない項目を無視して既定値で描くので、打ち間違いに気づけないため。
      わざと知らない項目を渡すときは check_params=False にする。
      確かめを省いた効果があれば、確かめが効いていないことに気づけるよう警告する。
      本体の効果も含めたすべての効果は、描いた後に render_prepared が AviUtl2 の項目で確かめ直す。
    - frames が空・負・重複・プロジェクトの範囲の外なら、ValueError にする（check_frames）。
    - パスが Windows の上限を超えるなら、フォルダを作る前に AviUtl2Error にする。
    - selected を渡すと、プレビューの描画結果を受け取るためのオブジェクトを足す（add_preview_capture）。

    stacklevel は、警告が指す呼び出し元の深さ。1 なら prepare_render を呼んだ行を指す
    （warnings.warn の stacklevel から、この関数の分を除いたもの）。
    """
    check_frames(project, frames)
    if check_params:
        for reason in unchecked_param_reasons(project, environment.scripts):
            warnings.warn(reason, stacklevel=stacklevel + 1)
        errors = unknown_param_errors(project, environment.scripts)
        if errors:
            raise ValueError("\n".join(errors))
    project_path = work_dir / PROJECT_FILE_NAME
    # 作業フォルダはテスト名などから作るので、長い名前だとパスが Windows の上限を超える。
    # フォルダを作る前に確かめ、超えるなら理由の分かるエラーにする。
    check_path_lengths([project_path.resolve(), *work_paths(work_dir.resolve(), frames)])
    with file_errors_as_aviutl2_error("作業フォルダに書き込めません", work_dir):
        work_dir.mkdir(parents=True, exist_ok=True)
    preview = None
    if selected is not None:
        # 書き出すプロジェクトも、実際に開くもの（受け取り用のオブジェクトを足したもの）にする。
        project, preview = add_preview_capture(project, selected)
    with file_errors_as_aviutl2_error("作業フォルダに書き込めません", project_path):
        project.write(project_path)
    checked_effects = effect_names(project) if check_params else ()
    return PreparedRender(project, project_path, frames, work_dir, preview, checked_effects)


def check_frames(project: Project, frames: Sequence[int]) -> None:
    """描くフレームの番号が、AviUtl2 で描けるものかを確かめる。描けなければ ValueError。

    範囲は 0 から、オブジェクトの終了フレームのうち最大のものまで（オブジェクトが無ければ 0 だけ）。
    範囲の外や負の番号を渡すと、AviUtl2 は「rendering_scene_video failed」とだけ返して止まる。
    同じ番号を重ねて渡すと、結果の画像が 1 枚にまとまり、数が合わなくなる。
    """
    if not frames:
        raise ValueError("描くフレームを 1 つ以上指定してください")
    duplicated = sorted(frame for frame, count in Counter(frames).items() if count > 1)
    if duplicated:
        raise ValueError(f"同じフレームが重ねて指定されています: {duplicated}")
    last_frame = max((timeline_object.end for timeline_object in project.objects), default=0)
    outside = [frame for frame in frames if not 0 <= frame <= last_frame]
    if outside:
        raise ValueError(
            f"プロジェクトの範囲（0〜{last_frame}）の外のフレームは描けません: {outside}。"
            "オブジェクトの終了フレームを延ばすか、範囲の中のフレームを指定してください"
        )


def render_prepared(
    environment: Environment,
    prepared: PreparedRender,
    *,
    timeout: float = 60,
    allow_log_errors: bool = False,
    ignore_log_errors: Sequence[str] = (),
    show_window: bool = False,
    check_after_render: bool = True,
) -> RenderResult:
    """prepare_render で書き出したプロジェクトを開いて描画する。引数の意味は runner.render と同じ。

    AviUtl2 のウィンドウは、既定では表示しない（show_window=True で表示する）。

    prepare_render で check_params=True だったときは、プロジェクトの効果の設定項目を AviUtl2 から読み、
    AviUtl2 が認識していない項目名を渡していれば ValueError にする（本体の効果も確かめられる）。
    AviUtl2 が知らない効果の名前なら AviUtl2Error になる。

    check_after_render=False にすると、描いた後の確かめをしない。呼び出し元が描画結果を残してから
    check_rendered_params で確かめるときに使う（pytest の fixture は、確かめで止まっても画像を証跡に残す）。
    """
    result = render(
        environment,
        prepared.project_path,
        prepared.frames,
        prepared.work_dir,
        timeout,
        allow_log_errors,
        ignore_log_errors,
        prepared.preview,
        show_window,
        prepared.checked_effects,
    )
    if check_after_render:
        check_rendered_params(prepared, result)
    return result


def check_rendered_params(prepared: PreparedRender, result: RenderResult) -> None:
    """描いた後に AviUtl2 から読んだ設定項目で、プロジェクトの項目名を確かめ直す。

    AviUtl2 が認識していない項目名を渡していれば ValueError にする。
    prepare_render で check_params=False だったときは、項目を読んでいないので何もしない。
    """
    errors = unrecognized_param_errors(prepared.project, result.effect_items)
    if errors:
        raise ValueError("\n".join(errors))
