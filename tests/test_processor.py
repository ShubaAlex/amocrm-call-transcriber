"""Сценарии обработки сделки с подменой AmoCRM, скачивания и ИИ."""
import pytest

from app import ai, audio, config, notes
from app.notes import RecordStatus
from app.processor import Processor
from app.state import State

URL = "https://pbx.example.com/rec/1"


class Amo:
    def __init__(self):
        self.written = []

    def add_note(self, lead_id, text):
        self.written.append((lead_id, text))
        return True


@pytest.fixture
def env(tmp_path, monkeypatch):
    amo = Amo()
    p = Processor(amo=amo, state=State(str(tmp_path / "state.json")), dry_run=False)
    calls = {"stt": 0, "llm": 0}
    fake = {"text": "алло, нужен ламинат",
            "analysis": {"summary": "Клиенту нужен ламинат.", "details": "", "improved_text": "Клиент: нужен ламинат"}}
    monkeypatch.setattr(notes, "latest_record", lambda a, lead: RecordStatus(False, URL, 1))
    monkeypatch.setattr(audio, "download", lambda url: str(tmp_path / "a.mp3"))
    monkeypatch.setattr(audio, "remove", lambda path: None)

    def stt(path):
        calls["stt"] += 1
        return fake["text"]
    monkeypatch.setattr(ai, "transcribe", stt)

    def llm(text):
        calls["llm"] += 1
        return fake["analysis"]
    monkeypatch.setattr(ai, "analyze", llm)
    return p, amo, calls, fake


def test_happy_path_writes_one_note(env):
    p, amo, calls, fake = env
    assert p.process(1)["status"] == "ok"
    assert len(amo.written) == 1 and "Суть разговора" in amo.written[0][1]
    assert p.process(1)["status"] == "skipped"            # та же запись второй раз не обрабатывается
    assert calls == {"stt": 1, "llm": 1}


def test_silent_record_given_up_after_limit(env):
    p, amo, calls, fake = env
    fake["text"] = ""
    for _ in range(config.MAX_ATTEMPTS_PER_RECORD + 2):
        p.process(1)
    assert calls["stt"] == config.MAX_ATTEMPTS_PER_RECORD    # дальше запись не трогаем и не платим
    assert amo.written == []


def test_failed_analysis_writes_nothing_and_reuses_transcript(env):
    p, amo, calls, fake = env
    fake["analysis"] = {"error": "402 insufficient credits"}
    assert p.process(1)["status"] == "error"
    assert amo.written == []                                 # заметку с ошибкой в CRM не пишем
    fake["analysis"] = {"summary": "ok", "details": "", "improved_text": "Клиент: да"}
    assert p.process(1)["status"] == "ok"
    assert calls["stt"] == 1                                  # повтор не платит за расшифровку второй раз


def test_lead_is_not_queued_twice(env):
    p, _, _, _ = env
    assert p.state.start(7) is True
    assert p.submit(7) is False                               # уже в работе


def test_fields_filled_only_after_note(env, monkeypatch):
    p, amo, calls, fake = env
    monkeypatch.setattr(config, "FILL_FIELDS", True)
    seen = []
    monkeypatch.setattr(p, "fill_fields", lambda lead, dialog: seen.append(dialog) or {"Тип товара": "Ламинат"})
    r = p.process(1)
    assert r["status"] == "ok" and r["fields"] == {"Тип товара": "Ламинат"}
    assert seen == ["Клиент: нужен ламинат"]                 # поля — из улучшенного диалога


def test_no_fields_when_analysis_failed(env, monkeypatch):
    p, amo, calls, fake = env
    monkeypatch.setattr(config, "FILL_FIELDS", True)
    monkeypatch.setattr(p, "fill_fields", lambda *a: (_ for _ in ()).throw(AssertionError("не должно вызываться")))
    fake["analysis"] = {"error": "down"}
    assert p.process(1)["status"] == "error"


def test_short_call_skipped_without_download(env, monkeypatch):
    p, amo, calls, fake = env
    monkeypatch.setattr(notes, "latest_record", lambda a, lead: RecordStatus(False, URL, 1, 3))
    monkeypatch.setattr(audio, "download", lambda url: pytest.fail("короткий звонок не скачиваем"))
    r = p.process(1)
    assert r["status"] == "skipped" and "короткий" in r["reason"]
    assert calls == {"stt": 0, "llm": 0}


def test_failed_lead_retried_until_done(env):
    p, amo, calls, fake = env
    fake["analysis"] = {"error": "502 provider down"}
    assert p.process(5)["status"] == "error"
    assert p.state.pending_leads() == [5]                     # повторим сами, даже если сделку увели из «Неразобранного»
    fake["analysis"] = {"summary": "ok", "details": "", "improved_text": "Клиент: да"}
    assert p.process(5)["status"] == "ok"
    assert p.state.pending_leads() == []


def test_pending_expires_after_retry_window(env, monkeypatch):
    p, _, _, _ = env
    p.state.add_pending(9)
    p.state.pending[str(9)] -= config.RETRY_HOURS * 3600 + 1
    assert p.state.pending_leads() == []                      # сдались, в логе предупреждение
