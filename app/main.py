"""HTTP-сервис: вебхук AmoCRM, /health, /test-transcribe/{lead_id}, /weekly-report и фоновые задачи."""
import asyncio
from contextlib import asynccontextmanager, suppress
from datetime import datetime
from urllib.parse import parse_qs

from fastapi import FastAPI, Request
from fastapi.responses import Response

from . import audio, config, log, report, webhook
from .processor import Processor

L = log.get("main")
proc: Processor = None


def is_working_hours() -> bool:
    return config.WORK_START_HOUR <= datetime.now(config.MSK).hour < config.WORK_END_HOUR


async def every(seconds: int, fn, only_working_hours=False):
    while True:
        await asyncio.sleep(seconds)
        if only_working_hours and not is_working_hours():
            continue
        try:
            await asyncio.to_thread(fn)            # запросы в AmoCRM не блокируют приём вебхуков
        except Exception:
            L.exception("Фоновая задача %s", fn.__name__)


@asynccontextmanager
async def lifespan(app: FastAPI):
    global proc
    proc = Processor()
    audio.cleanup_old_files()
    tasks = [asyncio.create_task(every(config.CLEANUP_INTERVAL_SECONDS, audio.cleanup_old_files)),
             asyncio.create_task(every(config.UNSORTED_SCAN_INTERVAL, proc.retry_pending, only_working_hours=True))]
    if config.UNSORTED_SCAN_ENABLED:
        tasks.append(asyncio.create_task(every(config.UNSORTED_SCAN_INTERVAL, proc.scan_unsorted, only_working_hours=True)))
    if config.REPORT_ENABLED:
        tasks.append(asyncio.create_task(every(3600, lambda: report.weekly_tick(proc))))
    if config.CALL_SCAN_ENABLED:
        tasks.append(asyncio.create_task(every(config.CALL_SCAN_INTERVAL, proc.scan_calls, only_working_hours=True)))
    L.info("Старт: whisper=%s, deepseek=%s, потоков %d, скан Неразобранного %s, обход звонков %s, DRY_RUN=%s",
           config.WHISPER_MODEL, config.DEEPSEEK_MODEL, config.MAX_WORKERS,
           f"каждые {config.UNSORTED_SCAN_INTERVAL} с" if config.UNSORTED_SCAN_ENABLED else "выключен",
           f"каждые {config.CALL_SCAN_INTERVAL} с" if config.CALL_SCAN_ENABLED else "выключен", config.DRY_RUN)
    yield
    for t in tasks:
        t.cancel()
        with suppress(asyncio.CancelledError):
            await t
    proc.pool.shutdown(wait=False)


app = FastAPI(lifespan=lifespan)


def handle_webhook(data: dict) -> str:
    ev = webhook.parse(data)
    if ev.kind == "skip":
        return ev.reason
    lead_id = ev.lead_id if ev.kind == "accepted_unsorted" else proc.lead_for_call(ev.contact_id)
    if not lead_id:
        return f"нет активной сделки у контакта {ev.contact_id}"
    return f"сделка {lead_id}: " + ("в очередь" if proc.submit(lead_id) else "уже в работе")


@app.post("/webhook")
async def webhook_endpoint(request: Request):
    data = parse_qs((await request.body()).decode())
    try:
        L.info("Вебхук: %s", await asyncio.to_thread(handle_webhook, data))
    except Exception:
        L.exception("Вебхук: ошибка, ключи %s", list(data))
    return Response(status_code=200)                # AmoCRM всегда получает 200, иначе будет слать повторно


@app.get("/health")
async def health():
    return {
        "status": "ok",
        "whisper_model": config.WHISPER_MODEL,
        "deepseek_model": config.DEEPSEEK_MODEL,
        "processing_leads": len(proc.state.in_progress),
        "processed_records": len(proc.state.done),
        "given_up_records": sum(1 for a in proc.state.attempts.values() if a["n"] >= config.MAX_ATTEMPTS_PER_RECORD),
        "max_workers": config.MAX_WORKERS,
        "unsorted_scan": config.UNSORTED_SCAN_ENABLED,
        "work_hours": f"{config.WORK_START_HOUR}:00 - {config.WORK_END_HOUR}:00 MSK",
        "dry_run": config.DRY_RUN,
    }


@app.get("/weekly-report")
async def weekly_report(days: int = 7, send: bool = False):
    """Текст еженедельного отчёта; send=1 — ещё и отправить владельцу. Наружу (nginx) не открыт."""
    text = await asyncio.to_thread(lambda: report.render(report.collect(proc, days)))
    sent = await asyncio.to_thread(report.send, text) if send else False
    return Response(text + ("\n\n[отправлено]" if sent else ""), media_type="text/plain; charset=utf-8")


@app.get("/test-transcribe/{lead_id}")
async def test_transcribe(lead_id: int):
    """Обработать одну сделку сразу и вернуть результат (в DRY_RUN заметка не пишется в AmoCRM)."""
    if not proc.state.start(lead_id):
        return {"status": "busy", "lead_id": lead_id}
    try:
        return {"lead_id": lead_id, **await asyncio.to_thread(proc.process, lead_id)}
    finally:
        proc.state.finish(lead_id)
