# 保存する情報と消し方

[READMEへ戻る](../README.md)

PixHound が残す記録はすべてこの Mac の中にあり、開発者へ送ることはありません。ただし検索と画像の取得のため、検索語は DuckDuckGo へ、画像の取得要求は掲載サイトへ送ります（画像の取得では掲載ページの URL を Referer として付けます）。先方に残るアクセスの記録は、手元のファイルを消しても消えません。

| 情報 | 置き場所 | 消し方・消したときの影響 |
|---|---|---|
| 保存した画像 | 検索ごとに確認した保存先の `collected_YYYY-MM-DD` | Finder で削除します。アプリは自分から消しません（比較画面で「既存画像をゴミ箱へ移す」を選んだ場合と、検索中に保存を取り消した場合を除きます）。 |
| 最近の検索語 | アプリの設定（`~/Library/Preferences/local.PixHound.Public.plist`） | 「最近の検索」の「履歴を消去」か、設定で「最近の検索語を残す」をオフにします。**下の実行記録・URL の記録・専用ブラウザーの Cookie は消えません。** |
| 検索条件・親ディレクトリ・ウィンドーの位置と表示状態 | 同上 | アプリを終了してから `defaults delete local.PixHound.Public` を実行すると、最近の検索語も含めて初期状態に戻ります。 |
| 実行記録（検索語、候補の画像・掲載ページの URL、保存・除外の結果と理由、比較画像） | `~/Library/Caches/PixHound-Public/runs` | 検索1回ごとに1フォルダー。次の検索を始めたとき、最後の更新から30日を過ぎたフォルダーの削除を試みます（削除できなかったものは残ります）。取り消し用・除外した画像のコピー（`undo`・`rejected`）は検索の終了時に削除しますが、強制終了などでは残ることがあります。すぐ消すときは、アプリを終了してからフォルダーを削除します。 |
| 保存済みの記録（画像 URL・保存したパス・SHA256） | `~/Library/Caches/PixHound-Public/indexes/<保存先キー>.json` | 保存先ごとの記録。消すと、保存済みの画像の URL を取得前に省略できなくなります（画像そのものの重複判定は続きます）。 |
| 除外の記録（確認画面で「除外」を選んだ画像の URL、掲載ページの URL・タイトル、除外した日時） | `~/Library/Caches/PixHound-Public/indexes/<保存先キー>.excluded.json` | 設定の「除外の記録を消去」で、すべての保存先の除外の記録だけを消せます。保存済みの記録・画像・フォルダーは変わりません。 |
| 既存画像の走査結果（パス・ハッシュ） | `~/Library/Caches/PixHound-Public/scan-cache` | 消しても、次の検索で保存先を読み直して作り直します。 |
| 専用ブラウザーのプロファイル（Cookie・ログイン状態・Local Storage など） | `~/Library/Caches/PixHound-Public/chrome-profile/windowless` | アプリに同梱したブラウザー専用です。正常終了時は `Cache` と `Code Cache` だけを削除し、Cookie などは残します。消すと認証・アクセス確認をやり直すことがあります。旧版の `chrome-profile/Default` は読み込まず、削除もしません。 |
| 旧版の専用 Chrome のデータ（Cookie・履歴・Local State など） | `~/Library/Caches/PixHound-Public/chrome-profile` 内の `windowless` 以外 | 新しい版では使わず、自動で移行・削除しません。アプリを終了してから、不要なら `windowless` 以外を削除できます。`chrome-profile` 全体を消すと新しいブラウザーの認証状態も消えるので注意してください。 |
| 同時実行を防ぐための空のファイル | `~/Library/Caches/PixHound-Public/runtime.lock` | 中身はありません。アプリを終了していれば削除して構いません。 |

すべてを消すときは、アプリを終了し、`~/Library/Caches/PixHound-Public` フォルダーを削除して、`defaults delete local.PixHound.Public` を実行します。保存した画像は別に残るので、必要に応じて Finder で削除します。キャッシュの場所は設定画面にも表示しています（開発用に `IMAGE_COLLECTOR_CACHE` で変えた場合はその場所）。

アプリを正常に終了すると、検索に使う専用ブラウザーも終了します。専用プロファイルには `logs`（ブラウザーの診断記録）と `crashes`（クラッシュ時のダンプ）が残る場合があり、ページの内容を含む可能性があります。これらもプロファイルと同じ場所にあり、プロファイルを削除すると一緒に消えます。開発者への自動送信は行いません。
