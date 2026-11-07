import json

from app import audio, notes, webhook

REC = "https://pbx.example.com/api/v2/call-records/record/2026-11-05/abc"


def test_audio_link_sources():
    assert notes.audio_link({"params": {"link": "https://x/a.mp3"}}) == "https://x/a.mp3"
    assert notes.audio_link({"params": {"text": json.dumps({"LINK": REC, "PHONE": "7999"})}}) == REC
    assert notes.audio_link({"params": {"text": "запись https://cdn.example.com/f.mp3 тут"}}) == "https://cdn.example.com/f.mp3"
    assert notes.audio_link({"params": {"text": "обычная заметка"}}) is None
    assert notes.audio_link({}) is None


def test_pbx_url_goes_through_proxy():
    assert audio.proxied(REC) == "http://10.0.0.1:8845/api/v2/call-records/record/2026-11-05/abc"


class FakeAmo:
    """Заметки сделки и контакта как в AmoCRM: created_at, params.text / params.link."""
    def __init__(self, lead_notes, contact_notes):
        self.ln, self.cn = lead_notes, contact_notes

    def lead_notes(self, lead_id):
        return self.ln

    def lead_contact_ids(self, lead_id):
        return {1}

    def contact_notes(self, cid):
        return self.cn


CALL = {"created_at": 100, "params": {"link": REC}}
DONE = {"created_at": 200, "params": {"text": "📞 Суть разговора:\n...\n\nДИАЛОГ\n..."}}


def test_latest_record_needs_transcription():
    r = notes.latest_record(FakeAmo([], [CALL]), 1)
    assert (r.transcribed, r.url, r.time) == (False, REC, 100)


def test_latest_record_already_transcribed():
    assert notes.latest_record(FakeAmo([DONE], [CALL]), 1).transcribed is True


def test_new_call_after_transcription_is_picked_up():
    newer = {"created_at": 300, "params": {"link": REC + "2"}}
    r = notes.latest_record(FakeAmo([DONE], [CALL, newer]), 1)
    assert (r.transcribed, r.url) == (False, REC + "2")


def test_webhook_unsorted_accept():
    ev = webhook.parse({"unsorted[delete][0][action]": ["accept"], "unsorted[delete][0][accept_result][leads][0]": ["42"]})
    assert (ev.kind, ev.lead_id) == ("accepted_unsorted", "42")


def test_webhook_call_note():
    ev = webhook.parse({"contacts[note][0][note][text]": [json.dumps({"LINK": REC})],
                        "contacts[note][0][note][element_id]": ["555"]})
    assert (ev.kind, ev.contact_id, ev.record_url) == ("call_note", "555", REC)


def test_webhook_skips():
    assert webhook.parse({"leads[add][0][id]": ["1"]}).kind == "skip"                                   # не звонок
    assert webhook.parse({"note[text]": ["📞 Суть разговора: готово"], "element_id": ["1"]}).kind == "skip"  # наша же заметка
    assert webhook.parse({"note[text]": ['{"link": "https://drive.google.com/x"}'], "element_id": ["1"]}).kind == "skip"
    assert webhook.parse({"note[text]": ["{битый"], "element_id": ["1"]}).kind == "skip"
