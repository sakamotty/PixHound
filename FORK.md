# PixHound の公開版

PixHoundPrivate のソーススナップショット `442d7dc011dd07e2b399ab10d3470645653428e0` から派生した DDG 専用版です。MIT License と著作権表示を維持しています。元リポジトリの Git 履歴やローカルデータは含めていません。

| 項目 | 公開版 | 非公開版 |
|---|---|---|
| 表示名 | PixHound | PixHoundPrivate |
| Bundle ID | `local.PixHound.Public` | `local.PixHound` |
| キャッシュ | `~/Library/Caches/PixHound-Public` | `~/Library/Caches/PixHound` |
| 検索元 | DuckDuckGo のみ | Google / DuckDuckGo |

設定・検索履歴・保存／除外の URL 記録・実行ロック・Chrome プロファイルを共有しません。画像の保存先は検索前に確認します。両アプリで同じ画像フォルダーを選んだ場合、そのフォルダー内の画像はそれぞれの重複照合対象になります。画像フォルダーへの同時書き込みは避けてください。

`ImageCollector/Resources/Engine/upstream` は変更していない基準ソースです。Google の実装・回帰テストが比較用に残っていますが、公開アプリの検索元には使いません。公開版の起動は `runtime.sh` → `bootstrap.py` → `bridge.py` です。DDG 制約は adapter の引数解析で適用します。
