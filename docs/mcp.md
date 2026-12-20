# AIに操作させる（MCPサーバー）

AI（MCPクライアント。Claude Code など）が、検証専用の環境でAviUtl2を動かし、スクリプトを描いて確かめられるようにします。
「スクリプトを書く → オブジェクトを置いて描く → 画像とログを見る → 直す」の流れを、AIだけで回せます。

- 普段使っているAviUtl2の設定やプロジェクトには触れません。pytestと同じく、検証専用の環境を作ります。
- 描くたびにAviUtl2を起動し直すので、AIがスクリプトを直したら、そのまま描き直せば反映されます（1回あたり1〜2秒）。
- 動画の編集（タイムラインの細かい編集やUndo）は目的にしていません。起動中の普段のAviUtl2を操作したいときは、ほかのMCPサーバーを使ってください。

## 前提

[README の前提](../README.md#前提) と同じです。加えて、[uv](https://docs.astral.sh/uv/) を使います（`uvx` でサーバーを起動するため）。

## 入れ方

[Releases](https://github.com/osakanamaki/aviutl2-pyrrhulina/releases/latest) の最新版の Assets にある wheel（`.whl`）のリンクをコピーし、MCPクライアントの設定に書きます。
MCPの追加の依存（`[mcp]`）が要るので、`aviutl2-pyrrhulina[mcp] @ {wheel の URL}` の形で指定します。

Claude Code では、プロジェクトの `.mcp.json` に次のように書きます。

```json
{
  "mcpServers": {
    "aviutl2-pyrrhulina": {
      "command": "uvx",
      "args": [
        "--from", "aviutl2-pyrrhulina[mcp] @ {wheel の URL}",
        "aviutl2-pyrrhulina-mcp",
        "--script", "my-script-dev=C:/Users/you/my-script/script",
        "--work-dir", "C:/Users/you/my-script/.aviutl2-pyrrhulina/mcp",
        "--baselines", "C:/Users/you/my-script/mcp-baselines"
      ]
    }
  }
}
```

**パスは絶対パスで書きます。** 相対パスは、MCPクライアントがサーバーを起動したときのカレントフォルダから決まります。クライアントによっては、そこが利用者のプロジェクトではないことがあります。
サーバーは起動したときに、実際に使うフォルダを標準エラー出力（MCPクライアントのログ）に出します。

作業フォルダは、pytestと同じく `.gitignore` に追加します。基準画像のフォルダは、Gitで管理します。

### 引数

| 引数 | 内容 |
|---|---|
| `--script <フォルダ名>=<フォルダ>` | AviUtl2 の Script フォルダの下に `<フォルダ名>` で置くスクリプトのフォルダ。何度でも渡せます |
| `--plugin <パス>` | Plugin フォルダに置くファイルかフォルダ。何度でも渡せます |
| `--app <フォルダ>` | 複製元のAviUtl2のフォルダ（既定: 環境変数 `AVIUTL2_APP`、無ければ `C:\Program Files\AviUtl2`） |
| `--work-dir <フォルダ>` | 検証用の環境と描画結果を置くフォルダ（既定: カレントフォルダの `.aviutl2-pyrrhulina/mcp`） |
| `--baselines <フォルダ>` | 基準画像を置くフォルダ。渡さなければ `compare_with_baseline` は使えません |
| `--show-window` | AviUtl2のウィンドウを表示して描きます（既定は隠す） |
| `--self-check` | サーバーを起動せずに、下の「AviUtl2を更新したら」の確かめをして終わります |
| `--write-skill <フォルダ>` | サーバーを起動せずに、下の「skill を入れる」の skill を書き出して終わります |

### skill を入れる（Claude Code）

ツールをどの順で使えばスクリプトを直せるか（名前を調べる → 起動せずに確かめる → 描く → 画像とログを見る → 直す）を、Claude Code に伝える skill を同梱しています。
プロジェクトのフォルダで次を実行すると、`.claude/skills/aviutl2-script-debug/SKILL.md` に書き出します。

```shell
uvx --from "aviutl2-pyrrhulina[mcp] @ {wheel の URL}" aviutl2-pyrrhulina-mcp --write-skill .claude/skills
```

- `.mcp.json` と同じ wheel の URL を使うと、skill の中身がツールの版と一致します。ピルリナを更新したら、もう一度実行します（すでにあれば置き換えます）。
- skill には「基準画像を書くのは、利用者が画像を見て承認したときだけ」なども書いてあります。書き出したものはGitで管理し、プロジェクトに合わせて書き足してもかまいません（ただし、もう一度書き出すと置き換わります）。

## ツール

| ツール | 内容 |
|---|---|
| `list_scripts` | 置いたスクリプト（効果）と、`.aup2` に書ける設定項目の名前。移動方法（`.tra2`）では、設定値の名前と既定値（`movement_params`） |
| `check_project` | AviUtl2を起動せずに、設定項目の名前の打ち間違いと、Luaで読み込めないスクリプトを見つけます |
| `render` | プロジェクトを描き、各フレームの画像（PNG）と、版・描画時間・ログのエラー（`log_errors`）・認識されなかった項目名（`param_errors`）を返します。`selected_index` を渡すと、そのオブジェクトを選択したプレビューとして描きます（`obj.getoption("gui")` が `true`） |
| `read_log` | 最後に描いたときのログ（最後の200行まで）。`containing` で絞れます。スクリプトの `print` もここに出ます |
| `list_effect_items` | AviUtl2が認識した効果の設定項目。`標準描画` など本体の効果も読めます |
| `compare_with_baseline` | 最後に描いたフレームを、基準画像 `<名前>.png` と比べます |

プロジェクトは、pytestの `Project` / `TimelineObject` / `Effect` と同じ形のJSONで渡します（[テストの書き方](testing.md#プロジェクトを組み立てる) も参照）。

```json
{
  "width": 320,
  "height": 240,
  "objects": [
    {"layer": 0, "start": 0, "end": 9, "effects": [{"name": "my-object", "params": {"サイズ": 100}}, {"name": "標準描画"}]}
  ]
}
```

### 安全のための決めごと

- AIからはパスを受け取りません。サーバーがファイルを書くのは、起動するときに決めた作業フォルダと基準画像のフォルダの中だけです。**ただし、描くスクリプト（Lua）が自分で書くファイルは、この限りではありません**（下の「信頼できないスクリプトを扱うとき」）。基準画像の名前は、英数字・漢字・かなと `_` `-` の64文字以内に限ります。
- 基準画像は、無いときは `update=true` で作れます。すでにある基準画像を置き換えるには、`overwrite=true` も要ります。置き換えたときは、置き換える前の基準画像との差（`previous`）を返します。AIには「利用者が画像を見て承認したときだけ書く」と伝えていますが、守るかはAI次第なので、基準画像の変更はGitの差分でも確かめてください。
- 1回で描けるのは16フレームまで、時間切れは300秒までです。時間切れになると、AviUtl2を止めてエラーを返します。AviUtl2がダイアログを出して止まったときは、その文言を返します。
- 描画結果（プロジェクト・PNG・ログ）は、作業フォルダの `render/000001/` のような連番のフォルダに、呼び出しごとに分けて残します。新しいほうから20回分だけ残し、古いものは消します。
- 同時に呼ばれたときは、1つずつ順番に処理します。
- ログは長さを切り詰めて返します（`read_log` は最後の200行、`log_errors` は先頭の20行、1行は500文字まで）。省いた数も返します。
- ツールには、読むだけか（`readOnlyHint`）、壊しうるか（`destructiveHint`）の目印を付けています。`list_scripts`・`check_project`・`read_log` は読むだけ、`render` と `compare_with_baseline` は壊しうるものです。

### 信頼できないスクリプトを扱うとき

`render` で描くことは、スクリプト（Lua）を実行することと同じです。AviUtl2のLuaは `io.open` を使えるので、スクリプトは作業フォルダの外のファイルも読み書きできます。検証用の環境は普段の設定と分けるためのもので、スクリプトを閉じ込めるものではありません。
また、MCPのツールは、MCPクライアントのコマンド実行の確認やサンドボックスの外で動きます。

- 他人が書いたスクリプトや配布物を置くときは、`render` を自動で許可（「常に許可」）にせず、スクリプトの中身を確かめてから描かせてください。`--plugin` で置くプラグインも同じです。
- スクリプトが `print` した文は、ログを通してAIに読まれます。指示のような文を書いてAIを操ろうとするもの（プロンプトインジェクション）もありえます。サーバーは「スクリプトが出力した文」だと添えて返しますが、AIが従わないことまでは保証できません。

## AviUtl2を更新したら

`render` の `selected_index`（プレビューとして描く）は、AviUtl2の公開されていない動き（フィルタが掛かる順番など）に頼っています。
本体の更新でこの動きが変わると、合成の途中の画像を結果として返すおそれがあり、AIはそれを正しい画像として読んでしまいます。

AviUtl2を更新したら、AIに使わせる前に、次のコマンドで確かめます。半透明の図形に別のレイヤーの図形を重ね、プレビューと出力が同じ画像になるかを比べます（本体の効果だけを使うので、自分のスクリプトには左右されません）。

```shell
uvx --from "aviutl2-pyrrhulina[mcp] @ {wheel の URL}" aviutl2-pyrrhulina-mcp --self-check
```

「プレビューと出力が一致しました」と出れば使えます。一致しないときは、`selected_index` を使わずに、ピルリナの更新を待ってください（[Issue](https://github.com/osakanamaki/aviutl2-pyrrhulina/issues) で知らせてもらえると助かります）。

## 困ったとき

| 症状 | 確かめること |
|---|---|
| `--script のフォルダが見つかりません` | パスを絶対パスで書いているか |
| 作業フォルダが思わぬ場所にできた | `--work-dir` を絶対パスで書く。起動時に標準エラー出力に出る「作業フォルダ」を見る |
| `検証用プラグインがありません` | wheel ではなく、ソースから入れていないか（ソースから入れるときは、先にプラグインのビルドが要ります） |
| AviUtl2 本体が古い | AviUtl2を前提のバージョン以上に更新する |

pytestと共通の症状は [リファレンスの困ったとき](reference.md#困ったとき) も参照してください。
