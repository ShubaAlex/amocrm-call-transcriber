"""Поиск записей звонков в заметках сделки и её контактов и проверка, расшифрована ли последняя."""
import json
import re
from dataclasses import dataclass
from typing import Optional

from .amo import Amo

MP3_RE = re.compile(r'https?://[^\s"]+\.mp3')
RECORD_RE = re.compile(r'https?://[^\s"]+/(?:record|call-records)/[^\s"]+')
JSON_LINK_RE = re.compile(r'\{[^{}]*"(?:LINK|link|record_link)"[^{}]*\}')


def link_from_dict(d: dict) -> Optional[str]:
    return d.get("LINK") or d.get("link") or d.get("record_link")


def audio_link(note: dict) -> Optional[str]:
    """Ссылка на запись из заметки: из params, из JSON внутри текста или первая ссылка на .mp3."""
    params = note.get("params") or {}
    link = params.get("link") or params.get("record_link") or params.get("LINK")
    if link:
        return link
    text = params.get("text") or ""
    m = JSON_LINK_RE.search(text)
    if m:
        try:
            link = link_from_dict(json.loads(m.group()))
            if link:
                return link
        except ValueError:
            pass
    m = MP3_RE.search(text)
    return m.group(0) if m else None


def audio_url_in_text(text: str) -> Optional[str]:
    if not text:
        return None
    m = MP3_RE.search(text) or RECORD_RE.search(text)
    return m.group(0) if m else None


def is_transcription(text: str) -> bool:
    return bool(text) and "Суть разговора:" in text and "ДИАЛОГ" in text


@dataclass
class RecordStatus:
    transcribed: bool             # у самой свежей записи уже есть расшифровка
    url: Optional[str]            # ссылка на самую свежую запись (None — записей нет)
    time: int = 0                 # created_at заметки с записью
    duration: Optional[int] = None  # длительность звонка в секундах из заметки (None — АТС не передала)


def latest_record(amo: Amo, lead_id: int) -> RecordStatus:
    """Берёт заметки сделки и всех её контактов, находит самую свежую запись звонка и смотрит,
    есть ли после неё заметка-расшифровка."""
    notes = list(amo.lead_notes(lead_id))
    for cid in amo.lead_contact_ids(lead_id):
        notes += amo.contact_notes(cid)
    notes.sort(key=lambda n: n.get("created_at", 0))           # сортировка устойчивая

    last = None
    for i, n in enumerate(notes):
        link = audio_link(n)
        if link:
            last = (i, link, n.get("created_at", 0), _duration(n))
    if last is None:
        return RecordStatus(False, None, 0)
    i, link, t, dur = last
    done = any(is_transcription((n.get("params") or {}).get("text", "")) for n in notes[i + 1:])
    return RecordStatus(done, link, t, dur)


def _duration(note: dict) -> Optional[int]:
    try:
        d = (note.get("params") or {}).get("duration")
        return None if d in (None, "") else int(d)
    except (TypeError, ValueError):
        return None
