"""Разбор вебхука AmoCRM (form-urlencoded): что за событие и какую сделку обрабатывать."""
import json
from dataclasses import dataclass
from typing import Optional

from . import audio, notes

NOTE_TEXT_KEYS = [
    "leads[note][0][note][text]",
    "unsorted[add][0][data][leads][0][notes][0][text]",
    "contacts[note][0][note][text]",
    "note[text]",
    "notes[0][text]",
    "leads[note][text]",
    "leads[note][0][text]",
    "unsorted[add][0][text]",
    "call[record][text]",
]
CONTACT_ID_KEYS = [
    "leads[note][0][note][element_id]",
    "unsorted[add][0][data][contacts][0][id]",
    "contacts[note][0][note][element_id]",
    "contacts[add][0][id]",
    "contact[id]",
    "contact_id",
    "element_id",
]


def first(data: dict, keys: list):
    for k in keys:
        v = data.get(k)
        if v is not None:
            return v[0] if isinstance(v, list) and v else v
    return None


@dataclass
class Event:
    kind: str                         # accepted_unsorted | call_note | skip
    reason: str = ""
    lead_id: Optional[int] = None     # для accepted_unsorted
    contact_id: Optional[str] = None  # для call_note: сделку ищем по контакту
    record_url: Optional[str] = None


def parse(data: dict) -> Event:
    """Без запросов в сеть: только решаем, что это за вебхук."""
    # Сделку приняли из «Неразобранного»
    if data.get("unsorted[delete][0][action]", [None])[0] == "accept":
        lead_id = first(data, ["unsorted[delete][0][accept_result][leads][0]", "unsorted[delete][0][accept_result][leads]"])
        if lead_id:
            return Event("accepted_unsorted", lead_id=lead_id)
        # без id сделки идём дальше и смотрим заметку

    text = first(data, NOTE_TEXT_KEYS)
    if not text:
        return Event("skip", "нет текста заметки")
    if not text.strip().startswith("{"):
        return Event("skip", "заметка не JSON (уже готовый текст)")
    try:
        call = json.loads(text)
    except ValueError:
        return Event("skip", "битый JSON в заметке")
    if not isinstance(call, dict):
        return Event("skip", "JSON в заметке не объект")

    url = notes.link_from_dict(call) or notes.audio_url_in_text(text)
    if not url:
        return Event("skip", "нет ссылки на запись")
    if audio.is_google_drive(url):
        return Event("skip", "ссылка Google Drive")

    contact_id = first(data, CONTACT_ID_KEYS) or call.get("created_by") or call.get("user_id")
    if not contact_id:
        return Event("skip", "нет id контакта")
    return Event("call_note", contact_id=contact_id, record_url=url)
