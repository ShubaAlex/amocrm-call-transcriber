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

    def process(self, lead_id) -> dict:
        """Прогоняет сделку через граф (app/graph.py). Итог для логов и /test-transcribe: {"status": ..., ...}."""
        if self._graph is None:
            from . import graph
            self._graph = graph.build(self)
        s = self._graph.invoke({"lead_id": lead_id})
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

    def scan_unsorted(self) -> int:
        """Ставит в очередь все сделки из «Неразобранного»; проверка записи — уже в очереди."""
        ids = self.amo.unsorted_lead_ids()
        queued = sum(self.submit(i) for i in ids)
        L.info("Неразобранное: сделок %d, поставлено в очередь %d", len(ids), queued)
        return queued
