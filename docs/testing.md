# テストの書き方

[README](../README.md) の最短手順の続きです。

- [プロジェクトを組み立てる](#プロジェクトを組み立てる)
- [描画する](#描画する)
- [ログを検査する](#ログを検査する)
- [全フレームを基準画像と比べる（スナップショット）](#全フレームを基準画像と比べるスナップショット)
- [特定の画像を基準画像と比べる](#特定の画像を基準画像と比べる)
- [描画結果を目で確かめる](#描画結果を目で確かめる)
- [AviUtl2を起動するテストだけを除く](#aviutl2を起動するテストだけを除く)
- [テストを速くする](#テストを速くする)

## プロジェクトを組み立てる

テストでは、AviUtl2のプロジェクト（`.aup2`）をPythonで組み立てます。

```python
from aviutl2_pyrrhulina import Effect, Project, TimelineObject

text = TimelineObject(
    0,  # レイヤー
    0,  # 開始フレーム
    29,  # 終了フレーム
    [
        Effect("テキスト", {"テキスト": "Hello"}),  # オブジェクト
        Effect("my-effect", {"強さ": "50.00"}),  # フィルタ効果
        Effect("標準描画"),  # 描画
    ],
)
project = Project(640, 360, [text])
```

- 効果は、AviUtl2のオブジェクト設定ダイアログと同じ順（オブジェクト → フィルタ効果 → 標準描画）に並べます。
- 効果の名前と項目名・値は、AviUtl2で保存した `.aup2` に書かれているものをそのまま使います。スクリプトの効果の名前は、拡張子を除いたファイル名です（`my-effect.anm2` なら `my-effect`）。1つのファイルに複数のスクリプトをまとめたファイル（`@まとめ.anm2`）では「節の名前@ファイル名」（`one@まとめ`）です。
- 省略した項目は、AviUtl2が既定値で補います。
- フレームレートは `Project(..., rate=30, scale=1)` で指定します（`rate / scale` fps）。

### `.aup2` から名前と値を調べる

AviUtl2でオブジェクトを作って保存し、`.aup2` をテキストエディタで開くと、次のように書かれています。

```ini
[0.0]
effect.name=テキスト
テキスト=Hello
[0.1]
effect.name=標準描画
X=0.00
```

`effect.name` の値が `Effect` の名前、その下の行が項目です。

### 項目名の打ち間違い

AviUtl2は、知らない項目を無視して既定値で描きます。項目名を打ち間違えると、テストは通るのに何も試していない、ということが起き得ます。
そこで、置いたスクリプト（`aviutl2_scripts` や配布物から置いたもの）の効果に、設定行（`--track@...` など）に無い項目名を渡すと、`render` はAviUtl2を起動する前に `ValueError` で失敗します。

```text
ValueError: レイヤー 0 の効果 my-effect に項目「強さ」はありません。あるのは: 大きさ、色
```

- 項目名は設定行の項目名そのものです（`--track@size:サイズ,...` なら `サイズ`）。`グループ::名前` のような項目名は `::` を含めたまま、`--colorlist@` は最初の項目名（`|` の前）、`--data@pos:8` は `data.pos` です。
- 本体の効果（図形・標準描画など）、同じ名前のスクリプトが複数あるもの、旧形式の `--dialog:`・`--param:`（移動方法の `.tra2` のものを除く）や知らない設定行を含むスクリプトは、起動する前には確かめません（すぐ下のとおり、描いた後に確かめます）。`--TODO:` のように「`--` の直後に英字と `:`」で始まるコメントも、知らない設定行に当たります。
- 項目を渡したのに確かめを省いたときは、どの行のせいかを警告で知らせます（pytest の warnings summary に出ます）。コメントは `-- TODO:` のように `--` の後に空白を入れると、設定行とみなされません。
- わざと知らない項目を渡すときは、`render(..., check_params=False)` にします。起動する前と描いた後の、両方の確かめを省きます。

描いた後には、本体の効果も含めたすべての効果を、AviUtl2が実際に認識した設定項目で確かめ直します。AviUtl2が認識していない項目名を渡していると `ValueError` で失敗します。効果の名前そのものをAviUtl2が知らないときは `AviUtl2Error`（`effect not found`）になります。

```text
ValueError: レイヤー 0 の効果 標準描画 に、AviUtl2 が認識した項目「透明率」はありません。あるのは: X、Y、Z、…、透明度、合成モード
```

AviUtl2が認識した項目は `result.effect_items` で見られます（`.aup2` に書く項目名と種別）。

### トラックバーを動かす（中間点）

移動するトラックバーの値は、`.aup2` と同じく「開始,終了,移動方法,設定」の形で書きます。
中間点があるときは `midpoints` にフレーム番号を指定し、値を「開始, 各中間点, 終了」の順に並べます。

```python
square = Effect("my-object", {"サイズ": "20.00,100.00,60.00,直線移動,0"})
obj = TimelineObject(0, 0, 20, [square, Effect("標準描画")], midpoints=[10])
```

移動方法のスクリプト（`.tra2`）が `--param:` で設定値を持つときは、後ろに `|` で区切って、定義した順に並べます。省くと既定値になります。

```python
# かんたんサイコロ.tra2 に --param:最小,0 / --param:最大,100 などがあるとき
Effect("標準描画", {"X": "0.00,0.00,かんたんサイコロ,0|-300,300,1,0"})
```

## 描画する

```python
result = aviutl2.render(project, frames=[0, 15, 29])
result.images[15]  # Pillow の画像（RGBA）
```

- 1回の呼び出しで、AviUtl2を1回起動し、指定したフレームをすべて描画します。
- 描画の制限時間は60秒です。重いスクリプトは `timeout=120` のように延ばします。
- 描画結果は、透明な部分を含むRGBAの画像です。

画像の中身を直接検査することもできます。

```python
assert result.images[0].getbbox() == (110, 70, 210, 170)  # 描かれた範囲
assert result.images[0].getpixel((160, 120)) == (40, 140, 210, 255)
```

フレームごとの描画時間（ミリ秒）は `result.render_ms` で取れます。証跡の一覧にも表示されます。
時間はPCや負荷で大きく変わるので、絶対値ではなく比（1回目と2回目など）で比べます。

```python
assert result.render_ms[10] < result.render_ms[0] * 0.5  # 2回目以降は使い回しで速い
```

### ケースをまとめて描く

テストの時間のほとんどはAviUtl2の起動です。1フレームで確かめられるケースは、`render_cases` で1回の起動にまとめて描きます。
parametrize で1ケースずつ `render` を呼ぶと、ケースの数だけ起動します。

```python
def square(size):
    return [Effect("my-object", {"サイズ": f"{size}.00"}), Effect("標準描画")]


def test_sizes(aviutl2):
    result = aviutl2.render_cases({"small": square(20), "large": square(100)}, width=320, height=240)

    widths = {case_id: image.getbbox()[2] - image.getbbox()[0] for case_id, image in result.images.items()}
    assert widths == {"small": 20, "large": 100}
    aviutl2.assert_snapshot(result)  # 基準画像は <テスト名>/small.png、large.png
```

- ケースは並べた順に、1つのオブジェクトをレイヤー0に1フレームずつずらして置きます（ケース i はフレーム i だけ）。効果の並びはそのまま使うので、標準描画などは自分で含めます。
- 期待と結果は `{ケースid: 値}` の辞書で比べると、失敗したときにどのケースかが分かります。
- 証跡の一覧では、フレームごとにケースidが表示されます。`assert_snapshot` の基準画像もケースidで決まるので、ケースを足したり並べ替えたりしてもずれません。
- **Luaの状態がケースをまたいで残ります。** 同じ起動の中で描くので、前のケースで作ったグローバル変数や、`package.loaded` に置いた表などが、次のケースに引き継がれます。
  - 前のケースが状態を用意したおかげで通る、ということが起きます。そのケースだけを描くと失敗するのに、まとめて描くと通ってしまいます。ケースを足したり並べ替えたりすると、ほかのケースの結果が変わることもあります。
  - 前の描画の結果によって次の描画の結果が変わるスクリプト（描いた回数を数える、前の値を覚えて使う、など）では、`render_cases` を使わず、ケースごとに `render` で描きます。`render` は描画のたびにAviUtl2を起動し直すので、状態は残りません。
  - キャッシュのように、同じ入力なら結果が変わらない状態だけなら、`render_cases` で描けます。ただし、キャッシュを作る処理（初めて描くときの動き）を通るのは、その入力を最初に使うケースだけです。確かめたいケースには、ほかのケースと違う入力を使います。

### 選択中のオブジェクトとして描画する（`obj.getoption("gui")`）

`render` は、動画の出力と同じ扱いで描画します。そのため、スクリプトの `obj.getoption("gui")` は常に `false` です。

`gui` が `true` になるのは、AviUtl2でそのオブジェクトを**選択していて**（オブジェクト設定ウィンドウに表示されていて）、**プレビューとして**描かれるときです。
選択中だけ補助線や案内を出すスクリプトは、`selected` に選択するオブジェクトを渡して確かめます。

```python
guide = TimelineObject(0, 0, 9, [Effect("my-object"), Effect("標準描画")])
project = Project(640, 360, [guide])

selected = aviutl2.render(project, frames=[0], selected=guide)  # guide の gui が true
output = aviutl2.render(project, frames=[0])  # 出力と同じ（gui は false）
```

- `selected` には、`project` の `objects` に含まれるオブジェクトを渡します。`gui` が `true` になるのはそのオブジェクトだけです。
- プレビューの画像を受け取るため、ピルリナはプロジェクトの一番下に、目印の小さな図形とフィルタオブジェクト（`pyrrhulina capture`）を足します。どちらも描画結果には写りません。証跡の `project.aup2` には、足したあとのプロジェクトが残ります。
- 足したオブジェクトは、シーンの最後より1フレーム長くなります。シーンの長さを読むスクリプトでは、そのぶん値が変わります。
- `gui` を使わないスクリプトなら、描画結果は `selected` を渡さないときと同じです（半透明の部分は、変換の丸めで1違うことがあります）。

## ログを検査する

スクリプトの `print` は、ログに「`[SCRIPT] [スクリプト名] 本文`」の形で出ます。

```python
assert result.log_lines("[SCRIPT] [my-object] size=100")
```

- プレビュー表示のためにも描画が走るので、同じ行が複数回出ることがあります。回数は当てにしないでください。
- ログ全体は `result.log` で読めます。

### スクリプトのエラー

スクリプトがエラーになっても、AviUtl2は止まらず、何も描画しないだけになります。
見落とさないよう、ログにエラーがあると `render` は `AviUtl2Error` で失敗します。

起きると分かっているエラーは、その行に含まれる文字列を `ignore_log_errors` に渡して除外します。

```python
# 画像ファイルが無いときのエラーだけを除外する（他のエラーでは失敗する）
aviutl2.render(project, [0], ignore_log_errors=["ImageService::canLoadFile"])
```

エラーになること自体を検査するときは、`pytest.raises` を使います。

```python
with pytest.raises(AviUtl2Error, match="script exception"):
    aviutl2.render(project, [0])
```

### 読み込めないスクリプト（起動する前に確かめる）

構文エラーや、設定項目と本文の最上位の `local` を合わせて200個という上限は、AviUtl2では描画したときのログにしか出ません。
ピルリナは、検証用の環境を作った直後に、置いたスクリプトをAviUtl2に同梱のLua（`luaJIT.dll`、`--script:lua` なら `lua.dll`）で読み込んでみます。
読み込めないスクリプトがあると、AviUtl2を起動する前に `ScriptLoadError` で止めます（AviUtl2を使うテストは、すべて同じ理由でエラーになります）。

```text
ScriptLoadError: AviUtl2 が読み込めないスクリプトがあります:
my-script-dev/my-effect.anm2:3: unexpected symbol near 'if'
```

- AviUtl2と同じく、設定項目を `local 変数名=値;` として1行目の前に差し込んでから読み込みます。行番号は元のファイルと同じです。
- 読み込む（コンパイルする）だけで実行はしないので、実行時のエラー（`nil` の参照など）は、描画しないと分かりません。
- 64ビットのPythonが必要です。Luaを読み込めないときは、警告を出してこの検査だけを省きます。
- 読み込めるはずのスクリプトで止まるとき（差し込み方がAviUtl2と違っていたときなど）は、`--aviutl2-skip-script-check` でこの検査を省けます。

## 全フレームを基準画像と比べる（スナップショット）

`assert_snapshot` は、描画した全フレームを、テスト名から自動で決まる基準画像と比べます。
一度目で確かめた描画結果を正解として残し、スクリプトを変えた前後のデグレを見つけるのに使います。

```python
def test_my_object(aviutl2):
    result = aviutl2.render(project, frames=[0, 5, 10])
    aviutl2.assert_snapshot(result)  # 3フレームとも基準画像と比べる
```

- 基準画像は `<テストファイルのフォルダ>/baselines/<テストファイル名>/<テスト名>/frame_00005.png` に置かれます。場所は `aviutl2_baselines` fixture を上書きすると変えられます。
- 一致しないフレームがあっても途中で止めず、一致しなかったフレームをまとめて報告します。
- 1つのテストで何度も描画して比べるときは、`assert_snapshot(result, name="after_move")` のように名前を付けて区別します（`<テスト名>/after_move/` の下に置かれます）。
- 少しの違いを許すときは `tolerance` に、各画素・各チャンネルで許す差（0〜255）を指定します。
- 完全に透明な画素は、色が違っていても同じとみなします。

### 基準画像を書き込む

基準画像は自動では作りません。描画結果を[目で確かめて](#描画結果を目で確かめる)から書き込みます。

```shell
pytest --aviutl2-update-baselines                       # 実行したテストすべて
pytest -k test_my_object --aviutl2-update-baselines     # 確かめたテストだけ
```

- テストの名前を変えたり消したりしても、古い基準画像は自動では消えません。
- AviUtl2本体を更新すると、スクリプトを変えていなくても描画結果が変わり、一致しなくなることがあります。
- 基準画像を書き込むとき、描画したAviUtl2の版を基準画像のPNGのテキスト情報（`aviutl2-version`）に記録します。一致しなかったとき、記録した版と今の版が違えば、エラーの文と[証跡の一覧](#描画結果を目で確かめる)に「基準画像は AviUtl2 2.1.17 (2011700) で作成、今は 2.1.20 (2012000) です」と出します。スクリプトの変更のせいか、本体の更新のせいかを見分ける手がかりにします。
- `assert_matches` では、そのテストで最後に描画したときの版を使います。

## 特定の画像を基準画像と比べる

比べる画像と基準画像のパスを自分で決めたいとき（特定のフレームだけ比べる、複数のテストで同じ基準画像を使うなど）は、`assert_matches` を使います。

```python
from pathlib import Path

BASELINES = Path(__file__).parent / "baselines"


def test_last_frame(aviutl2):
    result = aviutl2.render(project, frames=[29])
    aviutl2.assert_matches(result.images[29], BASELINES / "last_frame.png")
```

基準画像の書き込み（`--aviutl2-update-baselines`）と `tolerance` は、`assert_snapshot` と同じです。

## 描画結果を目で確かめる

テストが終わると、`.aviutl2-pyrrhulina/evidence/index.html` ができます（パスはpytestの結果の最後に表示されます）。
ブラウザで開くと、今回実行したテストの描画結果を一覧できます。pytestの検査では判定しにくい絵柄の確認に使います。

- 失敗したテストが先頭に並びます。
- 基準画像と比べたテストは、一致したときも「基準画像／今回／差分」を並べて表示します。差分は、許容を超えた画素が白になります。
- 透明な部分は市松模様で表示されます。
- 2フレーム以上描画したテストは、動きを見られるようアニメーション（`frames.webp`）も表示します。フレーム番号の間隔どおりの時間で再生します。
- 載るのは今回実行したテストだけです。
- 前回までの証跡のうち、今回集めたどのテストのものでもないフォルダ（テストの名前を変えた、ケースを減らした、など）は、絞り込まずに全テストを実行したときに消えます。`-k`・`-m`・`--lf`・`--ignore` やファイルの指定で絞り込んだとき、ルート以外のフォルダから実行したときは消さず、一覧の最後に「今回は実行していないテストの証跡」として名前だけ載せます。

テストごとの証跡（描画したフレーム・使ったプロジェクト・AviUtl2のログ・差分）は、テストの成否に関係なく `.aviutl2-pyrrhulina/evidence/<テスト名>/` に残ります。
1つのテストで何度も描画したときは、最後の描画結果が残ります。

## AviUtl2を起動するテストだけを除く

AviUtl2を起動するテスト（`aviutl2` fixture を使うテスト）には、`aviutl2` マーカーが自動で付きます。

```shell
pytest -m "not aviutl2"   # AviUtl2を起動しないテストだけ
pytest -m aviutl2         # AviUtl2を起動するテストだけ
```

## テストを速くする

ケースをまとめて描く（[`render_cases`](#ケースをまとめて描く)）ほかに、並列に実行できます。

```shell
pytest -n 4    # 並列に実行する（pytest-xdist）
```

連番まとめ（43テスト）では、35秒が `-n 4` で16秒になりました。

AviUtl2を起動したまま、テストをまたいで使い回す形は採っていません。Luaの状態がテストをまたいで残り、書き換えたスクリプトも読み直されないため、テストの結果を取り違えるおそれがあるからです（[#31](https://github.com/osakanamaki/aviutl2-pyrrhulina/issues/31)）。

### 並列に実行する（`-n`）

[pytest-xdist](https://pypi.org/project/pytest-xdist/) を入れると、`-n <数>` で並列に実行できます。

- 検証用の環境は、ワーカーごとに `.aviutl2-pyrrhulina/app-gw0` のように分けて作ります。
- 証跡の一覧（`index.html`）は、全ワーカーの分をまとめて1つ作ります。
- 4〜8で速くならなくなります（16スレッドのCPUで計測）。AviUtl2のウィンドウが同時にいくつも開きます。
