"""Клиент AmoCRM API v4: только те запросы, что нужны сервису."""
import threading
from typing import Optional
import time

import requests
from requests.adapters import HTTPAdapter
from urllib3.util.retry import Retry

from . import config, log

L = log.get("amo")
TIMEOUT = 30
MIN_INTERVAL = 1 / 5            # AmoCRM пускает не больше 7 запросов в секунду; держим 5 на весь сервис


class AmoError(RuntimeError):
    """AmoCRM не ответил (лимит запросов, сбой). Сделку не трогаем, повторим на следующем скане:
    иначе неполученные заметки выглядели бы как «расшифровки нет» и звонок расшифровался бы второй раз."""


class Amo:
    def __init__(self, domain: str = None, token: str = None):
        self.base = f"https://{domain or config.AMO_DOMAIN}/api/v4"
        self.s = requests.Session()
        # AmoCRM рвёт простаивающие соединения: GET повторяем при обрыве (POST заметки — нет, чтобы не задвоить)
        # 429 (лимит) и 5xx тоже повторяем, с паузой (или сколько скажет Retry-After)
        retry = Retry(total=5, connect=3, read=3, status=5, backoff_factor=1, allowed_methods={"GET"},
                      status_forcelist=(429, 500, 502, 503, 504), respect_retry_after_header=True, raise_on_status=False)
        self.s.mount("https://", HTTPAdapter(max_retries=retry))
        self.s.headers["Authorization"] = f"Bearer {token or config.AMO_TOKEN}"

        self._lock = threading.Lock()
        self._last = 0.0

    def _throttle(self):
        with self._lock:
            wait = self._last + MIN_INTERVAL - time.monotonic()
            if wait > 0:
                time.sleep(wait)
            self._last = time.monotonic()

    def _get(self, path: str, **params):
        """200 -> JSON; 204 (пусто) и 404 (нет такого) -> None; остальное -> AmoError."""
        self._throttle()
        r = self.s.get(self.base + path, params=params or None, timeout=TIMEOUT)
        if r.status_code == 200:
            return r.json()
        if r.status_code in (204, 404):
            return None
        raise AmoError(f"GET {path} -> {r.status_code}")

    @staticmethod
    def _embedded(data, key: str) -> list:
        return (data or {}).get("_embedded", {}).get(key, [])

    def unsorted_lead_ids(self) -> list:
        data = self._get("/leads", **{
            "filter[statuses][0][pipeline_id]": config.UNSORTED_PIPELINE_ID,
            "filter[statuses][0][status_id]": config.UNSORTED_STATUS_ID,
            "limit": 250,
        })
        return [x["id"] for x in self._embedded(data, "leads") if x.get("id")]

    def call_notes(self, entity: str, since: int) -> list:
        """Заметки о звонках (входящие и исходящие) сделок или контактов, изменённые начиная с since."""
        out, page = [], 1
        while True:
            data = self._get(f"/{entity}/notes", **{
                "filter[note_type][0]": "call_in", "filter[note_type][1]": "call_out",
                "filter[updated_at][from]": since, "limit": 250, "page": page})
            batch = self._embedded(data, "notes")
            out += batch
            if len(batch) < 250:
                return out
            page += 1

    def lead_for_contact_call(self, contact_id) -> Optional[dict]:
        """Сделка для звонка контакта: первая открытая; если открытых нет — самая свежая закрытая."""
        leads = []
        for item in self.links("contacts", contact_id):
            if item.get("to_entity_type") == "leads":
                lead = self.lead(item.get("to_entity_id"))
                if lead and not lead.get("is_deleted"):
                    if not lead.get("closed_at"):
                        return lead
                    leads.append(lead)
        return max(leads, key=lambda l: l.get("closed_at") or 0, default=None)

    def lead(self, lead_id: int):
        return self._get(f"/leads/{lead_id}", **{"with": "contacts"})

    def lead_notes(self, lead_id: int) -> list:
        return self._embedded(self._get(f"/leads/{lead_id}/notes"), "notes")

    def contact_notes(self, contact_id: int) -> list:
        return self._embedded(self._get(f"/contacts/{contact_id}/notes"), "notes")

    def links(self, entity: str, entity_id: int) -> list:
        return self._embedded(self._get(f"/{entity}/{entity_id}/links"), "links")

    def lead_contact_ids(self, lead_id: int) -> set:
        """Контакты сделки: и через with=contacts, и через links (как в старой версии)."""
        ids = set()
        for c in self._embedded(self.lead(lead_id), "contacts"):
            if c.get("id"):
                ids.add(c["id"])
        for item in self.links("leads", lead_id):
            if item.get("to_entity_type") == "contacts" and item.get("to_entity_id"):
                ids.add(item["to_entity_id"])
        return ids

    def active_lead_for_contact(self, contact_id) -> int:
        """Первая незакрытая и неудалённая сделка контакта."""
        if not contact_id:
            return None
        for item in self.links("contacts", contact_id):
            if item.get("to_entity_type") != "leads":
                continue
            lead = self.lead(item.get("to_entity_id"))
            if lead and not lead.get("is_deleted") and not lead.get("closed_at"):
                return item["to_entity_id"]
        return None

    def field_enums(self, field_ids) -> dict:
        """{field_id: {"Ламинат": enum_id, ...}} для полей-списков сделки."""
        out = {}
        for fid in field_ids:
            f = self._get(f"/leads/custom_fields/{fid}") or {}
            out[fid] = {e["value"]: e["id"] for e in f.get("enums") or []}
        return out

    def update_lead_fields(self, lead_id: int, values: dict) -> bool:
        """values: {field_id: [{"value": ...} | {"enum_id": ...}]}"""
        self._throttle()
        r = self.s.patch(f"{self.base}/leads/{lead_id}", timeout=TIMEOUT,
                         json={"custom_fields_values": [{"field_id": k, "values": v} for k, v in values.items()]})
        if r.status_code not in (200, 201):
            L.error("Поля сделки %s не записаны: %s %s", lead_id, r.status_code, r.text[:300])
            return False
        return True

    def add_note(self, lead_id: int, text: str) -> bool:
        self._throttle()
        r = self.s.post(f"{self.base}/leads/{lead_id}/notes",
                        json=[{"note_type": "common", "params": {"text": text}}], timeout=TIMEOUT)
        if r.status_code not in (200, 201):
            L.error("Заметка в сделку %s не записана: %s %s", lead_id, r.status_code, r.text[:300])
            return False
        return True
