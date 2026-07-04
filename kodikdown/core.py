import csv
import json
import os
import random
import re
import time
from typing import Dict, List, Optional

import yt_dlp
from colorama import Fore, Style, init
from playwright.sync_api import sync_playwright

from .config import get_setting
from .locale import get_text

init(autoreset=True)

ORIGIN = "https://yummyani.me/"
DOWNLOAD_LOG = "download_log.csv"


def log(msg, color=Fore.WHITE):
    t = time.strftime("[%H:%M:%S]")
    print(f"{Fore.CYAN}{t} {color}{msg}{Style.RESET_ALL}")


def get_target_url(raw_url):
    url = raw_url.strip()
    if 'src="' in url:
        m = re.search(r'src="([^"]+)"', url)
        if m:
            url = m.group(1)

    if url.startswith("//"):
        url = "https:" + url

    return url if url.startswith("http") else None


def safe_filename(name: str, fallback: str = "video") -> str:
    name = (name or fallback).strip()
    name = re.sub(r'[<>:"/\\|?*\x00-\x1f]', '_', name)
    name = re.sub(r'\s+', ' ', name).strip(' ._')
    return name[:160] or fallback


def choose_stream(streams: List[str], preferred_quality: str = "720") -> str:
    """Pick a stream automatically by quality. preferred_quality examples: 720, 1080, best."""
    if not streams:
        raise ValueError("No streams")

    q_map: Dict[str, str] = {}
    for s in streams:
        res = "Unknown"
        if "1080" in s:
            res = "1080"
        elif "720" in s:
            res = "720"
        elif "480" in s:
            res = "480"
        elif "360" in s:
            res = "360"

        if res not in q_map or len(s) < len(q_map[res]):
            q_map[res] = s

    if preferred_quality == "best":
        for q in ["1080", "720", "480", "360", "Unknown"]:
            if q in q_map:
                return q_map[q]

    if preferred_quality in q_map:
        return q_map[preferred_quality]

    # Старый FORCE HD: если есть 360/480, пробуем заменить ссылку на 720.
    if preferred_quality == "720" and "720" not in q_map:
        for q in ["480", "360"]:
            if q in q_map:
                upd = q_map[q].replace("360.mp4", "720.mp4").replace("480.mp4", "720.mp4")
                if upd != q_map[q]:
                    return upd

    for q in ["1080", "720", "480", "360", "Unknown"]:
        if q in q_map:
            return q_map[q]

    return streams[-1]


def find_streams(target: str, timeout: int = 10) -> List[str]:
    streams: List[str] = []

    with sync_playwright() as p:
        browser = p.chromium.launch(headless=True, args=['--disable-blink-features=AutomationControlled'])
        ctx = browser.new_context(
            user_agent='Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/121.0.0.0 Safari/537.36',
            extra_http_headers={'Referer': ORIGIN, 'Origin': ORIGIN}
        )
        page = ctx.new_page()

        def on_req(req):
            u = req.url
            if ".m3u8" in u and "trash" not in u and u not in streams:
                log(get_text(get_setting("language"), 'status_found').format(u.split('/')[-1].split('?')[0]), Fore.GREEN)
                streams.append(u)

        page.on("request", on_req)

        try:
            html = f'<html><head><base href="{ORIGIN}"></head><body style="background:black;"><iframe src="{target}" width="100%" height="100%" frameborder="0"></iframe></body></html>'
            page.set_content(html)

            start = time.time()
            while time.time() - start < timeout:
                try:
                    page.mouse.click(640, 360)
                except Exception:
                    pass
                time.sleep(2)
        finally:
            browser.close()

    return streams


def append_download_log(path: str, row: dict):
    os.makedirs(path, exist_ok=True)
    log_path = os.path.join(path, DOWNLOAD_LOG)
    fields = ["time", "title", "source_url", "stream_url", "file_template", "status", "error"]
    exists = os.path.exists(log_path)
    with open(log_path, "a", newline="", encoding="utf-8-sig") as f:
        writer = csv.DictWriter(f, fieldnames=fields, delimiter=";")
        if not exists:
            writer.writeheader()
        writer.writerow({k: row.get(k, "") for k in fields})


def download_video(raw_url, title: Optional[str] = None, preferred_quality: str = "720", ask_quality: bool = True):
    lang = get_setting("language")
    path = get_setting("download_path")

    if not os.path.exists(path):
        os.makedirs(path, exist_ok=True)

    target = get_target_url(raw_url)
    if not target:
        log(get_text(lang, 'invalid_url'), Fore.RED)
        return None

    log(f"URL: {target}", Fore.CYAN)
    log(get_text(lang, 'status_browser_launch'), Fore.YELLOW)
    log(get_text(lang, 'status_searching'), Fore.YELLOW)
    streams = find_streams(target)

    if not streams:
        log(get_text(lang, 'error_no_links'), Fore.RED)
        append_download_log(path, {
            "time": time.strftime("%Y-%m-%d %H:%M:%S"),
            "title": title or "",
            "source_url": target,
            "status": "no_streams",
        })
        return None

    q_map = {}
    for s in streams:
        res = "Unknown"
        if "1080" in s:
            res = "1080p (Full HD)"
        elif "720" in s:
            res = "720p (HD)"
        elif "480" in s:
            res = "480p (SD)"
        elif "360" in s:
            res = "360p (Low)"
        if res not in q_map or len(s) < len(q_map[res]):
            q_map[res] = s

    final = None
    if ask_quality:
        print(f"\n{Fore.CYAN}--- {get_text(lang, 'menu_quality_select')} ---")
        opts = list(q_map.keys())
        for i, o in enumerate(opts, 1):
            print(f"{i}. {o}")
        try:
            idx = int(input(Fore.YELLOW + get_text(lang, 'input_prompt')).strip()) - 1
            final = q_map[opts[idx]] if 0 <= idx < len(opts) else None
        except Exception:
            final = None

    if not final:
        final = choose_stream(streams, preferred_quality=preferred_quality)

    log(get_text(lang, 'status_downloading'), Fore.GREEN)

    if title:
        fname = safe_filename(title)
    else:
        fname = f"Kodik_{''.join([str(random.randint(0, 9)) for _ in range(10)])}"

    file_template = os.path.join(path, f'{fname}.%(ext)s')
    y_opts = {
        'format': 'bestvideo+bestaudio/best',
        'outtmpl': file_template,
        'concurrent_fragment_downloads': 10,
        'http_headers': {
            'Referer': 'https://kodik.info/',
            'User-Agent': 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/121.0.0.0 Safari/537.36',
        },
        'nocheckcertificate': True,
        'quiet': False,
        'no_warnings': True,
    }

    try:
        with yt_dlp.YoutubeDL(y_opts) as ydl:
            ydl.download([final])
        append_download_log(path, {
            "time": time.strftime("%Y-%m-%d %H:%M:%S"),
            "title": title or fname,
            "source_url": target,
            "stream_url": final,
            "file_template": file_template,
            "status": "done",
        })
        log(get_text(lang, 'status_done').format(path), Fore.GREEN)
        return file_template
    except KeyboardInterrupt:
        log("\nAborted.", Fore.YELLOW)
        time.sleep(2)
        for f in os.listdir(path):
            if f.startswith(fname):
                try:
                    os.remove(os.path.join(path, f))
                except Exception:
                    pass
        raise
    except Exception as e:
        append_download_log(path, {
            "time": time.strftime("%Y-%m-%d %H:%M:%S"),
            "title": title or fname,
            "source_url": target,
            "stream_url": final,
            "file_template": file_template,
            "status": "error",
            "error": str(e),
        })
        log(get_text(lang, 'error_download').format(e), Fore.RED)
        return None


def parse_series_text(text: str) -> List[dict]:
    """Parses JS-like series entries, JSON list, or lines: title|url / title url / url."""
    items: List[dict] = []

    # JS/HTML format: { "title": "1-я серия", "url": "//..." }
    pattern = re.compile(
        r'[\{,]\s*["\']title["\']\s*:\s*["\'](?P<title>.*?)["\']\s*,\s*["\']url["\']\s*:\s*["\'](?P<url>.*?)["\']',
        re.S
    )
    for m in pattern.finditer(text):
        items.append({"title": m.group("title").strip(), "url": m.group("url").strip()})

    if items:
        return items

    # JSON fallback
    try:
        data = json.loads(text)
        if isinstance(data, list):
            for idx, x in enumerate(data, 1):
                if isinstance(x, dict) and x.get("url"):
                    items.append({"title": str(x.get("title") or f"Episode {idx:02d}"), "url": str(x["url"])})
            if items:
                return items
    except Exception:
        pass

    # Plain lines fallback
    for idx, line in enumerate(text.splitlines(), 1):
        line = line.strip().strip(',')
        if not line or line.startswith('#'):
            continue
        title = f"Episode {idx:02d}"
        url = line
        if '|' in line:
            title, url = [p.strip() for p in line.split('|', 1)]
        elif ' ' in line and 'kodikplayer.com' in line:
            left, right = line.rsplit(' ', 1)
            if 'kodikplayer.com' in right:
                title, url = left.strip(), right.strip()
        if get_target_url(url):
            items.append({"title": title, "url": url})

    return items


def batch_download_from_file(file_path: str, prefix: str = "", preferred_quality: str = "720"):
    path = get_setting("download_path")
    with open(file_path, "r", encoding="utf-8") as f:
        items = parse_series_text(f.read())

    if not items:
        log("В файле не найден список серий.", Fore.RED)
        return

    log(f"Найдено серий: {len(items)}", Fore.GREEN)
    for idx, item in enumerate(items, 1):
        title = item.get("title") or f"Episode {idx:02d}"
        full_title = f"{prefix} - {idx:02d} - {title}" if prefix else f"{idx:02d} - {title}"
        print(f"\n{Fore.MAGENTA}{'=' * 70}{Style.RESET_ALL}")
        log(f"{idx}/{len(items)}: {full_title}", Fore.MAGENTA)
        try:
            download_video(item["url"], title=full_title, preferred_quality=preferred_quality, ask_quality=False)
        except KeyboardInterrupt:
            log("Пакетная загрузка остановлена пользователем.", Fore.YELLOW)
            break

    log(f"Лог сохранён: {os.path.join(path, DOWNLOAD_LOG)}", Fore.CYAN)
