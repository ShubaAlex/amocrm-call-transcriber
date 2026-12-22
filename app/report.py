"""Еженедельный отчёт владельцу: сколько было звонков, сколько с разговором, сколько расшифровано,
и ссылки на сделки, где звонок не расшифрован без понятной причины (разбирать вручную).
Шлётся через Telegram-бота (HELPER_BOT_TOKEN / HELPER_OWNER_CHAT); GET /weekly-report показывает текст без отправки."""
import time
from collections import Counter
from datetime import datetime

import requests

from . import config, log, notes

L = log.get("report")
FRESH_SECONDS = 30 * 60          # совсем свежие звонки ещё могут быть в очереди — в проблемы не пишем


def collect(proc, days: int = 7) -> dict:
    amo, state = proc.amo, proc.state
    now = int(time.time())
    since = now - days * 86400
    found = [("leads", n) for n in amo.call_notes("leads", since)] + [("contacts", n) for n in amo.call_notes("contacts", since)]
    found = [(e, n) for e, n in found if n.get("created_at", 0) >= since]   # фильтр AmoCRM — по изменению, считаем по звонку

    c = Counter()
    problems = []
    leads, records = {}, {}
    for entity, n in found:
        c["total"] += 1
        url, dur = notes.audio_link(n), notes._duration(n)
        if not url:
            c["no_record"] += 1
            continue
        if dur is not None and dur < config.MIN_CALL_SECONDS:
            c["short"] += 1
            continue
        c["talks"] += 1
        if state.is_done(url):
            c["transcribed"] += 1
            continue
        key = (entity, n.get("entity_id"))
        if key not in leads:
            leads[key] = amo.lead(n.get("entity_id")) if entity == "leads" else amo.lead_for_contact_call(n.get("entity_id"))
        lead = leads[key]
        if not lead or lead.get("is_deleted"):
            c["no_lead"] += 1
            problems.append((n, None, dur, "нет сделки у контакта"))
            continue
        if lead["id"] not in records:
            records[lead["id"]] = notes.latest_record(amo, lead["id"])
        rec = records[lead["id"]]
        if rec.url == url and rec.transcribed:
            c["transcribed"] += 1
        elif rec.url != url:
            c["not_latest"] += 1                       # по правилу расшифровываем только последний звонок сделки
        elif lead.get("closed_at") and dur is not None and dur > config.CLOSED_LEAD_MAX_CALL_SECONDS:
            c["closed_long"] += 1
        elif now - n.get("created_at", now) < FRESH_SECONDS or state.busy(lead["id"]):
            c["in_queue"] += 1
        elif state.gave_up(url):
            c["gave_up"] += 1
            problems.append((n, lead["id"], dur, "не распознался за 3 попытки"))
        else:
            c["failed"] += 1
            problems.append((n, lead["id"], dur, "не расшифрован"))
    return {"days": days, "since": since, "counts": c, "problems": problems}


def render(r: dict) -> str:
    c = r["counts"]
    d1 = datetime.fromtimestamp(r["since"], config.MSK).strftime("%d.%m")
    d2 = datetime.now(config.MSK).strftime("%d.%m")
    not_done = c["talks"] - c["transcribed"]
    lines = [f"Звонки amoCRM за неделю {d1}–{d2}",
             f"Всего звонков: {c['total']}",
             f"Пустые: {c['no_record'] + c['short']} (без записи {c['no_record']}, короче {config.MIN_CALL_SECONDS} с — {c['short']})",
             f"С разговором: {c['talks']}",
             f"Расшифровано: {c['transcribed']}",
             f"Не расшифровано: {not_done}"]
    why = [("не последний звонок в сделке (так задумано)", c["not_latest"]),
           (f"длинный звонок в закрытой сделке (> {config.CLOSED_LEAD_MAX_CALL_SECONDS // 60} мин)", c["closed_long"]),
           ("ещё в очереди", c["in_queue"]),
           ("проблемные — см. ниже", c["gave_up"] + c["failed"] + c["no_lead"])]
    lines += [f"  • {t}: {v}" for t, v in why if v]
    if r["problems"]:
        lines.append("")
        lines.append("Проблемные, разобрать вручную:")
        for n, lead_id, dur, reason in sorted(r["problems"], key=lambda p: p[0].get("created_at", 0)):
            when = datetime.fromtimestamp(n.get("created_at", 0), config.MSK).strftime("%d.%m %H:%M")
            where = (f"https://{config.AMO_DOMAIN}/leads/detail/{lead_id}" if lead_id
                     else f"https://{config.AMO_DOMAIN}/contacts/detail/{n.get('entity_id')}")
            lines.append(f"{when}, {dur if dur is not None else '?'} с — {reason}\n{where}")
    else:
        lines.append("Проблемных нет.")
    return "\n".join(lines)


def send(text: str) -> bool:
    token, chat = config.HELPER_BOT_TOKEN, config.HELPER_OWNER_CHAT
    if not token or not chat:
        L.warning("Отчёт не отправлен: нет HELPER_BOT_TOKEN / HELPER_OWNER_CHAT")
        return False
    ok = True
    for i in range(0, len(text), 4000):                # лимит Telegram 4096 символов
        r = requests.post(f"https://api.telegram.org/bot{token}/sendMessage",
                          data={"chat_id": chat, "text": text[i:i + 4000], "disable_web_page_preview": "true"}, timeout=30)
        ok = ok and r.ok
        if not r.ok:
            L.warning("Отчёт: Telegram ответил %s", r.status_code)
    return ok


def weekly_tick(proc):
    """Раз в час: в понедельник в REPORT_HOUR по Москве — отчёт за прошлую неделю, один раз за неделю."""
    now = datetime.now(config.MSK)
    week = now.strftime("%G-W%V")
    if now.weekday() != config.REPORT_WEEKDAY or now.hour < config.REPORT_HOUR or proc.state.report_week == week:
        return
    text = render(collect(proc))
    if send(text):
        proc.state.set_report_week(week)
        L.info("Еженедельный отчёт отправлен")
