"""Скачивание записи звонка во временный файл и очистка старых файлов."""
import glob
import os
import tempfile
import time

import requests
import urllib3

from . import config, log

urllib3.disable_warnings(urllib3.exceptions.InsecureRequestWarning)   # прокси АТС может быть без сертификата
L = log.get("audio")
RETRY_DELAYS = [2, 5, 10, 20, 30]
MIN_SIZE = 1000


def is_google_drive(url: str) -> bool:
    return "drive.google.com" in url or "drive.usercontent.google.com" in url


def proxied(url: str) -> str:
    if config.PBX_ORIGIN and config.PBX_PROXY:
        return url.replace(config.PBX_ORIGIN, config.PBX_PROXY)
    return url


def _download_once(url: str) -> str:
    r = requests.get(url, timeout=600, verify=False, stream=True)
    r.raise_for_status()
    total = int(r.headers.get("content-length", 0))
    tmp = tempfile.NamedTemporaryFile(delete=False, suffix=".mp3", prefix=config.TEMP_FILE_PREFIX)
    size = 0
    try:
        with tmp:
            for chunk in r.iter_content(chunk_size=8192):
                tmp.write(chunk)
                size += len(chunk)
        if total and size < total:
            raise IOError(f"Файл скачан не полностью: {size}/{total} bytes")
        if size < MIN_SIZE:
            raise IOError(f"Файл слишком маленький: {size} bytes")
    except Exception:
        os.unlink(tmp.name)
        raise
    L.info("Скачано %s (%d bytes)", os.path.basename(tmp.name), size)
    return tmp.name


def download(url: str) -> str:
    """Скачивает запись (до 5 попыток с паузами 2–30 с). Возвращает путь к временному mp3."""
    if is_google_drive(url):
        raise ValueError(f"Google Drive ссылки не поддерживаются: {url[:100]}")
    url = proxied(url)
    for attempt, delay in enumerate(RETRY_DELAYS, 1):
        try:
            return _download_once(url)
        except Exception as e:
            L.warning("Скачивание, попытка %d/%d: %s", attempt, len(RETRY_DELAYS), e)
            if attempt == len(RETRY_DELAYS):
                raise RuntimeError(f"Не удалось скачать файл: {e}") from e
            time.sleep(delay)


def remove(path: str):
    if path and os.path.exists(path):
        try:
            os.unlink(path)
        except OSError as e:
            L.warning("Не удалось удалить %s: %s", path, e)


def cleanup_old_files():
    """Удаляет временные mp3 старше MAX_FILE_AGE_HOURS (остатки после сбоев)."""
    limit = time.time() - config.MAX_FILE_AGE_HOURS * 3600
    n = 0
    for path in glob.glob(os.path.join(tempfile.gettempdir(), f"{config.TEMP_FILE_PREFIX}*.mp3")):
        try:
            if os.stat(path).st_ctime < limit:
                os.unlink(path)
                n += 1
        except OSError as e:
            L.warning("Не удалось удалить %s: %s", path, e)
    if n:
        L.info("Удалено старых временных файлов: %d", n)
