#!/bin/bash
set -euo pipefail
if [[ ${1:-} == --help || ${1:-} == -h || $# == 0 ]]; then
  cat <<'HELP'
人物画像をGoogle・DuckDuckGo画像検索し、「除外」「保存」の確認ボタンで選んだ画像を保存します。

使い方:
  person-images.sh "人物名"
  person-images.sh "人物名" --count 10 --min-size 600
  person-images.sh "人物名" --dest "/保存先/人物名" --terminal

既定値: 縦横500px以上、保存件数の上限なし、~/Pictures/person-images 配下、最後にプレビュー。
--terminal       確認をChrome内のボタンからターミナル（y:保存 / n:除外）に変更
--no-preview     最後にプレビューを開かない
--engine both    GoogleとDuckDuckGoの両方（google / duckduckgo の単独指定も可）
--duckduckgo-safesearch off   DuckDuckGoのセーフサーチ（off=kp -2 / moderate / strict）
--count -1       保存件数の上限（既定: -1で上限なし、1以上で件数指定）
--max-candidates 80   検索元ごとの候補上限
--page-images 30     掲載ページ・関連ページごとの追加画像上限（-1で上限なし、0で無効）
--sibling-pages 3    直接リンクされた同階層ページの上限（-1で上限なし、0で無効）
--help-all       詳しいオプションを表示

このファイルだけで実行できます。初回は専用のPython環境にPillowとPlaywrightをインストールします。
必要: macOS、Python 3.11以降、Google Chrome。
HELP
  exit 0
fi
task_cache="${PERSON_IMAGES_CACHE:-${HOME}/Library/Caches/person-images}"
task_python="${PERSON_IMAGES_PYTHON:-python3}"
task_venv="${task_cache}/venv"
"${task_python}" -c 'import sys; sys.exit(0 if sys.version_info >= (3, 11) else "Python 3.11以降が必要です")'
mkdir -p -- "${task_cache}"
if [[ ! -x "${task_venv}/bin/python" ]]; then
  "${task_python}" -m venv "${task_venv}"
fi
task_requirements=("Pillow==13.0.0" "playwright==1.65.3")
# 読み込めるかだけでなく版も照合し、指定版を変えたときに既存の環境を更新する。
if ! "${task_venv}/bin/python" -c '
import sys
from importlib.metadata import version
import PIL, playwright.sync_api
sys.exit(any(version(name) != wanted for name, wanted in (item.split("==") for item in sys.argv[1:])))
' "${task_requirements[@]}" >/dev/null 2>&1; then
  "${task_venv}/bin/python" -m pip install --disable-pip-version-check "${task_requirements[@]}"
fi
if [[ ${1:-} == --help-all ]]; then
  set -- --help
fi
# -c で渡して標準入力を空け、--terminal の y/n 入力にも使用する。
IFS= read -r -d '' task_code <<'PERSON_IMAGES_PYTHON' || true
"""macOS用・人による本人/内容確認を伴う人物画像収集。"""
from __future__ import annotations

import argparse
import base64
import hashlib
import html
import io
import ipaddress
import json
import math
import os
import posixpath
import re
import secrets
import shutil
import subprocess
import sys
import tempfile
import time
import unicodedata
import urllib.error
import urllib.parse
import urllib.request
import warnings
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

from PIL import Image, ImageDraw, ImageFilter, ImageOps

FORMATS = {"JPEG": ".jpg", "PNG": ".png", "WEBP": ".webp", "GIF": ".gif", "AVIF": ".avif"}
EXTENSIONS = set(FORMATS.values()) | {".jpeg", ".bmp", ".tif", ".tiff", ".heic", ".heif"}
RUN_RETENTION_DAYS = 30
RUN_NAME = re.compile(r"\d{8}-\d{6}-\d+")
PREVIEW = "/System/Applications/Preview.app"
MAX_BYTES = 40 * 1024 * 1024
Image.MAX_IMAGE_PIXELS = 50_000_000
warnings.simplefilter("error", Image.DecompressionBombWarning)


class StopRun(Exception):
    pass


class AccessBlocked(ValueError):
    pass


class PersonDetectionError(RuntimeError):
    pass


class PersonDetectionTimeout(ValueError):
    """時間切れはその候補だけの問題として除外し、作業全体は続ける。"""


BROWSER_QUESTION_JS = r'''config => {
  const previous = window[config.key];
  if (previous?.answer) return previous.answer;
  if (previous?.host?.isConnected) return null;
  previous?.cleanup?.();
  const host = document.createElement('div');
  host.id = config.key;
  Object.assign(host.style, {all: 'initial', position: 'fixed', right: '16px', bottom: '16px',
    width: 'min(380px, calc(100vw - 32px))', zIndex: '2147483647', display: 'block'});
  const root = host.attachShadow({mode: 'open'});
  const panel = document.createElement('section');
  panel.setAttribute('role', 'dialog');
  panel.setAttribute('aria-label', 'person-images');
  panel.setAttribute('aria-modal', 'false');
  Object.assign(panel.style, {font: '14px/1.7 -apple-system, BlinkMacSystemFont, sans-serif',
    color: '#182230', background: '#fff', border: '1px solid #ccd5df', borderRadius: '12px',
    padding: '20px', boxShadow: '0 8px 30px #0004', boxSizing: 'border-box'});
  const heading = document.createElement('strong');
  heading.textContent = config.authentication ? 'person-images · 認証確認' : 'person-images · 保存する画像を確認';
  Object.assign(heading.style, {display: 'block', marginBottom: '12px'});
  const message = document.createElement('div');
  // 掲載サイトのテキストをHTMLとして解釈しない。
  message.textContent = config.question;
  Object.assign(message.style, {whiteSpace: 'pre-wrap', overflowWrap: 'anywhere',
    maxHeight: '55vh', overflowY: 'auto'});
  const row = document.createElement('div');
  Object.assign(row.style, {display: 'flex', justifyContent: 'flex-end', gap: '8px', marginTop: '20px'});
  const state = {answer: null, host};
  window[config.key] = state;
  const finish = (answer, event) => {
    if (!event.isTrusted) return;
    state.answer = answer;
    for (const button of row.children) button.disabled = true;
  };
  let defaultButton;
  const actions = config.authentication ? [['終了', 'cancel'], ['認証後に続行', 'y']] : [['終了', 'cancel'], ['除外', 'n'], ['保存', 'y']];
  const defaultAnswer = config.authentication ? 'y' : 'n';
  for (const [label, answer] of actions) {
    const button = document.createElement('button');
    button.type = 'button';
    button.textContent = label;
    button.dataset.answer = answer;
    Object.assign(button.style, {font: 'inherit', minWidth: '76px', padding: '8px 14px',
      borderRadius: '7px', border: answer === defaultAnswer ? '2px solid #2563eb' : '1px solid #b9c4d1',
      background: answer === 'y' ? '#2563eb' : '#f5f7fa', color: answer === 'y' ? '#fff' : '#182230',
      cursor: 'pointer'});
    button.addEventListener('click', event => finish(answer, event));
    row.appendChild(button);
    if (answer === defaultAnswer) defaultButton = button;
  }
  panel.append(heading, message, row);
  root.appendChild(panel);
  const image = document.querySelector('img[data-person-images-preview]') || (document.contentType.startsWith('image/') ? document.querySelector('img') : null);
  const oldImageStyle = image?.getAttribute('style');
  if (image) {
    // ウィンドウに追従する表示枠に縦横比を保って収め、原寸より大きくも表示する。
    Object.assign(image.style, {position: 'fixed', left: '16px', top: '16px', transform: 'none', margin: '0',
      width: 'calc(100vw - 428px)', height: 'calc(100vh - 32px)', maxWidth: 'none', maxHeight: 'none',
      objectFit: 'contain', objectPosition: '50% 50%'});
  }
  const keydown = event => {
    if (!event.isTrusted || event.ctrlKey || event.metaKey || event.altKey || event.isComposing) return;
    const target = event.composedPath()[0];
    if (target?.matches?.('input, textarea, select, [contenteditable]:not([contenteditable="false"])')) return;
    const key = event.key.toLowerCase();
    const answer = key === 'escape' || (config.authentication && key === 'n') ? 'cancel' : (key === 'y' || key === 'n') ? key : null;
    if (answer) { event.preventDefault(); finish(answer, event); }
  };
  document.addEventListener('keydown', keydown, true);
  state.cleanup = () => {
    document.removeEventListener('keydown', keydown, true);
    host.remove();
    if (image) {
      if (oldImageStyle === null) image.removeAttribute('style');
      else image.setAttribute('style', oldImageStyle);
    }
  };
  document.documentElement.appendChild(host);
  defaultButton.focus({preventScroll: true});
  return null;
}'''

BROWSER_QUESTION_CLEANUP_JS = """key => {
    window[key]?.cleanup?.();
    delete window[key];
}"""


def ask(question: str, *, terminal: bool = False, page=None, authentication: bool = False) -> bool:
    if terminal:
        while True:
            try:
                prompt = " [y:認証後に続行 / q:終了]: " if authentication else " [y:保存 / n:除外 / q:終了]: "
                value = input(question + prompt).strip().lower()
            except EOFError as exc:
                raise StopRun("入力が終了しました") from exc
            if value in {"y", "n"}:
                return value == "y"
            if value == "q":
                raise StopRun("ユーザーによる終了")
    if page is None or page.is_closed():
        raise StopRun("確認するChromeのタブが閉じられました")
    config = {"key": "person-images-" + secrets.token_hex(12), "question": question, "authentication": authentication}
    actions = "認証後に続行 / 終了" if authentication else "除外 / 保存 / 終了"
    print("確認待ち: " + question.splitlines()[0] + "（Chrome内で " + actions + "）", flush=True)
    page.bring_to_front()
    try:
        while not page.is_closed():
            try:
                # 認証後に遷移した場合は新しい文書にも表示する。
                answer = page.evaluate(BROWSER_QUESTION_JS, config)
                if answer == "cancel":
                    raise StopRun("Chromeの確認画面で終了が選択されました")
                if answer in {"y", "n"}:
                    return answer == "y"
                page.wait_for_timeout(150)
            except StopRun:
                raise
            except Exception as exc:
                if page.is_closed():
                    raise StopRun("確認するChromeのタブが閉じられました") from exc
                if any(text in str(exc) for text in ("Execution context was destroyed", "Cannot find context", "most likely because of a navigation")):
                    page.wait_for_timeout(150)
                    continue
                raise StopRun("Chromeの確認画面を表示できません: " + str(exc)) from exc
        raise StopRun("確認するChromeのタブが閉じられました")
    finally:
        if not page.is_closed():
            try:
                page.evaluate(BROWSER_QUESTION_CLEANUP_JS, config["key"])
            except Exception:
                pass  # 遷移・終了済みの文書の表示はブラウザー側で破棄される。


def local_host_reason(host: str) -> str | None:
    """自分の端末・社内ネットワーク宛てと分かるホストを返す。名前解決はせず、表記から判断する。"""
    host = host.rstrip(".").lower()
    if host == "localhost" or host.endswith((".localhost", ".local", ".internal", ".lan", ".home.arpa")):
        return "ローカルネットワークのホスト名です"
    try:
        address = ipaddress.ip_address(host)
    except ValueError:
        return None
    if isinstance(address, ipaddress.IPv6Address) and address.ipv4_mapped:
        address = address.ipv4_mapped
    if not address.is_global or address.is_multicast:
        return "公開されていないIPアドレスです"
    return None


def valid_url(value: str) -> str:
    parsed = urllib.parse.urlsplit(value)
    if parsed.scheme not in {"http", "https"} or not parsed.hostname or parsed.username or parsed.password:
        raise ValueError("公開HTTP(S) URLではありません")
    reason = local_host_reason(parsed.hostname)
    if reason:
        raise ValueError(f"公開HTTP(S) URLではありません（{reason}）")
    return value


class PublicRedirectHandler(urllib.request.HTTPRedirectHandler):
    """転送先も取得前に確かめ、FTPやローカルネットワークへは転送させない。"""

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        valid_url(urllib.parse.urljoin(req.full_url, newurl))
        return super().redirect_request(req, fp, code, msg, headers, newurl)


def google_pair(href: str) -> dict | None:
    query = urllib.parse.parse_qs(urllib.parse.urlsplit(href).query)
    image = query.get("imgurl", [""])[0]
    page = query.get("imgrefurl", [""])[0]
    try:
        valid_url(image)
        valid_url(page)
    except ValueError:
        return None
    host = urllib.parse.urlsplit(image).hostname or ""
    if host.startswith("encrypted-tbn") or host.endswith("gstatic.com"):
        return None
    return {"image_url": image, "page_url": page}


def target_folder(root: Path, name: str, dest: Path | None) -> Path:
    if dest is not None:
        return dest.expanduser().resolve()
    wanted = unicodedata.normalize("NFKC", name)
    matches = []
    if root.exists():
        for current, dirs, _ in os.walk(root, followlinks=False):
            for dirname in list(dirs):
                text = unicodedata.normalize("NFKC", dirname)
                if text == wanted or text.startswith(wanted + "("):
                    matches.append(Path(current) / dirname)
                    dirs.remove(dirname)
                elif dirname.startswith(".") or dirname.startswith("検索追加_"):
                    dirs.remove(dirname)
    if len(matches) > 1:
        raise ValueError("保存先候補が複数あります。--dest で指定してください:\n" + "\n".join(map(str, matches)))
    return matches[0] if matches else root / name


def dhash(image: Image.Image) -> int:
    # 16×16個の明暗差を使う。64ビットでは白背景などで衝突しやすい。
    small = image.convert("L").resize((17, 16), Image.Resampling.LANCZOS)
    values = list(small.get_flattened_data())
    value = 0
    for row in range(16):
        for col in range(16):
            value = (value << 1) | int(values[row * 17 + col] > values[row * 17 + col + 1])
    return value


def image_fingerprint(image: Image.Image) -> bytes:
    return image.convert("L").resize((32, 32), Image.Resampling.LANCZOS).filter(ImageFilter.GaussianBlur(0.6)).tobytes()


def normalized_correlation(first, second) -> float:
    size = len(first)
    sum_first, sum_second = sum(first), sum(second)
    variance_first = sum(value * value for value in first) - sum_first * sum_first / size
    variance_second = sum(value * value for value in second) - sum_second * sum_second / size
    # 単色・ほぼ一様な切り抜きは「似た写真」の根拠に使わない。
    if min(variance_first, variance_second) < size * 0.8 * 0.8:
        return 0.0
    covariance = sum(a * b for a, b in zip(first, second)) - sum_first * sum_second / size
    return max(-1.0, min(1.0, covariance / math.sqrt(variance_first * variance_second)))


def image_edges(pixels: bytes) -> list[float]:
    horizontal = [pixels[row * 32 + col + 1] - pixels[row * 32 + col] for row in range(32) for col in range(31)]
    vertical = [pixels[(row + 1) * 32 + col] - pixels[row * 32 + col] for row in range(31) for col in range(32)]
    mean_horizontal, mean_vertical = sum(horizontal) / len(horizontal), sum(vertical) / len(vertical)
    return [value - mean_horizontal for value in horizontal] + [value - mean_vertical for value in vertical]


def inspect_image(data: bytes, *, any_format: bool = False) -> dict:
    # 保存する候補は FORMATS に限る。既存画像の重複判定では Pillow が読める形式をすべて使う。
    with Image.open(io.BytesIO(data)) as image:
        image.load()
        width, height = image.size
        fmt = image.format
        if fmt not in FORMATS and not any_format:
            raise ValueError(f"未対応の画像形式: {fmt}")
        display = ImageOps.exif_transpose(image).convert("RGB")
        hashes = [dhash(display)]
        fingerprints = [image_fingerprint(display)]
        w, h = display.size
        for fraction in (0.85, 0.70):
            x, y = int(w * (1 - fraction) / 2), int(h * (1 - fraction) / 2)
            with display.crop((x, y, w - x, h - y)) as cropped:
                hashes.append(dhash(cropped))
                fingerprints.append(image_fingerprint(cropped))
    return {"width": width, "height": height, "format": fmt, "sha256": hashlib.sha256(data).hexdigest(), "hashes": hashes, "fingerprints": fingerprints}


SIPS_FORMATS = {".heic", ".heif"}
SCAN_CACHE_VERSION = 1


def sips_png(path: Path) -> bytes:
    """Pillowで読めないHEIC/HEIFをmacOS標準のsipsでPNGに変換して返す。"""
    with tempfile.TemporaryDirectory(prefix="person-images-") as directory:
        converted = Path(directory) / "converted.png"
        try:
            subprocess.run(["/usr/bin/sips", "-s", "format", "png", str(path), "--out", str(converted)],
                           capture_output=True, check=True, timeout=30)
            return converted.read_bytes()
        except (OSError, subprocess.SubprocessError) as exc:
            raise ValueError(f"sipsで画像を変換できません: {type(exc).__name__}") from exc


def open_local_image(path: Path) -> Image.Image:
    """比較表示用に既存画像を開く。HEIC/HEIFはsipsで変換したデータを使う。"""
    try:
        with Image.open(path) as image:
            image.load()
            return image.copy()
    except (OSError, ValueError):
        if path.suffix.lower() not in SIPS_FORMATS:
            raise
    return Image.open(io.BytesIO(sips_png(path)))


def inspect_existing(path: Path, data: bytes) -> dict:
    sha256 = hashlib.sha256(data).hexdigest()
    try:
        info = inspect_image(data, any_format=True)
    except (ValueError, OSError):
        if path.suffix.lower() not in SIPS_FORMATS:
            raise
        info = inspect_image(sips_png(path), any_format=True)
        info["format"] = path.suffix.lower().lstrip(".").upper()
    return {**info, "sha256": sha256}


def encode_scan_record(record: dict) -> dict:
    return {**record, "fingerprints": [base64.b64encode(value).decode("ascii") for value in record.get("fingerprints", [])]}


def decode_scan_record(record: dict) -> dict:
    return {**record, "fingerprints": [base64.b64decode(value) for value in record.get("fingerprints", [])]}


def read_scan_cache(cache_file: Path | None) -> dict:
    if cache_file is None or not cache_file.exists():
        return {}
    try:
        cached = json.loads(cache_file.read_text())
    except (ValueError, OSError):
        return {}
    if not isinstance(cached, dict) or cached.get("version") != SCAN_CACHE_VERSION or not isinstance(cached.get("files"), dict):
        return {}
    return cached["files"]


def write_scan_cache(cache_file: Path | None, files: dict) -> None:
    if cache_file is None:
        return
    try:
        cache_file.parent.mkdir(parents=True, exist_ok=True)
        temporary = cache_file.with_suffix(f".{os.getpid()}.tmp")
        temporary.write_text(json.dumps({"version": SCAN_CACHE_VERSION, "files": files}, ensure_ascii=False))
        temporary.replace(cache_file)
    except OSError:
        pass  # キャッシュは高速化のためだけに使い、書けなくても判定は続ける。


def scan_existing(base: Path, cache_file: Path | None = None) -> tuple[list[dict], list[dict]]:
    """既存画像の重複判定用データを作る。パス・更新時刻・サイズが同じ画像は前回の結果を使う。"""
    records, errors = [], []
    cached = read_scan_cache(cache_file)
    files = {}
    if base.exists():
        for path in sorted(base.rglob("*")):
            if not path.is_file() or path.suffix.lower() not in EXTENSIONS:
                continue
            try:
                stat = path.stat()
                previous = cached.get(str(path))
                if isinstance(previous, dict) and previous.get("mtime_ns") == stat.st_mtime_ns and previous.get("size") == stat.st_size and isinstance(previous.get("record"), dict):
                    entry = previous
                else:
                    data = path.read_bytes()
                    try:
                        entry = {"record": encode_scan_record(inspect_existing(path, data))}
                    except (ValueError, OSError, Image.DecompressionBombWarning, Image.DecompressionBombError) as exc:
                        entry = {"record": {"sha256": hashlib.sha256(data).hexdigest(), "hashes": []}, "error": str(exc)}
                    entry.update({"mtime_ns": stat.st_mtime_ns, "size": stat.st_size})
                files[str(path)] = entry
                records.append({**decode_scan_record(entry["record"]), "path": str(path)})
                if entry.get("error"):
                    errors.append({"path": str(path), "reason": entry["error"]})
            except (OSError, ValueError, TypeError) as exc:
                errors.append({"path": str(path), "reason": str(exc)})
    if files != cached:
        write_scan_cache(cache_file, files)
    return records, errors


def remove_old_runs(runs: Path, *, keep: Path, days: int = RUN_RETENTION_DAYS) -> list[str]:
    """一定期間より古い作業記録フォルダーだけを削除する。名前の形式が違うもの・リンクは触らない。"""
    removed = []
    limit = time.time() - days * 86400
    try:
        entries = list(runs.iterdir())
    except OSError:
        return removed
    for entry in entries:
        try:
            if entry == keep or entry.is_symlink() or not entry.is_dir() or not RUN_NAME.fullmatch(entry.name):
                continue
            if entry.stat().st_mtime >= limit:
                continue
            shutil.rmtree(entry)
            removed.append(entry.name)
        except OSError:
            continue
    return removed


def similar_images(candidate: dict, records: list[dict], threshold: int = 24) -> list[dict]:
    scored = []
    pair_scores = {}
    edge_cache = {}
    for old in records:
        best = None
        for candidate_hash, candidate_pixels in zip(candidate["hashes"], candidate.get("fingerprints", [])):
            for old_hash, old_pixels in zip(old["hashes"], old.get("fingerprints", [])):
                distance = (candidate_hash ^ old_hash).bit_count()
                if distance > threshold:
                    continue
                pair = candidate_pixels, old_pixels
                if pair not in pair_scores:
                    image_score = normalized_correlation(candidate_pixels, old_pixels)
                    edge_score = 0.0
                    if image_score >= 0.97:
                        if candidate_pixels not in edge_cache:
                            edge_cache[candidate_pixels] = image_edges(candidate_pixels)
                        edge_score = normalized_correlation(edge_cache[candidate_pixels], image_edges(old_pixels))
                    pair_scores[pair] = image_score, edge_score
                image_score, edge_score = pair_scores[pair]
                if image_score < 0.97 or edge_score < 0.90:
                    continue
                metrics = {"distance": distance, "image_correlation": image_score, "edge_correlation": edge_score}
                if best is None or image_score + edge_score > best["image_correlation"] + best["edge_correlation"]:
                    best = metrics
        if best is not None:
            scored.append({**old, **best})
    return sorted(scored, key=lambda item: (-(item["image_correlation"] + item["edge_correlation"]), item["distance"]))[:4]


def comparison(candidate: Path, matches: list[dict], output: Path) -> None:
    sheet = Image.new("RGB", (300 * (1 + len(matches)), 350), "white")
    draw = ImageDraw.Draw(sheet)
    for index, path in enumerate([candidate, *(Path(item["path"]) for item in matches)]):
        with open_local_image(path) as image:
            width, height = image.size
            thumb = ImageOps.exif_transpose(image).convert("RGB")
            thumb.thumbnail((290, 310))
            sheet.paste(thumb, (index * 300 + (300 - thumb.width) // 2, 30))
        label = "NEW" if not index else matches[index - 1].get("label") or f"EXISTING {index}"
        draw.text((index * 300 + 8, 8), f"{label}  {width} x {height} px", fill="black", font_size=16)
    sheet.save(output)


def ascii_url(url: str) -> str:
    """日本語などを含むURLを、HTTPで送れるASCIIの形にする。すでにエンコード済みの部分は変えない。"""
    parts = urllib.parse.urlsplit(url)
    host = (parts.hostname or "").encode("idna").decode("ascii")
    if ":" in host:
        host = f"[{host}]"
    netloc = host + (f":{parts.port}" if parts.port else "")
    path = urllib.parse.quote(parts.path, safe="/%:@!$&'()*+,;=-._~")
    query = urllib.parse.quote(parts.query, safe="=&%/:?@!$'()*+,;-._~")
    return urllib.parse.urlunsplit((parts.scheme, netloc, path, query, ""))


def download(url: str, referer: str) -> bytes:
    valid_url(url)
    request = urllib.request.Request(ascii_url(url), headers={"User-Agent": "Mozilla/5.0 (person-images)", "Referer": ascii_url(referer)})
    for attempt in range(3):
        try:
            with urllib.request.urlopen(request, timeout=20) as response:
                valid_url(response.url)
                content_type = response.headers.get("Content-Type", "").split(";", 1)[0].strip().lower()
                if content_type == "image/svg+xml" or non_photo_reason(response.url):
                    raise ValueError("SVG・装飾画像は対象外です")
                if content_type and not content_type.startswith("image/") and content_type != "application/octet-stream":
                    raise ValueError(f"元画像の応答が画像ではありません（{content_type}）")
                data = response.read(MAX_BYTES + 1)
                if len(data) > MAX_BYTES:
                    raise ValueError("画像が40MBを超えています")
                return data
        except urllib.error.HTTPError as exc:
            if exc.code not in {408, 500, 502, 503, 504} or attempt == 2:
                raise
        except (TimeoutError, urllib.error.URLError):
            if attempt == 2:
                raise
        time.sleep(0.5 * (attempt + 1))
    raise RuntimeError("画像取得に失敗しました")


def save_exclusive(data: bytes, info: dict, folder: Path, name: str) -> Path:
    folder.mkdir(parents=True, exist_ok=True)
    numbers = []
    for path in folder.iterdir():
        match = re.fullmatch(re.escape(name) + r"_(\d+)_\d+x\d+\.[^.]+", path.name)
        if match:
            numbers.append(int(match.group(1)))
    number = max(numbers, default=0) + 1
    while True:
        path = folder / f"{name}_{number:02d}_{info['width']}x{info['height']}{FORMATS[info['format']]}"
        try:
            handle = path.open("xb")
        except FileExistsError:
            number += 1
            continue
        try:
            with handle:
                handle.write(data)
        except BaseException:
            path.unlink(missing_ok=True)
            raise
        return path


def read_saved_index(index: Path) -> list[dict]:
    """壊れた・形式の違う記録は無視し、必要な文字列項目がそろった記録だけを返す。"""
    try:
        saved = json.loads(index.read_text()) if index.exists() else []
    except (ValueError, OSError):
        return []
    if not isinstance(saved, list):
        return []
    return [item for item in saved if isinstance(item, dict) and all(isinstance(item.get(key), str) and item.get(key) for key in ("image_url", "path", "sha256"))]


def known_saved_urls(index: Path, records: list[dict]) -> set[str]:
    current = {item["path"]: item["sha256"] for item in records}
    return {item["image_url"] for item in read_saved_index(index) if current.get(item["path"]) == item["sha256"]}


def remember_saved(index: Path, result: dict) -> None:
    previous = read_saved_index(index)
    item = {key: result[key] for key in ("image_url", "path", "sha256")}
    previous = [old for old in previous if old.get("image_url") != item["image_url"]]
    index.parent.mkdir(parents=True, exist_ok=True)
    temporary = index.with_suffix(f".{os.getpid()}.tmp")
    temporary.write_text(json.dumps([*previous, item], ensure_ascii=False, indent=2))
    temporary.replace(index)


def cleanup_chrome_cache(profile: Path) -> dict:
    result = {"removed": [], "errors": [], "skipped_reason": None}
    # 専用プロファイルの固定2フォルダーだけを対象とし、リンク先には辿らない。
    for directory in (profile, profile / "Default"):
        if directory.is_symlink():
            result["skipped_reason"] = "プロファイルがシンボリックリンクのため削除を省略しました"
            return result
        if not directory.is_dir():
            return result
    locks = [profile / name for name in ("SingletonLock", "SingletonSocket", "SingletonCookie")]
    for attempt in range(11):
        if not any(path.exists() or path.is_symlink() for path in locks):
            break
        if attempt == 10:
            result["skipped_reason"] = "専用Chromeの使用中ロックが残っているため削除を省略しました"
            return result
        time.sleep(0.1)
    for name in ("Cache", "Code Cache"):
        target = profile / "Default" / name
        try:
            if target.is_symlink():
                raise OSError("キャッシュがシンボリックリンクのため削除しません")
            if not target.exists():
                continue
            if not target.is_dir():
                raise OSError("キャッシュがフォルダーではありません")
            shutil.rmtree(target)
            result["removed"].append("Default/" + name)
        except OSError as exc:
            result["errors"].append({"path": "Default/" + name, "reason": str(exc)})
    return result


def checked(locator) -> bool:
    return bool(locator.evaluate("e => e.getAttribute('aria-checked') === 'true' || e.checked === true"))


def check_access(page) -> None:
    title = page.title()
    parsed = urllib.parse.urlsplit(page.url)
    if "/sorry/" in page.url or re.search(r"Just a moment|Attention Required|Access denied|Verify you are human|One last step|セキュリティ検証|アクセスが拒否", title, re.I):
        parsed = urllib.parse.urlsplit(page.url)
        location = urllib.parse.urlunsplit((parsed.scheme, parsed.netloc, parsed.path, "", ""))
        raise AccessBlocked(f"CAPTCHAまたはアクセス制限を検出しました: {location}")


def check_search_access(page, *, terminal: bool = False, engine: str = "Google") -> None:
    """検索エンジンの確認はユーザーがブラウザーで完了する。自動解答・迂回はしない。"""
    while True:
        try:
            check_access(page)
            return
        except AccessBlocked as exc:
            print(f"\n{exc}\nChromeは開いたまま待機します。ブラウザーで手動確認してください。", flush=True)
            page.bring_to_front()
            if not ask(f"{engine}の認証・アクセス確認画面を検出しました。\nChromeで手動確認を完了し、検索結果または設定画面が表示されてから「認証後に続行」を選んでください。\n解除できない場合は「終了」を選んでください。自動で認証を解く処理はありません。", terminal=terminal, page=page, authentication=True):
                raise StopRun(f"{engine}の認証・アクセス確認を完了せず終了しました") from exc


def safesearch_off(page, *, terminal: bool = False) -> None:
    page.goto("https://www.google.com/safesearch", wait_until="domcontentloaded")
    check_search_access(page, terminal=terminal)
    off = page.get_by_role("radio", name=re.compile(r"^オフ|^Off"))
    off.wait_for(state="visible", timeout=10000)
    if not checked(off):
        off.click()
        page.wait_for_function("Array.from(document.querySelectorAll('[role=radio],input[type=radio]')).some(e => /^(オフ|Off)/.test(e.innerText || e.getAttribute('aria-label') || e.parentElement.innerText) && (e.checked || e.getAttribute('aria-checked') === 'true'))", timeout=5000)
    if not checked(off):
        raise ValueError("セーフサーチがオフだと確認できません。制限の迂回は行いません")


def verify_result_setting(page, *, terminal: bool = False) -> str:
    # 検索結果の設定メニューはUIの種類によって表示先・構造が異なる。
    # 特定のiframeを待たず、表示上で確認できなければ同一セッションの設定画面を読む。
    off = page.get_by_role("checkbox", name=re.compile(r"^オフ$|^Off$"))
    if off.count() and checked(off.first):
        return "search_results"
    print("検索画面のセーフサーチ表示を取得できないため、同じChromeの設定画面で確認します。", flush=True)
    verification = page.context.new_page()
    try:
        verification.goto("https://www.google.com/safesearch", wait_until="domcontentloaded")
        check_search_access(verification, terminal=terminal)
        off = verification.get_by_role("radio", name=re.compile(r"^オフ|^Off"))
        off.wait_for(state="visible", timeout=10000)
        if not checked(off):
            raise ValueError("検索後のセーフサーチ設定がオフではないため停止しました")
        print("セーフサーチ: オフを確認しました。", flush=True)
        return "session_settings"
    finally:
        verification.close()
        page.bring_to_front()


GOOGLE_SCROLL_ROUNDS = 20
GOOGLE_IDLE_ROUNDS = 3
GOOGLE_SCROLL_WAIT_MS = 600
GOOGLE_MARK_TILES_JS = r'''(tiles, start) => {
  // まだ番号のない表示中のタイルにだけ番号を付ける。開いた詳細パネル内の画像は閉じた後に数えない。
  let next = start;
  const marked = [];
  for (const tile of tiles) {
    if (tile.hasAttribute('data-person-images-tile') || !tile.getClientRects().length) continue;
    const title = tile.getAttribute('aria-label') || tile.querySelector('img')?.alt || '';
    if (!title) continue;
    tile.setAttribute('data-person-images-tile', String(next));
    marked.push([next, title]);
    next += 1;
  }
  return marked;
}'''


def image_candidates(page, maximum: int, known_urls: set[str] | None = None):
    """画面上の画像ボタンとimgresリンクのみを使用。非公開APIや埋め込み状態は読まない。"""
    seen_urls = known_urls if known_urls is not None else set()
    count = 0
    next_index = 0
    idle_rounds = 0
    # 同じタイトルのタイルも取りこぼさないよう、表示中のタイルに通し番号を付けて1枚ずつ扱う。
    for _ in range(GOOGLE_SCROLL_ROUNDS):
        tiles = page.get_by_role("button").filter(has=page.locator("img[alt]"))
        marked = tiles.evaluate_all(GOOGLE_MARK_TILES_JS, next_index)
        if not marked:
            idle_rounds += 1
            if idle_rounds >= GOOGLE_IDLE_ROUNDS:
                return
        else:
            idle_rounds = 0
        for index, title in marked:
            next_index = max(next_index, index + 1)
            if count >= maximum:
                return
            count += 1
            item = {"title": title}
            try:
                tile = page.locator(f'[data-person-images-tile="{int(index)}"]').first
                tile.scroll_into_view_if_needed(timeout=5000)
                tile.click(timeout=5000)
                parent = tile.locator("xpath=ancestor::a[contains(@href, 'imgurl=')]").first
                parent.wait_for(state="attached", timeout=5000)
                href = parent.get_attribute("href") or ""
                pair = google_pair(href)
                if pair is None:
                    yield {**item, "error": "元画像と掲載ページの対応を一意に取得できません"}
                elif pair["image_url"] in seen_urls:
                    yield {**item, **pair, "error": "同じ画像URLを確認済みです"}
                else:
                    seen_urls.add(pair["image_url"])
                    yield {**item, **pair}
            except Exception as exc:
                yield {**item, "error": f"検索候補の取得に失敗: {str(exc).splitlines()[0]}"}
            for close in page.get_by_role("button", name=re.compile(r"^閉じる$|^Close$")).all():
                if close.is_visible():
                    close.click(timeout=3000)
                    break
        page.mouse.wheel(0, 1200)
        # 追加のタイルが読み込まれるまで待ってから次を数える。
        page.wait_for_timeout(GOOGLE_SCROLL_WAIT_MS)


DUCKDUCKGO_SAFESEARCH = {"off": ("-2", re.compile(r"無効|オフ|\bOff\b", re.I)),
                         "moderate": ("-1", re.compile(r"標準|中|Moderate", re.I)),
                         "strict": ("1", re.compile(r"厳重|厳格|Strict", re.I))}
DUCKDUCKGO_BLOCK = re.compile(r"bots use DuckDuckGo too|unusual (?:traffic|activity)|ロボットではない|異常なトラフィック", re.I)
DUCKDUCKGO_MARK_TILES_JS = r"""(figures, start) => {
  // 掲載ページへの説明リンクを持つ表示中のタイルにだけ番号を付ける。
  let next = start;
  const marked = [];
  for (const figure of figures) {
    if (figure.hasAttribute('data-person-images-tile') || !figure.getClientRects().length) continue;
    const link = figure.querySelector('figcaption a[href]');
    if (!link) continue;
    const heading = link.querySelector('h3');
    const title = heading?.getAttribute('title') || heading?.innerText || figure.querySelector('img[alt]')?.alt || '';
    figure.setAttribute('data-person-images-tile', String(next));
    marked.push([next, title.trim(), link.href]);
    next += 1;
  }
  return marked;
}"""
DUCKDUCKGO_PAIR_JS = r"""([image, source]) => {
  // 詳細パネルで、元画像へのリンクと掲載ページへのリンクが同じ1件の表示に並んでいるかを確かめる。
  const panel = document.querySelector('aside');
  if (!panel) return false;
  for (const file of panel.querySelectorAll('a[href]')) {
    if (file.href !== image) continue;
    for (let node = file.parentElement; node && node !== panel; node = node.parentElement) {
      const links = Array.from(node.querySelectorAll('a[href]'));
      const files = links.filter(link => link.href !== source && link.href !== image && /ファイル|View file|画像を表示/i.test(link.innerText));
      if (files.length) break;  // 別の画像の表示まで広がったら対応とみなさない。
      if (links.some(link => link.href === source)) return true;
    }
  }
  return false;
}"""


def duckduckgo_url(name: str, safesearch: str = "off") -> str:
    kp, _ = DUCKDUCKGO_SAFESEARCH[safesearch]
    return "https://duckduckgo.com/?" + urllib.parse.urlencode({"q": name, "iax": "images", "ia": "images", "kp": kp, "kl": "jp-jp"})


def check_duckduckgo_access(page) -> None:
    check_access(page)
    text = page.evaluate("() => document.body ? document.body.innerText.slice(0, 20000) : ''")
    if DUCKDUCKGO_BLOCK.search(text or ""):
        parsed = urllib.parse.urlsplit(page.url)
        raise AccessBlocked(f"CAPTCHAまたはアクセス制限を検出しました: {parsed.scheme}://{parsed.netloc}{parsed.path}")


def duckduckgo_safesearch(page, safesearch: str = "off", *, terminal: bool = False) -> str:
    """URLのkpで指定したセーフサーチが、画面上の表示でも有効になっているかを確かめる。"""
    while True:
        try:
            check_duckduckgo_access(page)
            break
        except AccessBlocked as exc:
            print(f"\n{exc}\nChromeは開いたまま待機します。ブラウザーで手動確認してください。", flush=True)
            page.bring_to_front()
            if not ask("DuckDuckGoの認証・アクセス確認画面を検出しました。\nChromeで手動確認を完了し、画像検索結果が表示されてから「認証後に続行」を選んでください。\n解除できない場合は「終了」を選んでください。自動で認証を解く処理はありません。", terminal=terminal, page=page, authentication=True):
                raise StopRun("DuckDuckGoの認証・アクセス確認を完了せず終了しました") from exc
    _, expected = DUCKDUCKGO_SAFESEARCH[safesearch]
    # 画面幅によって非表示の同じボタンが先にあるため、表示中のものだけを見る。
    control = page.locator("button").filter(has_text=re.compile(r"セーフサーチ|Safe ?Search", re.I)).filter(visible=True).first
    try:
        control.wait_for(state="visible", timeout=10000)
        label = control.inner_text()
    except Exception as exc:
        raise ValueError("DuckDuckGoのセーフサーチ表示を確認できません") from exc
    if not expected.search(label.split("：")[-1].split(":")[-1]):
        raise ValueError(f"DuckDuckGoのセーフサーチが指定どおりではありません（表示: {label.strip()}）")
    print(f"DuckDuckGo セーフサーチ: {label.strip()} を確認しました。", flush=True)
    return "search_results"


def duckduckgo_image_url(page_url: str) -> str | None:
    """タイルを開いたときにアドレスへ表示される選択中の元画像URL（iai）を読む。"""
    values = urllib.parse.parse_qs(urllib.parse.urlsplit(page_url).query).get("iai", [])
    return values[0] if len(values) == 1 else None


def duckduckgo_pair(image: str | None, source: str | None, title: str) -> dict | None:
    try:
        valid_url(image or "")
        valid_url(source or "")
    except ValueError:
        return None
    host = urllib.parse.urlsplit(image).hostname or ""
    # 検索エンジンが作った縮小画像・中継URLは元画像として扱わない。
    if host.endswith(("mm.bing.net", "duckduckgo.com", "bing.com")):
        return None
    return {"title": title or "DuckDuckGoの画像候補", "image_url": image, "page_url": source}


def duckduckgo_image_candidates(page, maximum: int, known_urls: set[str] | None = None):
    """表示中のタイルの説明リンクと、開いたときの詳細表示だけを使う。非公開APIは読まない。"""
    seen_urls = known_urls if known_urls is not None else set()
    count = 0
    next_index = 0
    idle_rounds = 0
    page.locator("figure:has(figcaption a[href])").first.wait_for(state="attached", timeout=10000)
    for _ in range(GOOGLE_SCROLL_ROUNDS):
        check_duckduckgo_access(page)
        marked = page.locator("figure").evaluate_all(DUCKDUCKGO_MARK_TILES_JS, next_index)
        if not marked:
            idle_rounds += 1
            if idle_rounds >= GOOGLE_IDLE_ROUNDS:
                return
        else:
            idle_rounds = 0
        for index, title, source in marked:
            next_index = max(next_index, index + 1)
            if count >= maximum:
                return
            count += 1
            item = {"title": title or "DuckDuckGoの画像候補"}
            try:
                tile = page.locator(f'[data-person-images-tile="{int(index)}"]').first
                tile.scroll_into_view_if_needed(timeout=5000)
                tile.locator("img").first.click(timeout=5000)
                page.wait_for_function("() => new URLSearchParams(location.search).has('iai') && document.querySelector('aside')", timeout=5000)
                image = duckduckgo_image_url(page.url)
                pair = duckduckgo_pair(image, source, title)
                if pair is None or not page.evaluate(DUCKDUCKGO_PAIR_JS, [image, source]):
                    candidate = {**item, "error": "元画像と掲載ページの対応を一意に取得できません"}
                elif pair["image_url"] in seen_urls:
                    candidate = {**pair, "error": "同じ画像URLを確認済みです"}
                else:
                    seen_urls.add(pair["image_url"])
                    candidate = pair
            except Exception as exc:
                candidate = {**item, "error": f"検索候補の取得に失敗: {str(exc).splitlines()[0]}"}
            # 候補を渡す前に詳細表示を閉じ、次のタイルを押せる状態に戻す。
            try:
                if page.locator("aside").count():
                    page.keyboard.press("Escape")
            except Exception:
                pass
            yield candidate
        page.mouse.wheel(0, 1200)
        page.wait_for_timeout(GOOGLE_SCROLL_WAIT_MS)


def prepare_image_search(page, engine: str, name: str, *, terminal: bool = False, safesearch: str = "off") -> str:
    if engine == "duckduckgo":
        page.goto(duckduckgo_url(name, safesearch), wait_until="domcontentloaded")
        return duckduckgo_safesearch(page, safesearch, terminal=terminal)
    safesearch_off(page, terminal=terminal)
    page.goto("https://www.google.com/search?" + urllib.parse.urlencode({"udm": "2", "q": name, "hl": "ja"}), wait_until="domcontentloaded")
    check_search_access(page, terminal=terminal)
    return verify_result_setting(page, terminal=terminal)


def combined_candidates(sources: list[tuple[str, object]], errors: dict):
    """両方の検索候補を交互に処理し、片方の取得失敗で他方を打ち切らない。"""
    pending = [(engine, iter(source)) for engine, source in sources]
    while pending:
        engine, iterator = pending.pop(0)
        try:
            candidate = next(iterator)
        except StopIteration:
            continue
        except StopRun:
            raise
        except Exception as exc:
            errors[engine] = str(exc)
            print(f"{engine} の検索候補取得を中断: {exc}", flush=True)
            continue
        yield {**candidate, "engine": engine}
        pending.append((engine, iterator))

def normalized_name(text: str) -> str:
    return re.sub(r"[\s\u200b\ufeff・･·]+", "", unicodedata.normalize("NFKC", text)).casefold()


TRACKING_PARAMETERS = {"fbclid", "gclid", "msclkid", "igshid", "mc_cid", "mc_eid", "_ga"}
IMAGE_SUFFIXES = (".jpg", ".jpeg", ".png", ".webp", ".avif", ".gif")


def source_image_key(url: str, page_url: str) -> tuple | None:
    parsed = urllib.parse.urlsplit(urllib.parse.urljoin(page_url, url))
    if parsed.scheme not in {"http", "https"} or not parsed.hostname:
        return None
    # 表示サイズ・追跡用の指定だけを除き、写真・商品を識別するクエリは保持する。
    display_parameters = {"caw", "width", "height", "w", "h", "quality", "format", "auto", "fit", "bg-color"}
    query = tuple(sorted((key, value) for key, value in urllib.parse.parse_qsl(parsed.query, keep_blank_values=True)
                         if key.lower() not in display_parameters and key.lower() not in TRACKING_PARAMETERS and not key.lower().startswith("utm_")))
    return parsed.hostname.lower(), parsed.port, urllib.parse.unquote(parsed.path), query


def photo_key(url: str, page_url: str) -> tuple | None:
    """同じ写真のサイズ違いを同じキーにする。書き方がはっきり決まっている形式だけを対象にする。"""
    key = source_image_key(url, page_url)
    if key is None:
        return None
    host, port, path, query = key
    # Wikimedia: thumb.wikimedia.org/…/thumb/a/ab/File.jpg/330px-File.jpg → upload.wikimedia.org/…/a/ab/File.jpg
    if host == "wikimedia.org" or host.endswith(".wikimedia.org"):
        match = re.fullmatch(r"(/[^/]+/[^/]+)/thumb(/[0-9a-f]/[0-9a-f]{2}/[^/]+)/[^/]*px-[^/]+", path)
        if match:
            path = match.group(1) + match.group(2)
        return "upload.wikimedia.org", port, path, ()
    directory, _, filename = path.rpartition("/")
    stem, dot, suffix = filename.rpartition(".")
    if not dot or "." + suffix.lower() not in IMAGE_SUFFIXES:
        return key
    # WordPress: photo-1024x575.jpg → photo.jpg
    if "/wp-content/uploads/" in path:
        trimmed = re.sub(r"-\d{2,5}x\d{2,5}$", "", stem)
        if trimmed:
            return host, port, f"{directory}/{trimmed}.{suffix.lower()}", query
    # 写真IDのフォルダー内の横幅だけのファイル名: …/0f126f330c25f0ee/640.jpg → …/0f126f330c25f0ee/
    parent = directory.rpartition("/")[2]
    if re.fullmatch(r"\d{2,4}", stem) and len(parent) >= 8 and re.search(r"\d", parent) and re.search(r"[a-z]", parent, re.I):
        return host, port, directory + "/", query
    return key


def same_article_link(linked: str, page_url: str, image_url: str) -> bool:
    """画像のリンク先が、同じ記事の写真拡大ページ・画像ページかを判断する。別記事へのカードは対象外。"""
    try:
        target = urllib.parse.urlsplit(urllib.parse.urljoin(page_url, linked))
        page = urllib.parse.urlsplit(page_url)
        image = urllib.parse.urlsplit(urllib.parse.urljoin(page_url, image_url))
    except ValueError:
        return False
    host = lambda value: (value.hostname or "").lower().removeprefix("www.")
    if not host(target) or host(target) != host(page):
        return False
    target_text = urllib.parse.unquote(target.path + "?" + target.query)
    page_path = urllib.parse.unquote(page.path).rstrip("/")
    # 記事のURLの下にある写真ページ（例: /article/123/photo/…）
    if page_path and urllib.parse.unquote(target.path).startswith(page_path + "/"):
        return True
    # 記事IDを含む写真一覧（例: /photo/list?article_id=123456）
    article_id = page_path.rpartition("/")[2].rpartition(".")[0] or page_path.rpartition("/")[2]
    if len(article_id) >= 5 and re.search(r"\d", article_id) and re.search(rf"(?:^|[^0-9A-Za-z]){re.escape(article_id)}(?:$|[^0-9A-Za-z])", target_text):
        return True
    # 画像ファイル名のIDを含む画像ページ（例: …/gazo/20200925s0004…p.html、Wikipediaのファイルページ）
    stem = urllib.parse.unquote(image.path).rpartition("/")[2].rpartition(".")[0]
    tokens = [stem] if len(stem) >= 12 else []
    tokens += [token for token in re.split(r"[_\-.]", stem) if len(token) >= 8 and re.search(r"\d", token)]
    return any(token in target_text for token in tokens)


def non_photo_reason(url: str, description: str = "") -> str | None:
    parsed = urllib.parse.urlsplit(url)
    path = urllib.parse.unquote(parsed.path).lower()
    formats = [value.lower() for key, value in urllib.parse.parse_qsl(parsed.query) if key.lower() in {"format", "fm", "ext"}]
    if Path(path).suffix in {".svg", ".svgz", ".ico"} or any(value in {"svg", "svg+xml", "ico"} for value in formats):
        return "SVG・アイコン形式は写真の対象外です"
    if re.search(r"(?:^|[/_.-])(logo|icon|sprite|favicon|spacer|loading|placeholder|noimage)(?:$|[/_.-])", path) or re.search(r"(?:ロゴ|アイコン|バナー)(?:画像)?\s*$|画像がありません|no[ -]?image|placeholder", description, re.I):
        return "ロゴ・アイコン・装飾画像は対象外です"
    return None


def person_name_evidence(metadata: dict, image_url: str, page_url: str, name: str) -> dict:
    wanted = normalized_name(name)
    image_key = photo_key(image_url, page_url)
    if not wanted or image_key is None:
        return {"matched": False, "method": "source_metadata", "reason": "照合に必要な氏名・画像URLがありません"}
    matches = [image for image in metadata.get("images", []) if any(photo_key(url, page_url) == image_key for url in image.get("urls", []))]
    eligible = []
    decorative = False
    for image in matches:
        if non_photo_reason(image_url, image.get("description", "")):
            decorative = True
            continue
        if not image.get("content", True):
            continue
        linked = image.get("linked_page")
        linked_key = photo_key(linked, page_url) if linked else None
        if linked_key is not None and linked_key != image_key:
            try:
                same_page = canonical_page_url(urllib.parse.urljoin(page_url, linked)) == canonical_page_url(page_url)
            except ValueError:
                continue
            # 別記事へのカードは除き、同じ記事の写真拡大ページへのリンクは認める。
            if not same_page and not same_article_link(linked, page_url, image_url):
                continue
        eligible.append(image)
    for image in eligible:
        description = image.get("description", "")
        if wanted in normalized_name(description):
            return {"matched": True, "method": "image_description", "evidence": description[:500]}
    page_names = [metadata.get("title", ""), *metadata.get("headings", []), *metadata.get("og_titles", [])]
    matching_title = next((text for text in page_names if wanted in normalized_name(text)), None)
    has_og_image = any(photo_key(url, page_url) == image_key for url in metadata.get("og_images", []))
    # og:image はページ自身の代表画像なので、本文外（ヘッダーのアイキャッチ等）に置かれていても根拠に使う。
    # ロゴ・装飾と判断した画像と同じ場合だけは使わない。
    if matching_title and (eligible or (has_og_image and not decorative)) and not non_photo_reason(image_url):
        method = "page_name_and_image_url" if eligible else "page_name_and_og_image"
        return {"matched": True, "method": method, "evidence": matching_title[:500]}
    reason = "掲載ページの本文・画像説明に対象名と候補画像の対応を確認できません（装飾・別記事の画像を除外）"
    return {"matched": False, "method": "source_metadata", "reason": reason}


SOURCE_METADATA_JS = r'''() => {
  const roots = 'article,main,[role="main"],[itemprop="articleBody"],.entry-content,.entryBody,.article-body,#entryBody';
  const hasContentRoot = Boolean(document.querySelector(roots));
  const isContent = element => {
    if (element.closest('nav,aside,footer,[role="navigation"],[role="banner"]')) return false;
    for (let node = element; node; node = node.parentElement) {
      const classes = String(node.className || '') + ' ' + (node.id || '');
      if (/recommend|related|ranking|breadcrumb|sns|share|social|advert|(^|[\s_-])(logo|icon|banner)([\s_-]|$)/i.test(classes)) return false;
    }
    return !hasContentRoot || Boolean(element.closest(roots));
  };
  const isImage = value => /\.(avif|webp|jpe?g|png|gif)(?:[?#]|$)/i.test(value || '');
  const srcset = value => (value || '').split(',').map(part => {
    const [url, size] = part.trim().split(/\s+/);
    return {url, size: parseFloat(size) || 0};
  }).sort((a,b) => b.size - a.size).map(item => item.url).filter(Boolean);
  const images = Array.from(document.images).map(image => {
    const link = image.closest('a')?.href;
    const sources = srcset(image.getAttribute('data-srcset') || image.getAttribute('srcset'));
    const original = image.getAttribute('data-original');
    const lazy = image.getAttribute('data-src') || image.getAttribute('data-lazy-src');
    return {
      urls: [image.currentSrc, image.src, original, lazy, link, ...sources].filter(Boolean),
      preferred_urls: [isImage(link) ? link : null, original, ...sources, lazy, image.currentSrc, image.src].filter(Boolean),
      description: [image.alt, image.title, image.closest('figure')?.querySelector('figcaption')?.innerText].filter(Boolean).join(' '),
      linked_page: link || null,
      content: isContent(image)
    };
  });
  const links = Array.from(document.querySelectorAll('a[href]')).map(link => ({
    url: link.href,
    description: [link.innerText, link.title, link.getAttribute('aria-label'), link.querySelector('img')?.alt].filter(Boolean).join(' '),
    rel: link.getAttribute('rel') || '',
    content: isContent(link)
  }));
  for (const link of links) {
    if (isImage(link.url) && link.content) images.push({urls:[link.url], preferred_urls:[link.url], description:link.description, linked_page:link.url, content:true});
  }
  return {
    title: document.title,
    headings: Array.from(document.querySelectorAll('h1')).map(e => e.innerText || ''),
    og_titles: Array.from(document.querySelectorAll('meta[property="og:title"]')).map(e => e.content),
    og_images: Array.from(document.querySelectorAll('meta[property="og:image"]')).map(e => e.content),
    images, links
  };
}
'''


def canonical_page_url(url: str) -> str:
    valid_url(url)
    parsed = urllib.parse.urlsplit(url)
    query = sorted((key, value) for key, value in urllib.parse.parse_qsl(parsed.query, keep_blank_values=True)
                   if not key.lower().startswith('utm_') and key.lower() not in {'fbclid', 'gclid', 'msclkid'})
    return urllib.parse.urlunsplit((parsed.scheme.lower(), parsed.netloc.lower(), parsed.path or '/', urllib.parse.urlencode(query), ''))


def read_source_metadata(page) -> dict:
    metadata = page.evaluate(SOURCE_METADATA_JS)
    if not isinstance(metadata, dict):
        raise ValueError("掲載ページの画像情報を読み取れません")
    return metadata


def load_source_page(page, url: str, cache: dict | None = None) -> dict:
    key = canonical_page_url(url)
    cached = cache.get(key) if cache is not None else None
    if cached and "error" in cached:
        raise ValueError(cached["error"])
    try:
        current_url = canonical_page_url(page.url)
    except ValueError:
        current_url = ""
    if cached and current_url == cached["final_url"]:
        return cached
    try:
        response = page.goto(url, wait_until="domcontentloaded", timeout=20000)
        check_access(page)
        if response and response.status >= 400:
            raise ValueError(f"掲載ページにアクセスできません (HTTP {response.status})")
        entry = {"final_url": canonical_page_url(page.url), "metadata": read_source_metadata(page)}
    except Exception as exc:
        if cache is not None:
            cache[key] = {"error": str(exc)}
        raise
    if cache is not None:
        cache[key] = entry
        cache[entry["final_url"]] = entry
    return entry


def page_image_candidates(metadata: dict, page_url: str, name: str, seen_urls: set[str], limit: int, origin: str, root_url: str):
    found = set()
    count = 0
    images = list(metadata.get("images", []))
    images += [{"urls": [url], "preferred_urls": [url], "content": True, "description": ""} for url in metadata.get("og_images", [])]
    for image in images:
        if limit >= 0 and count >= limit:
            return
        if not image.get("content", True):
            continue
        selected = None
        for value in image.get("preferred_urls", image.get("urls", [])):
            try:
                url = urllib.parse.urljoin(page_url, value)
                valid_url(url)
                if non_photo_reason(url, image.get("description", "")):
                    continue
                selected = url
                break
            except (TypeError, ValueError):
                continue
        if selected is None:
            continue
        key = source_image_key(selected, page_url)
        if key in found or selected in seen_urls:
            continue
        evidence = person_name_evidence(metadata, selected, page_url, name)
        if not evidence["matched"]:
            continue
        found.add(key)
        seen_urls.add(selected)
        count += 1
        description = image.get("description") or metadata.get("title") or "掲載ページ内の画像"
        yield {"title": description, "image_url": selected, "page_url": page_url,
               "discovery": origin, "parent_page_url": root_url}


def sibling_page_urls(metadata: dict, page_url: str, name: str, limit: int) -> list[str]:
    base = urllib.parse.urlsplit(canonical_page_url(page_url))
    directory = posixpath.dirname(base.path.rstrip('/'))
    wanted = normalized_name(name)
    choices = []
    seen = {canonical_page_url(page_url)}
    for link in metadata.get("links", []):
        try:
            url = canonical_page_url(urllib.parse.urljoin(page_url, link["url"]))
            parsed = urllib.parse.urlsplit(url)
        except (KeyError, TypeError, ValueError):
            continue
        if url in seen or parsed.netloc != base.netloc or posixpath.dirname(parsed.path.rstrip('/')) != directory:
            continue
        if Path(parsed.path).suffix.lower() not in {'', '.html', '.htm', '.php', '.asp', '.aspx', '.jsp'}:
            continue
        if re.search(r"(?:^|[/_?&=.-])(logout|signout|delete|remove|cart|checkout|purchase|login|signin|account|register|subscribe)(?:$|[/_?&=.-])", parsed.path + '?' + parsed.query, re.I):
            continue
        text = link.get("description", "")
        rel = link.get("rel", "")
        navigation = bool(re.search(r"next|prev", rel, re.I) or re.fullmatch(r"\s*[\d０-９]+\s*", text) or re.search(r"次[のへ頁]|前[のへ頁]|次ページ|前ページ|写真\s*\d|画像\s*\d|\b(next|previous|prev|part\s*\d)\b", text, re.I))
        named = wanted and wanted in normalized_name(text)
        if not named and not navigation:
            continue
        seen.add(url)
        choices.append((0 if named else 1, url))
    choices.sort(key=lambda item: item[0])
    selected = choices if limit == -1 else choices[:limit]
    return [url for _, url in selected]


def expanded_candidates(seeds, page, options, seen_urls: set[str], visited_pages: set[str], cache: dict, discovery: dict):
    for seed in seeds:
        yield {**seed, "discovery": "search"}
        if options.page_images == 0 or not seed.get("page_url"):
            continue
        try:
            key = canonical_page_url(seed["page_url"])
        except ValueError:
            continue
        if key in visited_pages:
            continue
        visited_pages.add(key)
        try:
            entry = load_source_page(page, seed["page_url"], cache)
            root_url = entry["final_url"]
            visited_pages.add(root_url)
            metadata = entry["metadata"]
            # 同階層のリンクはこの最初の掲載ページからだけ辿り、再帰しない。
            siblings = sibling_page_urls(metadata, root_url, options.name, options.sibling_pages)
            for candidate in page_image_candidates(metadata, root_url, options.name, seen_urls, options.page_images, "same_page", root_url):
                discovery["additional_candidates"] += 1
                yield candidate
            for sibling in siblings:
                if sibling in visited_pages:
                    continue
                visited_pages.add(sibling)
                try:
                    child = load_source_page(page, sibling, cache)
                    visited_pages.add(child["final_url"])
                    for candidate in page_image_candidates(child["metadata"], child["final_url"], options.name, seen_urls, options.page_images, "sibling_page", root_url):
                        discovery["additional_candidates"] += 1
                        yield candidate
                except Exception as exc:
                    discovery["errors"].append({"page_url": sibling, "reason": str(exc)})
                    print(f"関連ページの探索を省略: {sibling}: {exc}", flush=True)
        except Exception as exc:
            discovery["errors"].append({"page_url": seed["page_url"], "reason": str(exc)})
            print(f"掲載ページ内の探索を省略: {seed['page_url']}: {exc}", flush=True)


def check_person_name(source_page, candidate: dict, name: str) -> dict:
    # 顔認識ではなく、公開DOMの氏名・画像説明・画像URLを照合する。
    return person_name_evidence(read_source_metadata(source_page), candidate["image_url"], candidate["page_url"], name)


PERSON_PRESENCE_JS = r'''ObjC.import('Foundation');
ObjC.import('Vision');
function run(argv) {
  const url = $.NSURL.fileURLWithPath(argv[0]);
  const handler = $.VNImageRequestHandler.alloc.initWithURLOptions(url, $.NSDictionary.alloc.init);
  const faces = $.VNDetectFaceRectanglesRequest.alloc.init;
  const people = $.VNDetectHumanRectanglesRequest.alloc.init;
  people.upperBodyOnly = false;
  const requests = $.NSMutableArray.alloc.init;
  requests.addObject(faces);
  requests.addObject(people);
  if (!handler.performRequestsError(requests, null)) {
    throw new Error('Vision request failed');
  }
  const scores = request => {
    const result = request.results;
    const values = [];
    for (let index = 0; index < result.count; index++) values.push(Number(result.objectAtIndex(index).confidence));
    return values;
  };
  const faceScores = scores(faces);
  const personScores = scores(people);
  return JSON.stringify({method:'macos_vision', detected:faceScores.some(value => value >= .5) || personScores.some(value => value >= .5),
    face_count:faceScores.length, person_count:personScores.length,
    max_face_confidence:Math.max(0, ...faceScores), max_person_confidence:Math.max(0, ...personScores)});
}
'''


PERSON_PRESENCE_TIMEOUTS = (15, 30)


def person_presence(image: Path, work: Path) -> dict:
    helper = work / "person-presence.js"
    if not helper.exists() or helper.read_text(encoding="utf-8") != PERSON_PRESENCE_JS:
        helper.write_text(PERSON_PRESENCE_JS, encoding="utf-8")
    command = ["/usr/bin/osascript", "-l", "JavaScript", str(helper), str(image.resolve())]
    try:
        completed = None
        for attempt, timeout in enumerate(PERSON_PRESENCE_TIMEOUTS):
            try:
                completed = subprocess.run(command, text=True, capture_output=True, check=True, timeout=timeout)
                break
            except subprocess.TimeoutExpired as exc:
                # 大きな画像や初回起動で遅いだけのことがあるため、1回だけ待ち時間を延ばして再試行する。
                if attempt == len(PERSON_PRESENCE_TIMEOUTS) - 1:
                    raise PersonDetectionTimeout(f"人物検出が{timeout}秒以内に終わらないため、この候補を除外しました") from exc
        result = json.loads(completed.stdout)
        if not isinstance(result, dict) or not isinstance(result.get("detected"), bool):
            raise ValueError("人物検出の結果を読み取れません")
        return result
    except PersonDetectionTimeout:
        raise
    except (OSError, subprocess.SubprocessError, ValueError) as exc:
        detail = getattr(exc, "stderr", None) or str(exc)
        if isinstance(detail, bytes):
            detail = detail.decode("utf-8", errors="replace")
        lines = detail.strip().splitlines()
        detail = lines[0] if lines else type(exc).__name__
        raise PersonDetectionError("人物検出を実行できないため停止します: " + detail) from exc


def show_review_image(page, image_path: Path, document_path: Path) -> None:
    # 配信元のsandbox文書には操作UIを置かず、自分の確認ページで取得済みデータを表示する。
    source = html.escape(image_path.resolve().as_uri(), quote=True)
    document_path.write_text(
        '<!doctype html><html lang="ja"><head><meta charset="utf-8">'
        '<title>person-images — 画像の確認</title>'
        '<style>html,body{margin:0;background:#111;min-height:100%;}'
        'img{display:block;margin:auto;max-width:100vw;max-height:100vh;object-fit:contain;}</style>'
        '</head><body><img data-person-images-preview alt="確認する画像" src="' + source + '"></body></html>',
        encoding="utf-8")
    page.goto(document_path.resolve().as_uri(), wait_until="domcontentloaded")
    page.wait_for_function("""() => {
        const image = document.querySelector('img[data-person-images-preview]');
        return image && image.complete && image.naturalWidth > 0 && image.naturalHeight > 0;
    }""", timeout=10000)


def same_photo_matches(info: dict, others: list[dict]) -> list[dict]:
    """SHA256の完全一致か、保存済み画像との重複判定と同じ基準で同じ写真と判断したものを返す。"""
    exact = [item for item in others if item.get("sha256") == info["sha256"]]
    return exact or similar_images(info, others)


def remember_rejected(rejected: list[dict], data: bytes, info: dict, work: Path, image_url: str) -> None:
    """その回に「除外」を選んだ画像を、同じ写真の判定と比較表示のために作業フォルダーへ控える。"""
    folder = work / "rejected"
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / f"rejected_{len(rejected) + 1:03d}{FORMATS[info['format']]}"
    path.write_bytes(data)
    rejected.append({**info, "path": str(path), "image_url": image_url})


def process_candidate(candidate: dict, number: int, options, records: list[dict], source_page, image_page, work: Path, output: Path, *, source_cache: dict | None = None, rejected: list[dict] | None = None) -> dict:
    result = dict(candidate)
    if "error" in candidate:
        return {**result, "status": "excluded", "reason": candidate["error"]}
    image_url, page_url = candidate["image_url"], candidate["page_url"]
    reason = non_photo_reason(image_url)
    if reason:
        return {**result, "status": "excluded", "reason": reason}
    entry = load_source_page(source_page, page_url, source_cache)
    name_match = person_name_evidence(entry["metadata"], image_url, entry["final_url"], options.name)
    result["name_match"] = name_match
    if not name_match["matched"]:
        return {**result, "status": "excluded", "reason": name_match["reason"]}
    host = urllib.parse.urlsplit(page_url).hostname
    print(f"\n候補 {number} ({candidate.get('engine', 'google')}): {candidate['title']}\n掲載元: {page_url}\n重複判定中…", flush=True)
    # ブラウザーへ元URLを開く前に取得・形式・寸法を確認し、同じデータを判定・表示・保存に使う。
    data = download(image_url, page_url)
    info = inspect_image(data)
    result.update({key: value for key, value in info.items() if key not in {"hashes", "fingerprints"}})
    if min(info["width"], info["height"]) < options.min_size:
        return {**result, "status": "excluded", "reason": f"サイズ不足（{info['width']}×{info['height']}px、両辺{options.min_size}px以上が必要）"}
    exact_matches = [old["path"] for old in records if old["sha256"] == info["sha256"]]
    if exact_matches:
        return {**result, "status": "excluded", "reason": "既存・今回保存分とのSHA256完全一致", "matches": exact_matches}
    # その回に「除外」を選んだ写真と同じなら、同じか小さい版は確認せずに除外し、大きい版だけ選び直してもらう。
    larger_than_rejected = []
    rejected_same = same_photo_matches(info, rejected) if rejected else []
    if rejected_same:
        largest = max(rejected_same, key=lambda item: item["width"] * item["height"])
        result["rejected_matches"] = [item["image_url"] for item in rejected_same]
        if info["width"] * info["height"] <= largest["width"] * largest["height"]:
            return {**result, "status": "excluded",
                    "reason": f"今回除外した画像と同じ写真（除外済み {largest['width']}×{largest['height']}px、今回 {info['width']}×{info['height']}px）"}
        larger_than_rejected = [{**item, "label": f"EXCLUDED {index}"} for index, item in enumerate(rejected_same, 1)]
    similar = similar_images(info, records) + larger_than_rejected
    question = f"対象: {options.name}\n本人の写真で、採用条件に合う画像なら「保存」を選んでください。\n画像サイズ: {info['width']}×{info['height']}px\n掲載元: {host}\n掲載情報の一致根拠: {name_match['evidence'][:180]}\n掲載ページは別タブで確認できます。"
    review_page = image_page
    comparison_page = None
    temp = work / f"candidate_{number:03d}{FORMATS[info['format']]}"
    document = work / f"review_{number:03d}.html"
    comparison_document = work / f"compare_{number:03d}.html"
    try:
        temp.write_bytes(data)
        presence = person_presence(temp, work)
        result["person_presence"] = presence
        if not presence["detected"]:
            return {**result, "status": "excluded", "reason": "顔・人体を検出できないため確認対象から除外"}
        # 候補はいつも原寸で表示する。類似画像があるときは比較表を別タブに出し、両方を見比べられるようにする。
        show_review_image(image_page, temp, document)
        if similar:
            sheet = work / f"compare_{number:03d}.png"
            comparison(temp, similar, sheet)
            result["similar_matches"] = [item["path"] for item in similar if "label" not in item]
            result["similarity_metrics"] = [{key: item[key] for key in ("path", "distance", "image_correlation", "edge_correlation") if key in item} for item in similar]
            comparison_page = image_page.context.new_page()
            review_page = comparison_page
            show_review_image(comparison_page, sheet, comparison_document)
            if larger_than_rejected:
                question += "\n\n前に除外した写真の大きい版です（EXCLUDED が今回除外した画像、左端のNEWが候補画像。原寸は前のタブで確認できます）。\n大きい版なら保存したい場合は「保存」、不要なら「除外」を選んでください。"
            if len(similar) > len(larger_than_rejected):
                question += "\n\n類似する既存画像があります（EXISTING）。左端のNEWが候補画像です（原寸は前のタブで確認できます）。\n同じ写真なら「除外」、別の写真で保存したい場合は「保存」を選んでください。\nサイズ・切り抜き・圧縮・色調だけの違いは同じ写真です。"
        else:
            question += "\n人物・サイズ・重複チェック済みです。"
        should_save = ask(question, terminal=options.terminal, page=review_page)
    finally:
        if comparison_page is not None:
            comparison_page.close()
        temp.unlink(missing_ok=True)
        document.unlink(missing_ok=True)
        comparison_document.unlink(missing_ok=True)
    result["decision"] = "save" if should_save else "exclude"
    if not should_save:
        if rejected is not None:
            remember_rejected(rejected, data, info, work, image_url)
        reason = "比較・本人確認で除外" if similar else "本人・内容の確認で除外"
        return {**result, "status": "excluded", "reason": reason}
    path = save_exclusive(data, info, output, options.name)
    records.append({**info, "path": str(path)})
    print(f"保存: {path.name}", flush=True)
    return {**result, "status": "saved", "path": str(path)}


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(prog="person-images", description=__doc__)
    parser.add_argument("name", help="検索する人名")
    parser.add_argument("--engine", choices=("both", "google", "duckduckgo"), default="both", help="検索元（既定: both = Google と DuckDuckGo）")
    parser.add_argument("--duckduckgo-safesearch", choices=tuple(DUCKDUCKGO_SAFESEARCH), default="off", help="DuckDuckGoのセーフサーチ（既定: off = kp=-2）")
    parser.add_argument("--min-size", type=int, default=500, help="縦横それぞれの最小ピクセル数（既定: 500）")
    parser.add_argument("--count", type=int, default=-1, help="保存件数の上限（既定: -1で上限なし、1以上で件数指定）")
    parser.add_argument("--max-candidates", type=int, default=80)
    parser.add_argument("--page-images", type=int, default=30, help="掲載ページ・関連ページごとの追加画像上限（-1で上限なし、0で探索しない）")
    parser.add_argument("--sibling-pages", type=int, default=3, help="直接リンクされた同階層ページの上限（-1で上限なし、0で辿らない）")
    parser.add_argument("--root", type=Path, default=Path.home() / "Pictures/person-images")
    parser.add_argument("--dest", type=Path)
    parser.add_argument("--cache", type=Path, default=Path.home() / "Library/Caches/person-images")
    parser.add_argument("--terminal", action="store_true")
    parser.add_argument("--no-preview", action="store_true")
    options = parser.parse_args(argv)
    if not options.name.strip() or options.name in {".", ".."} or any(c in options.name for c in "/\\\x00\n\r"):
        parser.error("人名にパス区切りや制御文字は使用できません")
    if min(options.min_size, options.max_candidates) < 1:
        parser.error("サイズ・検索候補数は1以上で指定してください")
    if options.count != -1 and options.count < 1:
        parser.error("保存件数は-1（上限なし）または1以上で指定してください")
    if min(options.page_images, options.sibling_pages) < -1:
        parser.error("追加画像・関連ページの上限は-1（上限なし）または0以上で指定してください")
    if sys.platform != "darwin":
        parser.error("macOS専用です")
    if not Path("/Applications/Google Chrome.app").exists():
        parser.error("Google Chromeが見つかりません")
    from playwright.sync_api import sync_playwright
    urllib.request.install_opener(urllib.request.build_opener(PublicRedirectHandler))

    base = target_folder(options.root.expanduser().resolve(), options.name, options.dest)
    now = datetime.now(ZoneInfo("Asia/Tokyo"))
    output = base / f"検索追加_{now:%Y-%m-%d}"
    cache_root = options.cache.expanduser().resolve()
    work = cache_root / "runs" / f"{now:%Y%m%d-%H%M%S}-{os.getpid()}"
    work.mkdir(parents=True)
    removed_runs = remove_old_runs(work.parent, keep=work)
    base_key = hashlib.sha256(str(base).encode()).hexdigest()
    records, scan_errors = scan_existing(base, cache_root / "scan-cache" / (base_key + ".json"))
    index = cache_root / "indexes" / (base_key + ".json")
    known_urls = known_saved_urls(index, records)
    engines = ["google", "duckduckgo"] if options.engine == "both" else [options.engine]
    search_errors = {}
    safesearch_confirmations = {}
    results = []
    source_cache, visited_pages = {}, set()
    rejected = []  # その回に「除外」を選んだ画像（終了時に控えを削除する）
    discovery = {"additional_candidates": 0, "errors": []}
    print(f"対象: {options.name}\n保存先: {output}\n既存画像: {len(records)}枚\n記録: {work}", flush=True)
    print("本人と掲載元を確認し、採用条件に合う写真だけ「保存」を選んでください。ポスターや別人、未成年者の性的な画像は対象外です。", flush=True)
    failure = None
    preview_error = None
    chrome_cache_cleanup = None
    chrome_profile = options.cache.expanduser().resolve() / "chrome-profile"
    phase = "Chromeの起動"
    safesearch_confirmation = None

    def write_report(*, complete: bool = False) -> None:
        # 途中でも最後でも同じ形式で書き、異常終了後も同じ読み方で確認できるようにする。
        saved_count = sum(item["status"] == "saved" for item in results)
        report = {"person": options.name, "complete": complete, "minimum_size": options.min_size, "engines": engines, "duckduckgo_safesearch": options.duckduckgo_safesearch if "duckduckgo" in engines else None, "discovery": {**discovery, "visited_pages": len(visited_pages), "page_images_limit": options.page_images, "sibling_pages_limit": options.sibling_pages}, "search_errors": search_errors, "safesearch_confirmations": safesearch_confirmations, "count_limit": options.count, "saved_count": saved_count, "output": str(output), "results": results, "existing_scan_errors": scan_errors, "removed_old_runs": removed_runs, "interruption": failure, "interruption_stage": phase if failure else None, "safesearch_confirmation": safesearch_confirmation, "preview_error": preview_error, "chrome_cache_cleanup": chrome_cache_cleanup}
        temporary = work / "results.json.tmp"
        temporary.write_text(json.dumps(report, ensure_ascii=False, indent=2))
        temporary.replace(work / "results.json")

    try:
        with sync_playwright() as playwright:
            context = playwright.chromium.launch_persistent_context(str(chrome_profile), channel="chrome", headless=False, locale="ja-JP", accept_downloads=False, no_viewport=True, args=["--start-maximized", "--mute-audio"])
            try:
                context.set_default_timeout(8000)
                searches = []
                for engine in engines:
                    label = "Google" if engine == "google" else "DuckDuckGo"
                    phase = f"{label}画像検索の準備"
                    print(f"{label}画像検索で候補を探します。", flush=True)
                    search = context.pages[0] if not searches and not search_errors and context.pages else context.new_page()
                    try:
                        safesearch_confirmations[engine] = prepare_image_search(search, engine, options.name, terminal=options.terminal, safesearch=options.duckduckgo_safesearch)
                    except StopRun:
                        raise
                    except Exception as exc:
                        search_errors[engine] = str(exc)
                        print(f"{label}画像検索を利用できません: {exc}", flush=True)
                        continue
                    factory = image_candidates if engine == "google" else duckduckgo_image_candidates
                    searches.append((engine, factory(search, options.max_candidates, known_urls)))
                if not searches:
                    raise ValueError("利用できる画像検索がありません。検索元ごとのエラーを確認してください。")
                safesearch_confirmation = safesearch_confirmations.get("google")
                phase = "画像候補の確認・保存"
                source_page, image_page = context.new_page(), context.new_page()
                expanded = [(engine, expanded_candidates(seeds, source_page, options, known_urls, visited_pages, source_cache, discovery)) for engine, seeds in searches]
                for number, candidate in enumerate(combined_candidates(expanded, search_errors), 1):
                    try:
                        result = process_candidate(candidate, number, options, records, source_page, image_page, work, output, source_cache=source_cache, rejected=rejected)
                    except StopRun:
                        results.append({**candidate, "status": "excluded", "reason": "ユーザーによる終了"})
                        raise
                    except PersonDetectionError as exc:
                        results.append({**candidate, "status": "excluded", "reason": str(exc)})
                        raise
                    except Exception as exc:
                        result = {**candidate, "status": "excluded", "reason": str(exc).splitlines()[0]}
                    results.append(result)
                    if result["status"] == "saved":
                        remember_saved(index, result)
                    write_report()
                    if result["status"] == "excluded":
                        print("除外: " + result["reason"], flush=True)
                    if options.count > 0 and sum(item["status"] == "saved" for item in results) >= options.count:
                        break
            finally:
                try:
                    context.close()
                except BaseException:
                    chrome_cache_cleanup = {"removed": [], "errors": [], "skipped_reason": "Chromeを正常に終了できなかったため削除を省略しました"}
                    raise
                else:
                    chrome_cache_cleanup = cleanup_chrome_cache(chrome_profile)
    except (StopRun, KeyboardInterrupt) as exc:
        failure = str(exc) or "中断しました"
    except Exception as exc:
        failure = str(exc)
    finally:
        saved = [item for item in results if item["status"] == "saved"]
        if saved and not options.no_preview:
            try:
                subprocess.run(["/usr/bin/open", "-a", PREVIEW, *(item["path"] for item in saved)], check=True)
            except (OSError, subprocess.CalledProcessError) as exc:
                preview_error = str(exc)
        # 除外した画像の控えは同じ回の判定にだけ使い、終了時に削除する。
        shutil.rmtree(work / "rejected", ignore_errors=True)
        write_report(complete=True)
        print(f"\n保存 {len(saved)}枚 / 除外 {len(results) - len(saved)}件\n保存先: {output}\n除外理由・出典: {work / 'results.json'}")
        if failure:
            print(f"終了箇所: {phase}\n終了理由: {failure}", file=sys.stderr)
        if preview_error:
            print("プレビュー起動に失敗: " + preview_error, file=sys.stderr)
        if chrome_cache_cleanup:
            if chrome_cache_cleanup["removed"]:
                print("Chromeのキャッシュを削除しました: " + "、".join(chrome_cache_cleanup["removed"]))
            if chrome_cache_cleanup["skipped_reason"]:
                print("キャッシュ削除: " + chrome_cache_cleanup["skipped_reason"], file=sys.stderr)
            for error in chrome_cache_cleanup["errors"]:
                print(f"キャッシュ削除に失敗: {error['path']}: {error['reason']}", file=sys.stderr)
        for engine, error in search_errors.items():
            print(f"検索元のエラー ({engine}): {error}", file=sys.stderr)
    return 1 if failure or preview_error or search_errors else 0


if __name__ == "__main__":
    raise SystemExit(main())
PERSON_IMAGES_PYTHON
exec "${task_venv}/bin/python" -c "${task_code}" --cache "${task_cache}" "$@"
