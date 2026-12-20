# 開発

このリポジトリ自体を編集する場合の手順です。

## 準備

- [uv](https://docs.astral.sh/uv/)
- g++（MinGW-w64）：検証用プラグインのビルドに使います（`task test` だけなら不要）
- AviUtl2：`task test:e2e` に使います

```shell
uv run task setup     # cloneした直後に1回（submodule の取得と依存関係のインストール）
```

## タスク

| タスク | 内容 |
|---|---|
| `uv run task check` | 静的検査（ruff format / ruff check / ty） |
| `uv run task test` | AviUtl2を起動しないテスト |
| `uv run task test:e2e` | AviUtl2を起動するテスト（先に `build` を実行します）。AviUtl2のウィンドウは隠して描きます |
| `uv run task test:e2e:show` | `test:e2e` と同じテストを、AviUtl2のウィンドウを表示して実行する。描いている様子を見たいときに使います。`-- -k <名前>` で絞れます |
| `uv run task test:stress` | AviUtl2に大きな負荷をかけるテスト（8並列、連続50回、1000フレーム、8192×8192）。リリース前に実行します。1分ほどかかり、その間はCPUとメモリを多く使うので、ほかの作業と重ねません |
| `uv run task build` | 検証用プラグイン（`src/aviutl2_pyrrhulina/_bin/aviutl2_pyrrhulina.aux2`）をビルドする |
| `uv run task clean` | 作業フォルダ `.aviutl2-pyrrhulina/` を消す |

## 構成

| パス | 内容 |
|---|---|
| `src/aviutl2_pyrrhulina/` | Pythonのパッケージ（pytestプラグイン、描画、比較、証跡、サムネイル、配布物の配置） |
| `src/aviutl2_pyrrhulina/workbench.py` | MCPサーバーの中身（環境の作り直し、確かめ、描画、比較）。MCPのSDKに依存しないので、偽物でテストできる |
| `src/aviutl2_pyrrhulina/mcp_server.py` | MCPサーバー（`aviutl2-pyrrhulina-mcp`）。`workbench.py` をツールとして公開するだけ。`[mcp]` を入れたときだけ使う |
| `src/aviutl2_pyrrhulina/skills/` | MCPサーバーと一緒に配る Claude Code 用の skill（`--write-skill` で書き出す）。ツールを足したり名前を変えたりしたら、ここも直す（`tests/test_skill.py` が抜けを見つける） |
| `plugin/agent.cpp` | 検証用プラグイン。ジョブファイルの命令に従ってフレームを描画し（選択中のオブジェクトとしてのプレビュー描画を含む）、結果を書いてAviUtl2を閉じる |
| `plugin/sdk/` | AviUtl2のプラグインSDK（submodule） |
| `tests/` | テスト。`tests/scripts/` は検証用のスクリプト |
| `tests/fake_aviutl2.py` | テスト用の AviUtl2 の偽物（標準ライブラリだけで書いたスクリプト）。`tests/fake_app.py` の `Scenario` で、描く色・ログ・ダイアログ・時間切れなどを決めます |
| `docs/` | 利用者向けのドキュメント |

## テスト用の AviUtl2 の偽物

`uv run task test`（CI）では本物の AviUtl2 を起動できないので、`Environment.launch_command` で起動するものを偽物に差し替え、`runner.render()` を通しで動かします（`tests/test_fake_runner.py`）。偽物は、検証用プラグインとの約束（ジョブファイル、結果ファイル、RGBA、ログ、ダイアログ、設定項目の一覧）を真似ます。

約束を変えたら、偽物も同じように直します。`uv run task test:e2e` の `test_fake_follows_the_same_contract_as_aviutl2` が、本物と偽物の結果の形（ファイル、画像の大きさ、ログの行など）を比べて、食い違いを見つけます。

`Scenario` の `fault` に名前を書くと、途中で切れた画像や、描いている間に消える作業フォルダなどの障害を、わざと起こせます（名前の一覧は `tests/fake_aviutl2.py` の `FAULTS`）。`tests/test_faults.py` が、どの障害でも、理由の分かるエラーで止まること・プロセスが残らないこと・次の描画が成功することを確かめます。

## READMEの構成図

READMEの構成図は、手書きのSVG（`docs/images/overview-light.svg` / `overview-dark.svg`）です。2つは `<style>` の色だけが異なり、図を変えるときは両方を同じように直します（`tests/test_readme.py` が食い違いを見つけます）。

PyPIでは相対パスが解決されないため、READMEからは `main` を指す絶対URLで参照しています。PyPIのページは画像を閲覧のたびに読み込むので、過去のバージョンのページにも `main` の図が出ます。

- ファイルを移動・改名・削除しません。過去のバージョンのPyPIページで図が表示されなくなります。
- 過去のバージョンと食い違うほど図を作り直すときは、上書きせず別のファイル名で追加します。

## リリース

先に、手元で `uv run task test:e2e` と `uv run task test:stress` が通ることを確かめます（GitHub Actions には AviUtl2 が無く、どちらも実行されません）。

`pyproject.toml` の `version` を上げてコミットし、同じ番号のタグをpushします。

```shell
git tag v{バージョン}
git push origin v{バージョン}
```

GitHub Actionsがプラグインをビルドし、wheelとプラグインをReleasesに置きます（`.github/workflows/release.yml`）。
タグと `version` が一致しないときは失敗します。

## AviUtl2 / SDK の更新への追従

AviUtl2は頻繁に更新されます。`plugin/sdk`（submodule）の元の [aviutl2_sdk_mirror](https://github.com/aviutl2/aviutl2_sdk_mirror) は公式の更新からほぼ即時に更新されるので、これを更新の合図にします。

- 対応バージョンは、READMEのバッジ（検証済みのAviUtl2・SDKの日付）にだけ書きます。コードには持たせません。
- 対応バージョンを書き換えるだけならリリースしません。wheelの中身が変わったときだけリリースします。

### 更新が来たときの手順

1. Dependabot が submodule を更新する pull request を作ります。CI（`.github/workflows/ci.yml`）がビルドを確かめます（使っているヘッダ `plugin2.h` / `logger2.h` の破壊的変更はここで見つかります）。
2. 手元のAviUtl2本体を更新し、`uv run task test:e2e` を実行します。プレビューと出力が同じ画像になるかの確かめ（`test_preview_matches_output_including_translucent_pixels` と、MCPの `--self-check` と同じ確かめをする `test_real_aviutl2_self_check_passes`）も、ここに含まれます。
3. 通ったら、同じ pull request でREADMEのバッジ（AviUtl2のバージョン・SDKの日付）を書き換えてマージします。SDKの日付は `plugin/sdk/CHANGELOG.md` の先頭の日付です。書き換えるまで、CIの `test_sdk_badge_matches_sdk_submodule` は失敗します（直し忘れを見つけるための、意図した失敗です）。
4. `plugin/agent.cpp` かPython側を直したときだけ、パッチリリースします。

| SDK の変更 | 対応 |
|---|---|
| 使っていないヘッダのみ（auf2 など） | マージのみ |
| 使っているヘッダへの追加のみ | マージのみ（新機能を使うなら別途対応） |
| 使っているヘッダの破壊的変更 | `agent.cpp` を修正してパッチリリース |

SDKが変わらなくても、本体の挙動（ログの形式・ini・描画）は変わりうるので、e2eは毎回実行します。
本体だけが更新されてSDKが変わらない回は、Dependabotは反応しません。

### 最低バージョン

最低バージョンは、e2eで実際に確かめた一番古いバージョン（2.1.17）です。理屈で下限を探らず、使うAPIを増やしたときだけ上げます。

- `plugin/agent.cpp` の `kRequiredVersion` が返す値です。本体が満たさないと、AviUtl2がプラグインを読み込みません。
- 本体のバージョン番号は `obj.getinfo("version")` と同じ形式で、2.1.17 は `2011700` です（実測）。
- 本体が満たさないとき、AviUtl2は「version not supported」のダイアログを出して止まります。ピルリナはダイアログを見つけて止め（`src/aviutl2_pyrrhulina/dialog.py`）、その文言かログからこれを見つけて「AviUtl2 本体が古い」と報告します。
- 上げるときは、`src/aviutl2_pyrrhulina/runner.py` の `MINIMUM_AVIUTL2_VERSION` とREADMEの「前提」も合わせます（`tests/test_runner.py` が食い違いを見つけます）。
- 起動した本体のバージョン番号は、AviUtl2のログ（証跡の `aviutl2.log`）に `host version 2011700` の形で出ます。
