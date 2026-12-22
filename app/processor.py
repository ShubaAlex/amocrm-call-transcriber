"""Обработка сделки: последняя запись звонка -> расшифровка -> анализ -> заметка в сделку."""
import json
import os
import time
from concurrent.futures import ThreadPoolExecutor
from typing import Optional

from . import ai, audio, config, fields, formatting, log, notes
from .amo import Amo, AmoError
from .state import State

L = log.get("processor")


class Processor:
    def __init__(self, amo: Amo = None, state: State = None, dry_run: bool = None):
        self.amo = amo or Amo()
        self.state = state or State()
        self.dry_run = config.DRY_RUN if dry_run is None else dry_run
        self.pool = ThreadPoolExecutor(max_workers=config.MAX_WORKERS)
        self._graph = None
        self.transcripts = {}                 # url -> текст: если упал только анализ, повтор не платит за расшифровку
        self._claimed = {}                    # id сделки -> запись, которую она сейчас расшифровывает

    def submit(self, lead_id) -> bool:
        """Ставит сделку в очередь, если она ещё не в работе. Сделка помечается занятой сразу,
        чтобы следующий скан или вебхук не поставил её второй раз, пока она ждёт очереди."""
        if not self.state.start(lead_id):
            return False
        self.pool.submit(self._run, lead_id)
        return True

    def _run(self, lead_id):
        try:
            self.process(lead_id)
        except AmoError as e:
            self.state.add_pending(lead_id)
            L.warning("Сделка %s: AmoCRM не ответил (%s), повторю позже", lead_id, e)
        except Exception:
            L.exception("Сделка %s: необработанная ошибка", lead_id)
        finally:
            self.state.finish(lead_id)

    def claim_url(self, lead_id, url) -> bool:
        """Занимает запись на время прогона: ту же запись контакта не расшифровываем параллельно из другой сделки."""
        if not self.state.claim_url(url):
            return False
        self._claimed[lead_id] = url
        return True

    def process(self, lead_id) -> dict:
        """Прогоняет сделку через граф (app/graph.py). Итог для логов и /test-transcribe: {"status": ..., ...}."""
        if self._graph is None:
            from . import graph
            self._graph = graph.build(self)
        try:
            s = self._graph.invoke({"lead_id": lead_id})
        finally:
            url = self._claimed.pop(lead_id, None)
            if url:
                self.state.release_url(url)
        out = {"status": s.get("status", "error"), "reason": s.get("reason", "")}
        if out["status"] in ("error", "empty"):           # оборвалось — повторим сами, где бы сделка ни была
            self.state.add_pending(lead_id)
        else:                                               # ok или пропуск (готово, нет записи, короткий звонок, сдались)
            self.state.drop_pending(lead_id)
        if out["status"] == "ok":
            out.update(transcription=s["raw"], analysis=s["analysis"], note=s["note"], fields=s.get("fields", {}))
        elif s.get("note"):
            out["note"] = s["note"]
        return out

    _enums = None
    _enums_t = 0.0

    def fill_fields(self, lead_id, dialog: str) -> dict:
        """Поля сделки из разговора, только пустые. Ошибки здесь не мешают заметке — она уже записана."""
        try:
            if self._enums is None or time.time() - Processor._enums_t > 3600:    # списки из CRM раз в час
                Processor._enums = self.amo.field_enums([f for f in (fields.F_TYPE, fields.F_MANAGER) if f])
                Processor._enums_t = time.time()
            types = list(self._enums.get(fields.F_TYPE, {})) or fields.PRODUCT_TYPES
            update = fields.only_empty(fields.to_amo(fields.extract(dialog, types), self._enums), self.amo.lead(lead_id))
            shown = fields.describe(update, self._enums)
            if update and not self.dry_run:
                self.amo.update_lead_fields(lead_id, update)
            L.info("Сделка %s: поля %s%s", lead_id, shown or "—", " (DRY_RUN, не записаны)" if self.dry_run and update else "")
            return shown
        except Exception as e:
            L.warning("Сделка %s: поля не заполнены: %s", lead_id, e)
            return {}

    def write_note(self, lead_id, text: str) -> bool:
        if not self.dry_run:
            return self.amo.add_note(lead_id, text)
        os.makedirs(config.DRY_RUN_DIR, exist_ok=True)
        with open(os.path.join(config.DRY_RUN_DIR, f"{lead_id}_{int(time.time())}.txt"), "w") as f:
            f.write(text)
        return True

    # ---- источники сделок ----

    def lead_for_call(self, contact_id) -> Optional[int]:
        return self.amo.active_lead_for_contact(contact_id)

    def retry_pending(self) -> int:
        """Повтор сделок, где обработка оборвалась. Скан «Неразобранного» таких не увидит, если сделку уже перенесли."""
        ids = self.state.pending_leads()
        queued = sum(self.submit(i) for i in ids)
        if ids:
            L.info("Повтор недоделанных: сделок %d, поставлено в очередь %d", len(ids), queued)
        return queued

    def scan_calls(self) -> int:
        """Обход заметок о звонках по всей CRM, на любом этапе: звонки, которые не попали в «Неразобранное»
        и не прислали вебхук. В закрытых сделках — только звонки не длиннее CLOSED_LEAD_MAX_CALL_SECONDS."""
        now = int(time.time())
        since = self.state.calls_since or now - config.CALL_SCAN_LOOKBACK_HOURS * 3600
        found = [("leads", n) for n in self.amo.call_notes("leads", since - 60)]       # минута внахлёст
        found += [("contacts", n) for n in self.amo.call_notes("contacts", since - 60)]
        leads, skipped = {}, 0
        for entity, n in found:
            url = notes.audio_link(n)
            dur = notes._duration(n)
            if not url or self.state.is_done(url) or self.state.gave_up(url):
                continue
            if dur is not None and dur < config.MIN_CALL_SECONDS:
                continue
            if entity == "leads":
                lead = self.amo.lead(n.get("entity_id"))
            else:
                lead = self.amo.lead_for_contact_call(n.get("entity_id"))
            if not lead or lead.get("is_deleted"):
                continue
            if lead.get("closed_at") and dur is not None and dur > config.CLOSED_LEAD_MAX_CALL_SECONDS:
                skipped += 1
                continue
            leads[lead["id"]] = True
        queued = sum(self.submit(i) for i in leads)
        self.state.set_calls_since(now)
        if found:
            L.info("Обход звонков: заметок %d, сделок к проверке %d, поставлено в очередь %d, длинных в закрытых пропущено %d",
                   len(found), len(leads), queued, skipped)
        return queued

    def scan_unsorted(self) -> int:
        """Ставит в очередь все сделки из «Неразобранного»; проверка записи — уже в очереди."""
        ids = self.amo.unsorted_lead_ids()
        queued = sum(self.submit(i) for i in ids)
        L.info("Неразобранное: сделок %d, поставлено в очередь %d", len(ids), queued)
        return queued
