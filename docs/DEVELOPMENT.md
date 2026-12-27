# 開発・ビルド・検証

[READMEへ戻る](../README.md)

以下のコマンドは、リポジトリのルートで実行します。利用者向けのインストールにはXcodeやPythonの準備は不要です。

## Xcode で開く

`PixHound.xcodeproj` を開き、スキーム **ImageCollector**、実行先 **My Mac** で実行します。macOS 14 以降が対象です。追加の Swift パッケージはありません。配布する dmg と同じく ad hoc 署名で、公証は受けていません。

```bash
open PixHound.xcodeproj
./scripts/build.sh          # この Mac のアーキテクチャ。./scripts/build.sh x86_64 で Intel 版
open build/PixHound.app
```

ブラウザーも Python もアプリに同梱するため、別途インストールする必要はありません。

ビルドの途中で [scripts/python-runtime.sh](../scripts/python-runtime.sh) が、[python-build-standalone](https://github.com/astral-sh/python-build-standalone) の CPython（版とハッシュは [python-runtime.env](../scripts/python-runtime.env)）と、Pillow 13.0.0・Playwright 1.65.3（[ハッシュ付きの固定](../scripts/python-requirements-arm64.txt)）をアプリの `Contents/Resources/Python` に組み込みます。取得物はハッシュを照合して `.build/python-runtime` に置くので、ネット接続が要るのは初回のビルドだけです。Tk・テスト・pip などは除き、中の実行ファイルとライブラリを1つずつ ad hoc 署名してからアプリ全体を署名します。Xcode は文言ファイルの一部や同梱の Python だけが変わったときにアプリを署名し直さないので、最後のビルド手順「Re-sign changed bundle」が署名を検証し、古ければ Xcode と同じ設定で署名し直します（ad hoc 署名のときだけ。作り直したばかりで未署名のライブラリがあれば、先にそれを署名します）。第三者のライセンスは `Contents/Resources/Licenses` に集め、設定画面の「ライセンスを表示」から開けます。

同梱の Python はアーキテクチャごとに違うので、1回のビルドで作れるのは arm64 か x86_64 のどちらか一方です（Xcode の Debug は実行中の Mac に合わせます。Release を Xcode から直接ビルドする場合は `ARCHS` を1つにします）。Python・Pillow・Playwright を更新するときは、`python-runtime.env` と `python-requirements-*.txt` の版とハッシュを書き換えてビルドし直します。

エンジンは同梱の Python に `-E -s -B` を付けて起動します（利用者の Python の環境変数とユーザー site-packages を無視し、アプリの中に書き込まない）。非公開版の `~/Library/Caches/PixHound` にはアクセスせず、公開版専用の設定・Chrome プロファイルを新しく作ります。


## 名前・文言・Bundle ID

- アプリの表示名と製品名は [Configuration/Branding.xcconfig](../Configuration/Branding.xcconfig) の `APP_DISPLAY_NAME` だけで変更します。Info.plist がこの値を参照し、ウィンドーやサイドバーは `AppIdentity` 経由で読み取ります。
- 固定の画面文言は日本語の [Localizable.strings](../ImageCollector/Resources/ja.lproj/Localizable.strings) と英語版の [Localizable.strings](../ImageCollector/Resources/en.lproj/Localizable.strings) に置き、キーと書式を揃えます。macOS の「優先する言語」の順に従って日本語か英語を選び、どちらも当てはまらなければ日本語で表示します。Swift と Python のアダプターが同じリソースを使い、アプリが表示中の言語をアダプターに伝えます。
- 取得先の文章・移植元エンジンの診断/確認メッセージは実行時の内容として表示し、互換性のため原本を保持します。英語表示では、原本エンジンが組み立てて画面に出す文（確認画面と認証確認の説明文、実行記録、除外理由、終了時の警告、エラー）を表示用に英訳します（原本の文と完全に一致したときだけ）。掲載情報の根拠・題名・URL など取得先の文、OS や通信ライブラリが返すエラーの詳細、記録ファイル（`results.json`）の内容は元のままです。一般キーワードの検索では、原本の人物向けの開始時の注意文の代わりに、一般検索向けの注意文を表示します（日本語・英語とも）。原本の文と照合するキーは全言語で日本語のまま使います。
- ソースフォルダー・Swift モジュール・ターゲット・スキームは `ImageCollector`。リポジトリと `.xcodeproj` のファイル名は現行のブランド名を維持していますが、アプリ名を変える際に改名する必要はありません。
- `APP_BUNDLE_IDENTIFIER` は `local.PixHound.Public` で確定しています。Debug/Release 共通の設定を一か所で参照します。設定やアプリの同一性を保つため、今後は変更しません。
- `APP_CACHE_DIRECTORY` は初版の保存領域を示す固定値です。ブランド変更時も変更せず、Chrome の認証・設定や保存・除外の記録を保持します。非公開版の `local.PixHound` とは別の UserDefaults を使います。


## 検証

```bash
./scripts/build.sh   # テストはビルドしたアプリの中の Python を使います
./scripts/test.sh
# 別の検証用 Python を指定する場合
IMAGE_COLLECTOR_TEST_PYTHON=/path/to/venv/bin/python ./scripts/test.sh
```

移植元の122件の回帰テスト、ネイティブ確認へのアダプターのテスト、実際のパイプを使う保存/重複/終了テスト、Swift の既定値・引数・イベント復号・プロセス通信を検証します。Chrome / Vision の実機テストは、それらを実行できる通常の macOS 環境で行ってください。GUI の初期画面と設定画面に加え、実サイトの検索から保存までを検証する UI テストも用意しています。検索サービスの認証状態・画面変更により、手動確認が必要になる場合があります。

専用Chromeの実機確認は任意で実行します（使い捨てのプロファイルと空白ページだけを使います）。

```bash
# サンドボックス付きで起動しているか
IMAGE_COLLECTOR_TEST_CHROME_SANDBOX=1 build/PixHound.app/Contents/Resources/Python/bin/python3 -B -m unittest discover -s Tests -p 'test_browser_launch.py'
# ウィンドーの位置・サイズの復元
IMAGE_COLLECTOR_TEST_CHROME_WINDOW=1 build/PixHound.app/Contents/Resources/Python/bin/python3 -B -m unittest discover -s Tests -p 'test_browser_launch.py'
```

配布する dmg は ad hoc 署名で、Developer ID 署名・公証はしていません。Python は同梱しています。リリースの作り方は [RELEASING.md](../RELEASING.md) を参照してください。


## 構成

`ImageCollector/` が SwiftUI アプリ、`Resources/Engine/bridge.py` が JSON-lines の入出力、`upstream/` が変更していない CLI と回帰テストです。`bootstrap.py` が実行ロック、同梱 Python の確認、停止の受け渡しを担います。`Tests/` には追加の互換性・一般検索・通信検証を置いています。


## 実アプリでの通し検証

```bash
./scripts/test-live.sh
```

Xcode の UI テストで実アプリの設定、保存先確認、キャンセル、実サイトの DuckDuckGo 検索、画像確認、保存、再起動後の設定保持を操作します。一般検索（Mount Fuji Wikimedia Commons）と人物検索（Albert Einstein）で各1枚保存し、実寸・保存先・元データの SHA256 を検証します。

このテストはネット接続と同梱ブラウザーを使います。専用のテスト用 Bundle ID でビルドするため、通常のアプリ設定や公開用 Bundle ID を変更しません。テスト用アプリは同梱の Python を使い、専用ブラウザーのプロファイル・画像・実行記録は `/private/tmp/ImageCollector-public-live-check` に置き、通常のアプリの認証情報や画像をコピーしません。UI テストの記録は Xcode の `.xcresult` に残ります。通常の `scripts/test.sh` では実サイトへ検索しません。

移植元では DuckDuckGo で一般画像・人物画像を実際に保存できたことを確認しています。配布用 dmg は RELEASING.md の手順で検証します。認証の自動解答や制限回避は実装していません。


## 重複判定と比較画面の再現テスト

```bash
./scripts/test-duplicates.sh
```

自作画像で、既存画像との完全一致、サイズ・圧縮違いの目視比較、除外済み画像の大きい版の再比較、比較後の保存・除外、今回保存した画像との完全一致を実アプリで検証します。検索・掲載元・ダウンロードの入力だけを検証用データに置き換え、既存スキャン・重複判定・比較画像生成・JSON通信・GUIは実際の処理を使います。Chromeや実サイトへはアクセスしません。

テスト用Bundle IDと `/private/tmp/ImageCollector-public-duplicate-review-check` だけを使い、通常アプリの画像・設定・認証情報には触れません。Python は `scripts/test.sh` と同じもの（既定はビルドしたアプリの中）を使い、環境変数 `IMAGE_COLLECTOR_PYTHON` で検証用データの入口に差し替えます。比較画面のウィンドウだけのスクリーンショットを `.xcresult` に記録します。

英語の画面で確かめるときは、`IMAGE_COLLECTOR_UI_LANGUAGE=en ./scripts/test-duplicates.sh` で実行します。確認画面の説明文が英訳されていることも検証します。


## 同梱ソフトのライセンス


[MIT License](../LICENSE) です。同梱している移植元のエンジン（`ImageCollector/Resources/Engine/upstream`）も同じ作者のもので、同じライセンスで公開しています。

アプリに同梱している CPython（PSF-2.0。python-build-standalone が組み込んだ OpenSSL などのライブラリを含む）、Pillow（MIT-CMU。画像ライブラリを含む）、Playwright（Apache-2.0。Node.js を含む）、greenlet（MIT・PSF-2.0）は、それぞれのライセンスに従います。全文はアプリの `Contents/Resources/Licenses`（設定画面の「ライセンスを表示」）と dmg に入れています。

## 同梱ブラウザー

`scripts/browser-runtime.sh embed` が、`scripts/browser-runtime.env` の Electron 公式アーカイブを SHA256 で照合し、`Contents/Frameworks/Browser.app` に組み込みます。`scripts/embed-browser.py` が親アプリの Bundle ID から専用の ID を作り、補助プロセスを含む実行ファイル・framework・app を内側から ad hoc 署名します。起動は署名対象の `Resources/app/main.js` で行い、開発用の default_app は同梱しません。ライセンス全文は `Contents/Resources/Licenses/Browser`、版・アーキテクチャ・元アーカイブのハッシュは `BrowserRuntime.json` に記録します。起動時の取得やインストールはありません。

[Electron の手動パッケージング](https://www.electronjs.org/docs/latest/tutorial/application-distribution)に従って実行環境と補助プロセスの識別子を分離します。ad hoc 署名・公証なしという配布方針は維持し、Gatekeeper を含むダウンロード版の確認は RELEASING.md の手順で別途行います。

`IMAGE_COLLECTOR_BROWSER_EXECUTABLE` は開発・テストで実行環境を上書きする場合だけ使います。通常アプリは設定なしで同梱版を使います。ソース単体の旧 Chrome / headless の比較コードは検証用に残しますが、通常アプリの入口では選びません。

`scripts/test-live.sh --prepare-windowless` で専用 ID のアプリを準備すると、Finder から開いても同梱版を使います。`Tests/test_embedded_browser.py` は `IMAGE_COLLECTOR_TEST_APP` にその検証用アプリを指定して実行でき、署名・ライセンス・補助プロセスの ID・実行環境の上書きなしの起動を確認します。通常 ID のアプリでは起動するテストを行わないガードを維持します。
