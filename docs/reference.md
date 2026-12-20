# リファレンス

- [pytest のオプションと環境変数](#pytest-のオプションと環境変数)
- [fixture](#fixture)
- [`aviutl2` fixture のメソッド](#aviutl2-fixture-のメソッド)
- [プロジェクトの組み立て](#プロジェクトの組み立て)
- [`RenderResult`・`CaseResult`](#renderresultcaseresult)
- [例外](#例外)
- [pytest を使わずに使う](#pytest-を使わずに使う)
- [作業フォルダ](#作業フォルダ)
- [困ったとき](#困ったとき)

## pytest のオプションと環境変数

| オプション | 説明 |
|---|---|
| `--aviutl2-app=<フォルダ>` | 複製元のAviUtl2のフォルダ。既定は環境変数 `AVIUTL2_APP`、無ければ `C:\Program Files\AviUtl2`。値は `=` でつなげて渡します（[理由](#rootdir-が-aviutl2-のフォルダになっています)） |
| `--aviutl2-update-baselines` | 比較せずに、今回の描画結果で基準画像を書き換える |
| `--aviutl2-show-window` | AviUtl2のウィンドウを表示して描く。既定は隠して描き、作業中のウィンドウからフォーカスを奪わない。描いている様子を見たいときに使う（隠しても描画結果は変わらない） |
| `--aviutl2-skip-script-check` | 置いたスクリプトを、起動する前にAviUtl2のLuaで読み込んで確かめるのを省く（[説明](testing.md#読み込めないスクリプト起動する前に確かめる)） |
| `-n <数>` | pytest-xdist を入れると、並列に実行できる（[説明](testing.md#並列に実行する-n)） |

| マーカー | 説明 |
|---|---|
| `aviutl2` | AviUtl2を起動するテスト。`aviutl2` fixture を使うテストに自動で付く |

## fixture

利用側の `conftest.py` で上書きして使います。

| fixture | スコープ | 説明 |
|---|---|---|
| `aviutl2_scripts` | session | AviUtl2の `Script` フォルダの下に置くフォルダ名と、その中身にするフォルダの辞書。既定は空 |
| `aviutl2_plugins` | session | AviUtl2の `Plugin` フォルダに置くファイルかフォルダの並び。既定は空（[プラグインと配布物の検査](package.md)） |
| `aviutl2_package` | session | 配布物とインストール手順（`Package`）。指定すると手順どおりに置いてから検査する。既定は `None` |
| `aviutl2_baselines` | function | `assert_snapshot` の基準画像を置くフォルダ。既定はテストファイルと同じ場所の `baselines` |
| `aviutl2_environment` | session | 検証用の環境（`Environment`）。テストのセッションごとに1回作り直す（並列のときはワーカーごと） |
| `aviutl2` | function | テストから使う入口（下記） |

## `aviutl2` fixture のメソッド

### `render(project, frames, *, timeout=60, allow_log_errors=False, ignore_log_errors=(), selected=None, check_params=True)`

`project` をAviUtl2で開き、`frames` の各フレームを描画して `RenderResult` を返します。

| 引数 | 説明 |
|---|---|
| `project` | `Project` |
| `frames` | 描画するフレーム番号の並び。0 から、オブジェクトの終了フレームのうち最大のものまで（オブジェクトが無ければ 0 だけ）。空・負・範囲の外・重複は、起動する前に `ValueError` |
| `timeout` | 制限時間（秒）。超えるとAviUtl2を止めて `AviUtl2Error` |
| `allow_log_errors` | `True` なら、ログにエラーがあっても例外にしない |
| `ignore_log_errors` | 例外にしないエラー行に含まれる文字列の並び |
| `selected` | 選択するオブジェクト（`TimelineObject`）。渡すとプレビューとして描画し、そのオブジェクトの `obj.getoption("gui")` が `true` になる（[説明](testing.md#選択中のオブジェクトとして描画するobjgetoptiongui)）。`project.objects` に無いと `ValueError` |
| `check_params` | `True` なら、置いたスクリプトの効果に設定行に無い項目名を渡したとき、起動する前に `ValueError` にする。描いた後にも、本体の効果を含めて、AviUtl2が認識した項目で確かめ直す（[説明](testing.md#項目名の打ち間違い)） |

### `render_cases(cases, *, width=640, height=480, timeout=60, allow_log_errors=False, ignore_log_errors=(), check_params=True)`

1フレームで確かめられるケースを、AviUtl2を1回だけ起動してまとめて描き、`CaseResult` を返します（[説明](testing.md#ケースをまとめて描く)）。

| 引数 | 説明 |
|---|---|
| `cases` | ケースid → 1つのオブジェクトに付ける効果（`Effect`）の並び、の辞書。並べた順にフレーム 0, 1, 2… に置く |
| `width`・`height` | プロジェクトの大きさ |

ケースidは基準画像のファイル名（`<ケースid>.png`）になるので、次のときは `ValueError` になります。空、ファイル名に使えない文字を含む、末尾が空白かピリオド、Windowsの予約名（`CON`・`NUL`・`COM1` など）、大文字と小文字の違いだけのケースidがほかにある。その他の引数は `render` と同じです。

Luaの状態（グローバル変数や `package.loaded`）はケースをまたいで残ります。前の描画の結果で次の描画の結果が変わるスクリプトでは、ケースごとに `render` で描きます（[説明](testing.md#ケースをまとめて描く)）。

### `assert_snapshot(result, *, name="", tolerance=0)`

`result` の全フレームを、テスト名から決まる基準画像と比べます。一致しないと `ImageMismatch`。
`result` に `CaseResult` を渡すと、基準画像はケースidで決まります（`<テスト名>/<ケースid>.png`）。
同じテストで同じ `name` を2回使ったり、`name` にファイル名に使えない文字が含まれたりすると `ValueError` になります。

### `assert_matches(actual, baseline_path, *, tolerance=0)`

画像 `actual` を `baseline_path` の基準画像と比べます。一致しないと `ImageMismatch`。

基準画像が壊れていて読めない（空・PNG でない・途中で切れている）ときも `ImageMismatch` になり、どのファイルかと理由を表示します（`assert_snapshot` も同じ）。今回の画像が正しければ、`--aviutl2-update-baselines` で作り直します。

## プロジェクトの組み立て

| クラス | 引数 |
|---|---|
| `Project(width, height, objects, rate=30, scale=1, audio_rate=44100, version=2011700)` | フレームレートは `rate / scale` fps。`version` はプロジェクトファイルに書く本体のバージョン番号 |
| `TimelineObject(layer, start, end, effects, midpoints=())` | 1フレームだけのオブジェクトは `start == end`。`midpoints` は中間点のフレーム番号 |
| `Effect(name, params={})` | 効果の名前と、項目名→値の辞書。値は `.aup2` に書かれている形 |

## `RenderResult`・`CaseResult`

| 属性・メソッド | 説明 |
|---|---|
| `images` | フレーム番号 → 描画結果（Pillow の RGBA 画像） |
| `image_paths` | フレーム番号 → 証跡として保存したPNGのパス |
| `log` | 今回の起動でAviUtl2が出したログ全体 |
| `log_lines(containing)` | `containing` を含むログの行 |
| `log_errors` | エラーを示すログの行（`[ERROR]` と、Luaの実行時エラー `script exception`） |
| `app_version` | 描画したAviUtl2の版（例: `"2.1.20 (2012000)"`）。ログの最初の行から読む。読めなければ `None` |
| `render_ms` | フレーム番号 → 描画時間（ミリ秒）。AviUtl2のログから読む。同じフレームを何度か描いたとき（プレビュー）は最後の値 |
| `effect_items` | 効果の名前 → AviUtl2が認識した設定項目（`EffectItem` のタプル）。`check_params=True` で描いたとき、プロジェクトに使った効果について読む |

`EffectItem` の `name` は `.aup2` に書く項目名、`kind` は種別です（`number`（トラックバー）・`check`・`select`・`color`・`number_group` など。SDK の `EFFECT_ITEM_TYPE_*` に対応し、知らない番号は `unknown(番号)`）。

`CaseResult`（`render_cases` の結果）:

| 属性 | 説明 |
|---|---|
| `images` | ケースid → 描画結果 |
| `frames` | ケースid → 置いたフレーム番号 |
| `render_ms` | ケースid → 描画時間（ミリ秒） |
| `render_result` | 元の `RenderResult`（ログなど） |

## 例外

| 例外 | 起きるとき |
|---|---|
| `AviUtl2Error` | 描画できなかったとき（時間切れ、ログにエラーがある、など） |
| `ImageMismatch` | 基準画像が無い、読めない、または一致しないとき（`AssertionError` の一種） |
| `ScriptLoadError` | 置いたスクリプトを、AviUtl2の Lua で読み込めないとき（構文エラー、`local` の上限など）。AviUtl2を起動する前に起きる |
| `ValueError` | 置いたスクリプトの効果に、設定行に無い項目名を渡したとき（起動する前）。AviUtl2が認識していない項目名を渡したとき（描いた後）。どちらも `render`・`prepare_render` の `check_params`。ほかに、描けないフレーム番号（空・負・範囲の外・重複）や、幅・高さが 0 以下の `Project` を渡したとき（起動する前） |
| `PackageError` | 配布物をインストール手順どおりに置けないとき |

## pytest を使わずに使う

`create_environment` と `prepare_render`・`render_prepared` は、pytestを使わずに呼べます。
`prepare_render` は、`aviutl2.render` と同じ確かめ（項目名・パスの長さ）をしてから、プロジェクトを作業フォルダの `project.aup2` に書き出します。`render_prepared` はそれを開いて描画します。

```python
from pathlib import Path

from aviutl2_pyrrhulina import create_environment, prepare_render, render_prepared

environment = create_environment(
    Path(".aviutl2-pyrrhulina/app"),  # 検証用の環境を作るフォルダ
    Path(r"C:\Program Files\AviUtl2"),  # 複製元の AviUtl2
    {"my-script-dev": Path("script")},  # Script フォルダの下に置くもの
)
work_dir = Path("work")  # プロジェクト・描画結果・ログを置くフォルダ（無ければ作る）
prepared = prepare_render(environment, project, [0, 9], work_dir)
result = render_prepared(environment, prepared)
```

| 関数 | 引数 |
|---|---|
| `prepare_render(environment, project, frames, work_dir, *, selected=None, check_params=True, stacklevel=1)` | `selected`・`check_params` は `aviutl2.render` と同じ。`stacklevel` は項目名の確かめを省いたときの警告が指す呼び出し元の深さで、1 なら `prepare_render` を呼んだ行 |
| `render_prepared(environment, prepared, *, timeout=60, allow_log_errors=False, ignore_log_errors=(), show_window=False, check_after_render=True)` | `show_window` と `check_after_render` 以外は `aviutl2.render` と同じ。`show_window=True` でAviUtl2のウィンドウを表示して描く（既定は隠す。pytestでは `--aviutl2-show-window`）。`check_after_render=False` にすると描いた後の項目名の確かめをせず、結果を返す（結果を残してから `check_rendered_params` で確かめるときに使う） |
| `check_rendered_params(prepared, result)` | 描いた後に AviUtl2 から読んだ設定項目で、項目名を確かめ直す。認識されていない項目名があれば `ValueError`。`aviutl2.render` は、描いた画像を証跡に残してからこれを呼ぶ |

`prepare_render` は `PreparedRender` を返します。`project` は実際に開くプロジェクト（`selected` を渡したときは受け取り用のオブジェクトを足したもの）、`project_path` は書き出したファイルです。

基準画像との比較は `compare_images`（比較結果を返す）と `assert_images_match`（一致しないと例外）で行えます。`app_version` に描画したAviUtl2の版（`result.app_version`）を渡すと、基準画像を書くときに記録し、一致しないときに版の違いを知らせます。

ケースを並べたプロジェクトは `cases_project(cases, width, height)` で作れます。

確かめを通さずに描くときは、`render(environment, project_path, frames, work_dir)` に書き出したプロジェクトを渡します。選択中のオブジェクトとして描画するときは、`add_preview_capture` で受け取り用のオブジェクトを足し、返ってきた `PreviewTarget` を `render` の `preview` に渡します（`prepare_render` の `selected` は、これをまとめて行います）。

```python
from aviutl2_pyrrhulina import add_preview_capture, render

captured, target = add_preview_capture(project, guide)  # guide は project.objects の 1 つ
captured.write(work_dir / "project.aup2")
result = render(environment, work_dir / "project.aup2", [0], work_dir, preview=target)
```

## 作業フォルダ

ピルリナは、pytestを実行したフォルダ（rootdir）の `.aviutl2-pyrrhulina/` を作業フォルダにします。
すべて作り直せるものなので、Gitでは管理せず、いつ消しても構いません。

```text
.aviutl2-pyrrhulina/
├─ app/                  検証用の環境（AviUtl2の複製）。data フォルダはセッションごとに作り直す
├─ app-package-tmp/      配布物を展開する一時フォルダ（{tmp}）
├─ app-gw0/ …            並列実行のときの、ワーカーごとの検証用の環境（app-gw0-package-tmp なども同様）
├─ evidence/
│  ├─ index.html         証跡の一覧
│  └─ <テスト名>/         テストごとの証跡（テストを始めるときに消して作り直す）
│     ├─ project.aup2    使ったプロジェクト
│     ├─ aviutl2.log     AviUtl2のログ
│     ├─ frame_00000.png 描画したフレーム
│     ├─ frames.webp     描画したフレームのアニメーション
│     └─ ...             基準画像と比べたときの今回の画像（*.actual.png）と差分（*.diff.png）
├─ app-thumbnail/        動くサムネイルをテストから作るときの途中のファイル
└─ thumbnail/            動くサムネイルをコマンドで作るときの途中のファイル
```

検証用の環境では、`app/` に `data` フォルダを作ることで、AviUtl2の設定の保存先を普段の `C:\ProgramData\aviutl2` から切り替えています。
また、配置したプラグインとスクリプトを信頼済みとして登録し、初回起動時の確認ダイアログが出ないようにしています。

## 困ったとき

### テストがスキップされる（「AviUtl2 が見つかりません」）

AviUtl2が `C:\Program Files\AviUtl2` 以外にあります。環境変数 `AVIUTL2_APP` か `--aviutl2-app=<フォルダ>` でフォルダを指定します。

### 「rootdir が AviUtl2 のフォルダになっています」

`--aviutl2-app "C:\Program Files\AviUtl2"` のように、値を空白で分けて渡しています。
pytestはプラグインのオプションを知る前にrootdirを決めるので、値をテストのパスとみなします。設定ファイル（`pyproject.toml` など）が無いと、rootdirがAviUtl2のフォルダになり、作業フォルダをそこに作ろうとしてしまいます。
`--aviutl2-app="C:\Program Files\AviUtl2"` のように `=` でつなげて渡すか、環境変数 `AVIUTL2_APP` を使います。

### 「ログにエラーがあります」で失敗する

スクリプトの実行時エラーなどが、AviUtl2のログに出ています。エラーの行と、ログのパス（証跡フォルダの `aviutl2.log`）が表示されるので、内容を確認します。
起きると分かっているエラーは `ignore_log_errors` で除外できます（[テストの書き方](testing.md#スクリプトのエラー)）。

### 時間切れになる（「rendering timeout」「秒以内に終了しなかった」）

描画が重いか、スクリプトが終わらなくなっています。重いだけなら `render(..., timeout=120)` のように制限時間を延ばします。
どの手順で止まったかがエラーに表示されます。

### 「AviUtl2 本体が古いため」と表示される

AviUtl2が、ピルリナの最低バージョン（README の「前提」）より古いです。AviUtl2を更新します。

### 「rendering_scene_video failed」で失敗する

描画するフレーム番号が、プロジェクトの範囲（オブジェクトの終了フレーム）を超えている可能性があります。`render`・`prepare_render` を通したときは、起動する前に「プロジェクトの範囲（0〜N）の外のフレームは描けません」の `ValueError` で止まります。

### 「パスが Windows の上限（259 文字）を超えるため」と表示される

証跡のフォルダ（`.aviutl2-pyrrhulina/evidence/<テスト名>/`）の下に作るファイルのパスが、Windowsの上限を超えています。AviUtl2と検証用プラグインはそれより長いパスに書き込めないので、描画を始める前に失敗させています。

- テスト名や parametrize の id を短くします。日本語の id は、pytestが `_u30b9` のような形に置き換えるため、1文字が6文字になります。英数字の id にすると短くなります。
- リポジトリを浅いフォルダに置いて実行します（git worktree の深いフォルダなどで起きやすくなります）。
- 長さはWindowsと同じ数え方（UTF-16）で数えます。絵文字などは1文字を2文字と数えます。

### 「UTF-8 として読めない文字があります」と警告される

置いたスクリプトが、Shift_JISなどUTF-8以外で保存されています。AviUtl2もUTF-8として読むので、エラーにならずに、項目名や文字列（`obj.load` の図形の名前など）が文字化けしたまま動きます。警告に出る行番号を手がかりに、UTF-8で保存し直します。このスクリプトの項目名は、起動する前には確かめません。

### 「AviUtl2 が結果を書かずに終了しました」と表示される

AviUtl2が落ちたか、検証用プラグインが結果ファイルを書けませんでした。書けなかったときは、エラーに `cannot write result file` などの行が続き、理由が分かります。
落ちたときは、終了コードが手がかりになります（例: `0xC0000005` は、メモリへの不正なアクセス）。

### 「描画した画像を読めません」「設定項目を読めません」「検証用プラグインの結果を読めません」と表示される

AviUtl2は終了しましたが、書いたファイルが無いか、途中で切れています。ディスクの空きと、ウイルス対策ソフトが作業フォルダ（`.aviutl2-pyrrhulina/`）のファイルを消していないかを確かめて、もう一度実行します。

### 「作業フォルダに書き込めません」「前の描画のファイルを消せません」と表示される

表示されたファイルを、画像ビューアーなど別のソフトが開いているか、書き込みの権限がありません。開いているソフトを閉じて、もう一度実行します。

### 「作業フォルダが、描いている間に消えました」と表示される

描いている間に、`task clean` や別のpytestの実行などが作業フォルダを消しています。同じリポジトリで、テストを同時に2つ実行しないようにします（並列に実行するときは、1回の `pytest -n` にまとめます）。

### `selected` を渡すと「preview timeout」で失敗する

プレビューの描画を待ちきれませんでした。次の可能性があります。

- 描画するフレーム番号がプロジェクトの範囲を超えている。表示フレームは範囲内に丸められるので、指定したフレームが描かれず、時間切れになります。
- 描画が重い。`timeout` を延ばします。

「object not found」のときは、`selected` のオブジェクトの位置（レイヤーと開始フレーム）にオブジェクトがありません。「cannot capture preview」のときは、プレビューの画像を読み戻せませんでした。AviUtl2のログ（証跡の `aviutl2.log`）に `[pyrrhulina]` で始まる理由が出ていないか確かめます。

### 「検証用の環境を消せませんでした」「検証用の環境を作れませんでした」

前回の検証用のAviUtl2が起動したままになっています。タスクマネージャーで `.aviutl2-pyrrhulina\app\aviutl2.exe` を終了させます。
起動していないのに「作れませんでした」と出るときは、エラーに出たフォルダに書き込めるかを確かめます。

### AviUtl2のダイアログが出て止まる

`Plugin`・`Script` フォルダの直下と一つ下のフォルダにあるプラグインとスクリプトは、信頼済みとして登録されるので確認ダイアログは出ません。
それより深い場所に置いたファイルは登録されないため、ダイアログが出て止まることがあります（AviUtl2もそこまでは読みません）。

AviUtl2がダイアログを出して止まると、ピルリナはダイアログが2秒出たままになった時点で（制限時間を待たずに）AviUtl2を終了させます。エラーには「AviUtl2 がダイアログを出して止まった」と、ダイアログの題名・本文・ボタンが表示されます。本文を読めば、どのファイルや設定についてのダイアログかが分かります。

### PowerShell のパイプやリダイレクトで、pytest の日本語が文字化けする

pytestの出力をパイプやファイルにつなぐと、ピルリナは出力をUTF-8にします（AIやCIがUTF-8として読むためです）。端末に直接表示するときは変えません。
PowerShellは、パイプで受け取った出力をコンソールの文字コードで読みます。日本語のWindowsの既定（cp932）のままだと、`pytest | Select-String 一覧` などで文字化けします。Windows PowerShell 5.1では、`pytest > result.txt` のリダイレクトでも同じです。

次のどちらかで直ります。どちらも、そのPowerShellを閉じるまで有効です。

- PowerShellにUTF-8として読ませる（おすすめ）

  ```powershell
  [Console]::OutputEncoding = [System.Text.Encoding]::UTF8
  ```

- pytestにcp932で書かせる。環境変数 `PYTHONIOENCODING` があると、ピルリナは文字コードを変えません。PowerShell 7では、リダイレクトしたファイルもcp932になります

  ```powershell
  $env:PYTHONIOENCODING = "cp932"
  ```

### `index.html` ができない

AviUtl2を起動するテスト（`aviutl2` fixture を使うテスト）を1つも実行していないと作られません。
