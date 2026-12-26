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

## 初回の検証結果

- `scripts/test.sh`: 成功。原本 Python 122件、adapter Python 225件（3件スキップ）、Swift の構成・通信・停止・ローカライズ・保存先・設定・ウィンドウ復元チェックが通過。
- 掲載元操作のテスト追加後、`test_bridge.py` 88件を再実行して成功。
- `IMAGE_COLLECTOR_TEST_CHROME_HEADLESS=1` で `test_browser_launch.py` を実行して成功（13件、表示モード専用の2件はスキップ）。使い捨てプロファイルの実 Chrome で `--headless`、viewport、sandboxed renderer を確認。
- 最終コードの `scripts/build.sh`: arm64 Release ビルド・署名検証・同梱 Python の import・ローカルパス混入検査が成功。
- 実サイトのエンジン単体チェック: 一般「Mount Fuji Wikimedia Commons」、人物「Albert Einstein」を各1回。一時プロファイル・一時保存先・DuckDuckGo moderate・候補8・保存上限1・ページ内追加0・関連0・プレビューなし。両方ともセーフサーチの標準表示は確認できたが、`figure:has(figcaption a[href])` の待機が10秒でタイムアウトし、候補0・保存0で終了。アクセス確認の検出はなかった。保存まで通過したとは扱わない。
- 実アプリ UI テスト: `scripts/test-live.sh` と専用 Bundle ID でビルド成功。テストランナーが `Timed out while enabling automation mode.` で開始前に失敗。画面上の確認・保存の実サイトテストは未実施。

## 候補取得タイムアウトの調査と修正

同日の再開作業。ユーザーの指示どおり、以下を区切りに再び途中保存。

- 使い捨てプロファイルで「Albert Einstein」を1回検索して再現。セーフサーチの表示を取得できても、実際のページ本文には日本語のアクセス確認とチャレンジのタイルが表示され、検索結果の `figure` は0件だった。
- 原本のアクセス確認用パターンに、その日本語の説明文が含まれていない。また最初の候補待機がアクセス確認の再チェックより先にあるため、検索準備後に確認画面が現れると、候補待機のタイムアウトになり得る。初回の「アクセス確認の検出はなかった」は、確認画面が出ていなかった証拠にはならない。
- サイトがアクセス確認を要求した理由（画面なし実行、一時プロファイル、通信環境等）は未確定。通常アプリのユーザープロファイルを読み込む比較はしていない。
- `headless_search.py` を追加し、画面なし試作でだけ有効にした。原本の既存チェックに加えて描画済みの日本語説明・表示中のチャレンジタイルを検出する。候補取得で例外が起きた直後にも画面を確認し、確認が必要なら既存のローカライズ済み停止通知を出す。通常の例外はそのまま返す。
- 原本の候補生成をそのまま呼び、画像と掲載元の対応・氏名照合・候補上限・既知URL・セーフサーチは変更していない。確認画面への解答・回避・自動再試行・通常モードへの自動移行は行わない。
- 新規テスト9件（うち自作ページを使った実 Chrome テスト8件）が成功。日本語・英語・言語に依存しないタイル表示・遅れて現れる確認・非表示タイルの誤検出防止・通常タイムアウトとページ終了時の例外保持・候補の引き渡し・表示モードのチェック維持を検証。外部通信は遮断した。
- 修正後に実サイトをもう1回確認し、画像候補のタイムアウトではなく `error` と `finished` の中断理由でアクセス確認が必要と通知され、確認入力を待たずに Chrome を正常終了できた。画像保存は0件で、実画像の検索→確認→保存の成功確認は引き続き未完了。
- `scripts/test.sh`: 原本 Python 122件・adapter Python 235件（3件スキップ）と全 Swift チェックが成功。arm64 Release ビルド・署名検証・同梱 Python の import・ローカルパス混入検査も成功。ビルド成果物に追加モジュールが含まれることを確認。
- 前回の macOS UI テスト開始失敗は今回の調査対象に含めず、未解決のまま。

## 再開時の作業

1. アクセス確認が必要なときにだけ表示モードを開き、ユーザーが手動で確認できる流れを検討する。試作では現在、正しい説明を出して停止するところまで。
2. macOS の UI テスト開始失敗を切り分け、人物・一般とも実サイトの検索→確認→保存を確認する。アクセス確認が出たら手動対応が必要な状態として報告する。
3. 本採用する場合は、設定と画面文言、停止・再開・ページ送りを検証する。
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
