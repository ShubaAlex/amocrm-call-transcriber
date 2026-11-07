"""Что уже обработано: хранится на диске и переживает перезапуск."""
import json
import os
import threading
import time

from . import config, log

L = log.get("state")
KEEP_SECONDS = 30 * 86400


class State:
    def __init__(self, path: str = None):
        self.path = path or config.STATE_FILE
        self.lock = threading.Lock()
        self.in_progress = set()          # сделки, которые сейчас обрабатываются (только в памяти)
        self.done = {}                    # url записи -> время, когда заметка записана
        self.attempts = {}                # url записи -> {"n": попыток без результата, "t": время последней}
        self._load()

    def _load(self):
        try:
            with open(self.path) as f:
                d = json.load(f)
            self.done, self.attempts = d.get("done", {}), d.get("attempts", {})
        except FileNotFoundError:
            pass
        except Exception as e:
            L.warning("Не прочитала %s: %s — начинаю с пустого состояния", self.path, e)

    def _save(self):
        cut = time.time() - KEEP_SECONDS
        self.done = {k: v for k, v in self.done.items() if v > cut}
        self.attempts = {k: v for k, v in self.attempts.items() if v["t"] > cut}
        os.makedirs(os.path.dirname(self.path) or ".", exist_ok=True)
        tmp = self.path + ".tmp"
        with open(tmp, "w") as f:
            json.dump({"done": self.done, "attempts": self.attempts}, f)
        os.replace(tmp, self.path)

    def start(self, lead_id) -> bool:
        """True — можно брать сделку в работу; False — она уже в работе."""
        with self.lock:
            if lead_id in self.in_progress:
                return False
            self.in_progress.add(lead_id)
            return True

    def finish(self, lead_id):
        with self.lock:
            self.in_progress.discard(lead_id)

    def busy(self, lead_id) -> bool:
        with self.lock:
            return lead_id in self.in_progress

    def is_done(self, url: str) -> bool:
        with self.lock:
            return url in self.done

    def gave_up(self, url: str) -> bool:
        with self.lock:
            return self.attempts.get(url, {}).get("n", 0) >= config.MAX_ATTEMPTS_PER_RECORD

    def mark_done(self, url: str):
        with self.lock:
            self.done[url] = time.time()
            self.attempts.pop(url, None)
            self._save()

    def mark_failed(self, url: str) -> int:
        with self.lock:
            a = self.attempts.setdefault(url, {"n": 0, "t": 0})
            a["n"] += 1
            a["t"] = time.time()
            self._save()
            return a["n"]
