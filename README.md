# 🐠ピルリナ（aviutl2-pyrrhulina）

[![CI](https://img.shields.io/github/actions/workflow/status/osakanamaki/aviutl2-pyrrhulina/ci.yml?branch=main&label=CI)](https://github.com/osakanamaki/aviutl2-pyrrhulina/actions/workflows/ci.yml)
[![検証済みのAviUtl2](https://img.shields.io/badge/AviUtl2-2.1.20-blue)](https://spring-fragrance.mints.ne.jp/aviutl/)
[![SDK](https://img.shields.io/badge/SDK-2026%2F11%2F28-blue)](https://github.com/aviutl2/aviutl2_sdk_mirror)

AviUtl2のスクリプトを実際に動かし、描画結果とログを確かめるためのツールです。使い方は2つあります。

- **pytestで検査する**：テストを書いて、描画結果を基準画像と比べ、デグレを見つけます。
- **AIに操作させる**：AI（MCPクライアント）が、スクリプトを描いて画像とログを見ながら、直す流れを自分で回します（[MCPサーバー](docs/mcp.md)）。

どちらも検証専用の環境を作成します。普段使っているAviUtl2の設定やプロジェクトには触れません。

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="https://raw.githubusercontent.com/osakanamaki/aviutl2-pyrrhulina/main/docs/images/overview-dark.svg">
  <img src="https://raw.githubusercontent.com/osakanamaki/aviutl2-pyrrhulina/main/docs/images/overview-light.svg" alt="構成図: 利用者が用意したスクリプト・テストコード・基準画像をpytestで実行すると、ピルリナが検証専用環境でAviUtl2を起動・描画し、画像とログを基準画像と比較して証跡として保存する。証跡の一覧（index.html）を目で確認して基準画像を更新する" width="880">
</picture>

## できること

| 機能 | 説明 |
|---|---|
| [描画結果とログの検査](docs/testing.md) | プロジェクトを組み立ててAviUtl2で描画し、画像とログをpytestで検査します |
| [選択中のオブジェクトとして描画](docs/testing.md#選択中のオブジェクトとして描画するobjgetoptiongui) | オブジェクトを選択した状態のプレビューとして描画し、`obj.getoption("gui")` が `true` になる動きを検査します |
| [スナップショット](docs/testing.md#全フレームを基準画像と比べるスナップショット) | 描画した全フレームを、目で確かめて残した基準画像と比べ、デグレを見つけます。基準画像を作ったAviUtl2の版を記録し、本体の更新で一致しなくなったときに知らせます |
| [描画する前に気づく](docs/testing.md#読み込めないスクリプト起動する前に確かめる) | AviUtl2を起動せずに、同梱のLuaでスクリプトを読み込んで構文エラーや `local` の上限を見つけます。`Effect` の項目名の打ち間違いも知らせます |
| [テストを速くする](docs/testing.md#テストを速くする) | ケースを1回の起動でまとめて描いたり、並列（pytest-xdist）に実行したりできます |
| [証跡の一覧](docs/testing.md#描画結果を目で確かめる) | 描画結果・基準画像との差分・アニメーションを、ブラウザでまとめて確認できます |
| [プラグインと配布物の検査](docs/package.md) | プラグインを置いて検査したり、配布物をカタログのインストール手順どおりに置いて検査したりします。カタログに登録するハッシュ値（XXH3_128）も出せます |
| [動くサムネイル](docs/thumbnail.md) | 描画結果から、[AviUtl2 Catalog](https://github.com/Neosku/aviutl2-catalog) 用のアニメーションWebP/GIFを作ります |
| [AIに操作させる](docs/mcp.md) | MCPサーバーとして、AIに描画・ログ・設定項目・基準画像との比較を使わせます。スクリプトを直すたびに起動し直すので、直したものがそのまま反映されます |

使い方の細部（引数・fixture・作業フォルダ・困ったとき）は [リファレンス](docs/reference.md) にまとめています。

## 2つの使い方

ピルリナの目的は、スクリプトのロジック単体ではなく、**AviUtl2の中での動作**（描画結果とログ）を確かめることです。
同じ仕組み（検証専用の環境、検証用プラグイン、ログの解析、画像の比較）を、2つの入り口から使えます。

| | pytestで検査する | AIに操作させる（MCP） |
|---|---|---|
| 向いている場面 | 決まった確かめを繰り返す（デグレの検出、CI、リリース前） | スクリプトを書いている途中の試行錯誤 |
| 書くもの | テストコードと基準画像 | MCPクライアントの設定（`.mcp.json` など） |
| 結果の見方 | pytestの結果と証跡の一覧（`index.html`） | AIが画像とログを見て、次に直すところを決める |
| 入れ方 | [インストール](#インストール) | [AIに操作させる](docs/mcp.md#入れ方)（追加の依存 `[mcp]`） |

AIが試行錯誤で見つけた確かめ方は、pytestのテストとして残すと、以降は繰り返し検査できます。

### なぜpytestなのか

| やること | Python（pytest） | Lua（bustedなど） |
|---|---|---|
| AviUtl2の起動・待ち合わせ | ✅ 標準ライブラリで書ける | ❌ 素のLuaJITでは難しい |
| 描画結果の画像の比較 | ✅ Pillowで書ける | ❌ 標準的な手段が無い |
| AviUtl2の中の制約（`debug` ライブラリが無いなど） | ➖ 変わらない | ➖ 変わらない |
| fixture・パラメータ化・並列実行 | ✅ pytestにそろっている | ❌ 自前で用意する |
| Luaの関数を直接呼ぶ単体テスト | ❌ できない | ✅ できる |

- AviUtl2での動作確認では、Luaで書いても有利になる点がありません。
- AviUtl2に依存しない計算などを細かく確かめたいときは、[busted](https://lunarmodules.github.io/busted/) などのLuaのテストツールと組み合わせてください。

### ほかのAviUtl2用MCPサーバーとの違い

AviUtl2を操作するMCPサーバーはほかにもあり、その多くは**起動中の普段のAviUtl2で動画を編集する**ためのものです。
ピルリナのMCPサーバーは**スクリプトの確かめ**に絞っています。使い捨ての検証環境で起動し、スクリプトのエラーをログから拾い、選択中のオブジェクトとしても描けます。
動画を編集したいときは、編集向けのMCPサーバーを使ってください。

## 前提

- Windows
- AviUtl2 2.1.17 以上（検証済みのバージョンは上のバッジに示します）
- Python 3.12 以上
- 検証のたびに、AviUtl2をウィンドウを隠して起動します。作業中のウィンドウからフォーカスを奪いません。ただし、AviUtl2がダイアログを出したときは、そのダイアログが表示されます。描いている様子を見たいときは `--aviutl2-show-window` を付けます。画面のない環境では動きません。

## インストール

[Releases](https://github.com/osakanamaki/aviutl2-pyrrhulina/releases/latest) の最新版の Assets にある wheel（`.whl`）のリンクをコピーし、そのURLを使って追加します。

```shell
# uv の場合
uv add --dev {wheel の URL}

# pip の場合
pip install {wheel の URL}
```

Gitで管理している場合は、作業フォルダを `.gitignore` に追加します。

```gitignore
.aviutl2-pyrrhulina/
```

AIに操作させる（MCPサーバー）ときの入れ方は、[AIに操作させる](docs/mcp.md#入れ方) を参照してください。

AviUtl2は `C:\Program Files\AviUtl2` にあるものを使います。別の場所にあるときは、環境変数 `AVIUTL2_APP` か pytest の `--aviutl2-app=<フォルダ>`（`=` でつなげる）で指定します。

## 最短手順

次のようなフォルダ構成で、`script/my-object.obj2` を検査する例です。

```text
my-script/
├─ script/
│  └─ my-object.obj2
└─ tests/
   ├─ conftest.py
   └─ test_my_object.py
```

**1. 検査するスクリプトのフォルダを指定します**（`tests/conftest.py`）

```python
from pathlib import Path

import pytest


@pytest.fixture(scope="session")
def aviutl2_scripts():
    # AviUtl2 の Script フォルダの下に「my-script-dev」という名前で置かれます。
    return {"my-script-dev": Path(__file__).parent.parent / "script"}
```

**2. テストを書きます**（`tests/test_my_object.py`）

```python
from aviutl2_pyrrhulina import Effect, Project, TimelineObject


def test_my_object(aviutl2):
    # レイヤー0、0〜9フレームに、my-object と標準描画を持つオブジェクトを置く。
    my_object = TimelineObject(0, 0, 9, [Effect("my-object"), Effect("標準描画")])
    project = Project(320, 240, [my_object])

    result = aviutl2.render(project, frames=[0, 9])

    aviutl2.assert_snapshot(result)
```

**3. 実行します**

```shell
pytest
```

最初は基準画像が無いので失敗します。

**4. 描画結果を目で確かめます**

pytestの結果の最後に表示される `.aviutl2-pyrrhulina/evidence/index.html` をブラウザで開き、描画結果が正しいか確認します。

**5. 正しければ、基準画像として書き込みます**

```shell
pytest --aviutl2-update-baselines
```

`tests/baselines/` に基準画像ができます。これもGitで管理します。
以降は `pytest` を実行するたびに、描画結果が基準画像と一致するか検査されます。

続きは [テストの書き方](docs/testing.md) を参照してください。

## ドキュメント

| ページ | 内容 |
|---|---|
| [テストの書き方](docs/testing.md) | プロジェクトの組み立て、ログの検査、スナップショット、証跡の一覧 |
| [プラグインと配布物の検査](docs/package.md) | プラグインの配置、配布物をインストール手順どおりに置いた検査、XXH3_128 |
| [動くサムネイル](docs/thumbnail.md) | カタログ用のアニメーションWebP/GIFの作り方 |
| [AIに操作させる](docs/mcp.md) | MCPサーバーの入れ方（`.mcp.json` の例）、ツール、Claude Code 用の skill、AviUtl2を更新したときの確かめ |
| [リファレンス](docs/reference.md) | API・fixture・オプションの一覧、作業フォルダ、困ったとき |
| [開発](docs/development.md) | このリポジトリ自体の開発・ビルド・リリース |

## ライセンス

[MIT](LICENSE)
