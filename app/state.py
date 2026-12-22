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
        self.pending = {}                 # id сделки -> время первого сбоя: обработка оборвалась, повторяем сами
        self.urls_in_progress = set()     # записи, которые сейчас расшифровываются (одна запись видна из нескольких сделок контакта)
        self.calls_since = 0              # обход заметок о звонках: до какого updated_at уже просмотрено
        self.report_week = ""             # неделя последнего отправленного отчёта (2026-W52)
        self._load()

    def _load(self):
        try:
            with open(self.path) as f:
                d = json.load(f)
            self.done, self.attempts, self.pending = d.get("done", {}), d.get("attempts", {}), d.get("pending", {})
            self.calls_since = d.get("calls_since", 0)
            self.report_week = d.get("report_week", "")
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
            json.dump({"done": self.done, "attempts": self.attempts, "pending": self.pending,
                       "calls_since": self.calls_since, "report_week": self.report_week}, f)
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

    def claim_url(self, url: str) -> bool:
        """True — запись можно расшифровывать; False — её уже расшифровывают из другой сделки."""
        with self.lock:
            if url in self.urls_in_progress or url in self.done:
                return False
            self.urls_in_progress.add(url)
            return True

    def release_url(self, url: str):
        with self.lock:
            self.urls_in_progress.discard(url)

    def set_calls_since(self, t: int):
        with self.lock:
            self.calls_since = t
            self._save()

    def set_report_week(self, week: str):
        with self.lock:
            self.report_week = week
            self._save()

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

    def add_pending(self, lead_id):
        with self.lock:
            if str(lead_id) not in self.pending:
                self.pending[str(lead_id)] = time.time()
                self._save()

    def drop_pending(self, lead_id):
        with self.lock:
            if self.pending.pop(str(lead_id), None) is not None:
                self._save()

    def pending_leads(self) -> list:
        """Сделки на повтор. Те, что не получились за RETRY_HOURS, снимаются с предупреждением в логе."""
        with self.lock:
            cut = time.time() - config.RETRY_HOURS * 3600
            expired = [k for k, t in self.pending.items() if t < cut]
            for k in expired:
                L.warning("Сделка %s: не удалось обработать за %d ч, больше не повторяю — проверьте вручную", k, config.RETRY_HOURS)
                del self.pending[k]
            if expired:
                self._save()
            return [int(k) for k in self.pending]

    def mark_failed(self, url: str) -> int:
        with self.lock:
            a = self.attempts.setdefault(url, {"n": 0, "t": 0})
            a["n"] += 1
            a["t"] = time.time()
            self._save()
            return a["n"]
