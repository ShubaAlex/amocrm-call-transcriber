"""Еженедельный отчёт: подсчёт и список проблемных звонков."""
from app import notes, report
from app.notes import RecordStatus
from app.processor import Processor
from app.state import State

OLD = 1_000_000_000   # давно: не «свежий»


class Amo:
    def call_notes(self, entity, since):
        if entity == "contacts":
            return []
        mk = lambda lead, url, dur: {"entity_id": lead, "created_at": since + 10,
                                     "params": {"link": url, "duration": dur} if url else {}}
        return [mk(1, "u1", 60),            # расшифрован (в state.done)
                mk(2, "u2a", 60),           # не последний в сделке 2
                mk(2, "u2b", 60),           # последний в сделке 2, не расшифрован -> проблема
                mk(3, None, 0),             # без записи
                mk(4, "u4", 3)]             # короче 5 с

    def lead(self, lead_id):
        return {"id": lead_id}


def test_counts_and_problems(tmp_path, monkeypatch):
    p = Processor(amo=Amo(), state=State(str(tmp_path / "s.json")), dry_run=True)
    p.state.mark_done("u1")
    monkeypatch.setattr(notes, "latest_record", lambda a, lead: RecordStatus(False, "u2b", 1, 60))
    monkeypatch.setattr(report, "FRESH_SECONDS", -10**10)
    r = report.collect(p)
    c = r["counts"]
    assert (c["total"], c["talks"], c["transcribed"], c["not_latest"], c["no_record"], c["short"]) == (5, 3, 1, 1, 1, 1)
    assert [x[1] for x in r["problems"]] == [2]
    text = report.render(r)
    assert "Всего звонков: 5" in text and "/leads/detail/2" in text
