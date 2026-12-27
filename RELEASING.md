# リリースの作り方

dmg はリポジトリに入れず、GitHub Releases に添付します（Git の履歴にバイナリをためないため）。アプリには Python とブラウザーを同梱しているので、dmg はアーキテクチャごとに作ります（`PixHound-arm64.dmg`、`PixHound-x86_64.dmg`）。x86_64 版は Intel の Mac で手順4まで確かめられたときだけ添付します。

1. バージョンを上げる：`PixHound.xcodeproj` の `MARKETING_VERSION`（表示するバージョン。例 1.0.0）と `CURRENT_PROJECT_VERSION`（ビルド番号）を変えてコミットします。同梱の Electron・Python・Pillow・Playwright にセキュリティ修正が出ていれば、`scripts/browser-runtime.env`・`scripts/python-runtime.env` と `scripts/python-requirements-*.txt` の版とハッシュも更新します
2. ビルドしてテストします。テストはビルドしたアプリの中の Python を使います

   ```bash
   ./scripts/build.sh arm64
   ./scripts/test.sh
   ```

   アプリは `build/PixHound.app` にできます。

3. 次のコマンドで dmg を作ります（`ARCH` はビルドしたアーキテクチャ）。開くと、アプリと「Applications」フォルダーへのショートカット、その下に PixHound のライセンスと同梱ソフトのライセンスが並びます

```bash
ARCH=arm64
STAGE=$(mktemp -d)
ditto build/PixHound.app "$STAGE/src/PixHound.app"
ln -s /Applications "$STAGE/src/Applications"
cp LICENSE "$STAGE/src/LICENSE.txt"
ditto build/PixHound.app/Contents/Resources/Licenses "$STAGE/src/Third-Party Licenses"
hdiutil create -srcfolder "$STAGE/src" -volname "PixHound" -fs HFS+ -format UDRW -ov "$STAGE/rw.dmg"
hdiutil attach -readwrite -noverify -noautoopen "$STAGE/rw.dmg"
osascript <<'EOF'
tell application "Finder"
    tell disk "PixHound"
        open
        set current view of container window to icon view
        set toolbar visible of container window to false
        set statusbar visible of container window to false
        set the bounds of container window to {200, 120, 740, 600}
        set opts to the icon view options of container window
        set arrangement of opts to not arranged
        set icon size of opts to 96
        set position of item "PixHound.app" of container window to {140, 140}
        set position of item "Applications" of container window to {400, 140}
        set position of item "LICENSE.txt" of container window to {140, 330}
        set position of item "Third-Party Licenses" of container window to {400, 330}
        update without registering applications
        delay 1
        close
    end tell
end tell
EOF
hdiutil detach "/Volumes/PixHound"
mkdir -p dist
hdiutil convert "$STAGE/rw.dmg" -format UDZO -imagekey zlib-level=9 -ov -o "dist/PixHound-$ARCH.dmg"
```

`osascript` が Finder の操作の許可を求めたら許可してください。`dist/` は `.gitignore` で除外しています。

4. 利用者と同じ状態で確かめます。手元でビルドしたアプリにはダウンロードの印（隔離属性）が付いていないため、そのままでは「このまま開く」の警告や、同梱の Python・Node・ブラウザーと補助プロセスが止められないかを確かめられません

   1. 下書きのリリースを作り、dmg を添付します

      ```bash
      gh release create v1.0.0 dist/PixHound-arm64.dmg --draft --title "PixHound 1.0.0" --notes "変更点"
      ```

   2. GitHub のリリースの下書きのページから、ブラウザー（Safari など）で dmg をダウンロードします。ダウンロードした dmg に印が付いていることを確かめます

      ```bash
      xattr -p com.apple.quarantine ~/Downloads/PixHound-arm64.dmg
      ```

   3. PixHound を終了し、dmg からアプリを「アプリケーション」へ入れ（前の版は置き換え）、README の「ダウンロードとインストール」の手順どおりに「このまま開く」で開きます
   4. 人物・一般キーワードでそれぞれ検索し、画像を確認・保存して、終了します。もう一度開いて検索できることも確かめます
   5. 設定画面の「ライセンスを表示」でライセンスのフォルダーが開くことを確かめます

   できるだけ、以前にこのアプリを許可したことのない Mac かユーザーで確かめます。

5. 確かめられたら下書きを公開します（バージョンは手順1の値）

   ```bash
   gh release edit v1.0.0 --draft=false
   ```

README のダウンロードのリンクは常に最新のリリースを指すので、リリースごとに直す必要はありません。

警告なしで開けるようにするには、Developer ID での署名と Apple の公証が必要で、有料（年額）の Apple Developer Program への登録がいります。

## 0.1.1 の同梱依存の確認

2026-12-26 に GitHub Advisory Database と PyPI を確認しました。Pillow 13.0.0 には [GHSA-rr9w-vmjp-9cg9](https://github.com/advisories/GHSA-rr9w-vmjp-9cg9) があり、修正版はまだ配布されていません。この勧告は `ImageMath` の整数除算・剰余に関するもので、アプリ・adapter・同梱原本は `ImageMath` を使用していません。固定版とハッシュは維持し、修正版の公開後に更新を確認します。撤回済みの重複勧告は別件として数えません。
