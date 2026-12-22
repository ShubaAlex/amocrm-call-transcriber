"""Обработка звонка как граф LangGraph.

    find_record ─┬─(расшифровано / нет записи / уже обработано или в работе / короче 5 с / сдались)─► END
                 ├─(текст уже есть в кэше: упал только анализ)──► analyze
                 └─► download ─(ошибка)─► END
                        └─► transcribe ─(пусто / ошибка)─► END
                               └─► analyze ─(оба провайдера упали)─► END
                                      └─► write_note ─(CRM не принял)─► END
                                             └─► fill_fields ─► END

Каждый узел меняет только своё поле состояния, все переходы видны в одном месте (build).
END — конец одного прогона. Если прогон оборвался (status error/empty), Processor ставит сделку в список повторов."""
from typing import Optional, TypedDict

from langgraph.graph import END, START, StateGraph

from . import ai, audio, config, formatting, log, notes

L = log.get("graph")


class CallState(TypedDict, total=False):
    lead_id: int
    url: Optional[str]
    path: Optional[str]
    raw: Optional[str]
    analysis: dict
    note: str
    fields: dict
    status: str              # ok | skipped | empty | error
    reason: str


def build(proc):
    """proc — Processor: даёт amo, state, кэш расшифровок, dry_run и запись заметки/полей."""

    def find_record(s: CallState) -> CallState:
        rec = notes.latest_record(proc.amo, s["lead_id"])
        if rec.transcribed:
            return {"status": "skipped", "reason": "уже расшифровано"}
        if not rec.url:
            return {"status": "skipped", "reason": "нет записей звонков"}
        if proc.state.is_done(rec.url):
            return {"status": "skipped", "reason": "запись уже обработана"}
        if proc.state.gave_up(rec.url):
            return {"status": "skipped", "reason": f"запись не распознаётся после {config.MAX_ATTEMPTS_PER_RECORD} попыток"}
        if rec.duration is not None and rec.duration < config.MIN_CALL_SECONDS:   # бесплатно: не скачиваем и не платим за расшифровку
            return {"status": "skipped", "reason": f"короткий звонок ({rec.duration} с)"}
        if not proc.claim_url(s["lead_id"], rec.url):                            # защита от двойной расшифровки
            return {"status": "skipped", "reason": "запись уже расшифровывается из другой сделки"}
        L.info("Сделка %s: новая запись %s", s["lead_id"], rec.url[:100])
        return {"url": rec.url, "raw": proc.transcripts.get(rec.url)}

    def download(s: CallState) -> CallState:
        try:
            return {"path": audio.download(s["url"])}
        except Exception as e:
            n = proc.state.mark_failed(s["url"])
            L.error("Сделка %s: не скачалась запись (попытка %d): %s", s["lead_id"], n, e)
            return {"status": "error", "reason": f"не скачалась: {e}"}

    def transcribe(s: CallState) -> CallState:
        try:
            raw = ai.transcribe(s["path"])
        except Exception as e:                                   # сбой сервиса — попытку не считаем
            L.error("Сделка %s: ошибка расшифровки: %s", s["lead_id"], e)
            return {"status": "error", "reason": f"ошибка расшифровки: {e}"}
        finally:
            audio.remove(s["path"])
        if not raw:
            n = proc.state.mark_failed(s["url"])
            L.warning("Сделка %s: пустая расшифровка (тишина/гудки), попытка %d из %d", s["lead_id"], n, config.MAX_ATTEMPTS_PER_RECORD)
            return {"status": "empty", "reason": "речь не распознана"}
        proc.transcripts[s["url"]] = raw
        return {"raw": raw}

    def analyze(s: CallState) -> CallState:
        result = ai.analyze(s["raw"])
        if "error" in result:                                    # заметку с ошибкой в CRM не пишем, повторим на скане
            L.error("Сделка %s: анализ не удался, повторю на следующем скане: %s", s["lead_id"], result["error"])
            return {"status": "error", "reason": f"анализ не удался: {result['error']}"}
        return {"analysis": result, "note": formatting.build_note(result, s["raw"])}

    def write_note(s: CallState) -> CallState:
        if not proc.write_note(s["lead_id"], s["note"]):
            return {"status": "error", "reason": "AmoCRM не принял заметку"}
        proc.state.mark_done(s["url"])
        proc.transcripts.pop(s["url"], None)
        L.info("Сделка %s: расшифровка записана%s", s["lead_id"], " (DRY_RUN, в файл)" if proc.dry_run else "")
        return {"status": "ok"}

    def fill_fields(s: CallState) -> CallState:
        return {"fields": proc.fill_fields(s["lead_id"], s["analysis"].get("improved_text") or s["raw"])}

    stop_or = lambda nxt: (lambda s: END if s.get("status") else nxt)

    g = StateGraph(CallState)
    for name, fn in [("find_record", find_record), ("download", download), ("transcribe", transcribe),
                     ("analyze", analyze), ("write_note", write_note), ("fill_fields", fill_fields)]:
        g.add_node(name, fn)
    g.add_edge(START, "find_record")
    g.add_conditional_edges("find_record", lambda s: END if s.get("status") else ("analyze" if s.get("raw") else "download"),
                            ["download", "analyze", END])
    g.add_conditional_edges("download", stop_or("transcribe"), ["transcribe", END])
    g.add_conditional_edges("transcribe", stop_or("analyze"), ["analyze", END])
    g.add_conditional_edges("analyze", stop_or("write_note"), ["write_note", END])
    g.add_conditional_edges("write_note", lambda s: "fill_fields" if s.get("status") == "ok" and config.FILL_FIELDS else END,
                            ["fill_fields", END])
    g.add_edge("fill_fields", END)
    return g.compile()
