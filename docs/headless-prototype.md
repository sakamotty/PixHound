# 画面なし実行の試作・中断記録

2026-12-26。ユーザーの「試作から進め、区切りで一度止める」という指示による途中保存。
ブランチは `codex/headless-prototype`。main へのマージ、push、通常アプリの更新は行っていない。

## 実装済み

- `IMAGE_COLLECTOR_HEADLESS=1` を開発用の切り替えとして追加。未指定時の起動方法は維持。
- adapter の専用 Chrome 起動ラッパーで `headless=True` と 1440×900 の viewport を指定し、最大化指定を外す。Chrome のサンドボックスは維持。
- 画像確認・比較・保存・除外は既存のアプリ内処理を使用。
- 画面なし実行中の認証・アクセス確認は、日英の説明を出して終了。隠れた画面で手動操作を待たない。自動的に表示モードへ移行する処理は未実装。
- 「掲載元」操作をユーザーが選んだ場合だけ、既定のブラウザーで掲載元を開く。
- upstream は変更していない。Chrome のインストール依存は残る。

## 検証結果

- `scripts/test.sh`: 成功。原本 Python 122件、adapter Python 225件（3件スキップ）、Swift の構成・通信・停止・ローカライズ・保存先・設定・ウィンドウ復元チェックが通過。
- 掲載元操作のテスト追加後、`test_bridge.py` 88件を再実行して成功。
- `IMAGE_COLLECTOR_TEST_CHROME_HEADLESS=1` で `test_browser_launch.py` を実行して成功（13件、表示モード専用の2件はスキップ）。使い捨てプロファイルの実 Chrome で `--headless`、viewport、sandboxed renderer を確認。
- 最終コードの `scripts/build.sh`: arm64 Release ビルド・署名検証・同梱 Python の import・ローカルパス混入検査が成功。
- 実サイトのエンジン単体チェック: 一般「Mount Fuji Wikimedia Commons」、人物「Albert Einstein」を各1回。一時プロファイル・一時保存先・DuckDuckGo moderate・候補8・保存上限1・ページ内追加0・関連0・プレビューなし。両方ともセーフサーチの標準表示は確認できたが、`figure:has(figcaption a[href])` の待機が10秒でタイムアウトし、候補0・保存0で終了。アクセス確認の検出はなかった。保存まで通過したとは扱わない。
- 実アプリ UI テスト: `scripts/test-live.sh` と専用 Bundle ID でビルド成功。テストランナーが `Timed out while enabling automation mode.` で開始前に失敗。画面上の確認・保存の実サイトテストは未実施。

## 再開時の作業

1. DuckDuckGo の候補取り出しがタイムアウトした原因を切り分ける。画面なし固有か、サイトの表示構造・読み込み・実行環境によるものかは未確定。検索条件・氏名照合・画像と掲載元の対応確認は維持する。
2. macOS の UI テスト開始失敗を切り分け、人物・一般とも実サイトの検索→確認→保存を確認する。
3. 本採用する場合は、認証時に表示モードへ切り替える要否、設定と画面文言、停止・再開・ページ送りを検証する。
4. 今回の途中保存に対して、完了時の main マージ・push・通常アプリ更新・ブランチ削除を実行しない。

## 再実行

通常アプリの設定を使わず、既存のテスト用 Bundle ID のガードを維持する。

```sh
./scripts/build.sh
./scripts/test.sh
IMAGE_COLLECTOR_TEST_CHROME_HEADLESS=1 build/PixHound.app/Contents/Resources/Python/bin/python3 -B -m unittest discover -s Tests -p test_browser_launch.py -v
./scripts/test-live.sh \
  -only-testing:ImageCollectorUITests/LiveSearchTests/testHeadlessLiveGeneralSearch \
  -only-testing:ImageCollectorUITests/LiveSearchTests/testHeadlessLivePersonSearch
```

テスト用画像・プロファイル・実行記録・xcresult はコミットしていない。
