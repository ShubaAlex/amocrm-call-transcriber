# AmoCRM Call Transcriber

**[Русская версия](README.md)**

A service that automatically transcribes phone calls from AmoCRM (a CRM popular in Russia/CIS). For each call it posts a short summary and a readable, role-separated dialogue to the deal, and fills deal fields: product type, product name, area (m²), discount and manager. Nobody has to listen to the recording: everything discussed with the client is visible right in the deal card.

**What appears in the deal** — a real call (in Russian), names and company replaced ([full note](docs/example_note.txt)):

```text
📞 Суть разговора:
Оператор перезвонил по пропущенному: клиенту нужен матовый однокомпонентный лак для паркета
Berger, 15 литров. Оператор назвал цену 14 950 ₽ за 5 л, проверил остатки — лак есть на
складе, привезут во вторник. Двухкомпонентный — около 40 000 ₽, грунтовка под
однокомпонентный не обязательна. Клиент приедет в магазин, внесёт предоплату 50 % и
посмотрит паркет под лаком, чтобы оценить оттенок.
Товар: лак Berger однокомпонентный, матовый
Количество: 15 л (3 банки по 5 л)
Цена: 14 950 ₽ за 5 л
Результат: клиент приедет в магазин, предоплата 50 %, доставка во вторник

ДИАЛОГ
──────────────────────────────

Оператор
│ Здравствуйте, это «Демо-Паркет». У нас пропущенный вызов с вашего номера.

_________________________Клиент
_________________________│ Да, здравствуйте. Подскажите, у вас есть матовый лак для паркета Berger?

Оператор
│ В магазине на полке нет, привозим со склада. Вам однокомпонентный или
│ двухкомпонентный?

_________________________Клиент
_________________________│ Наверное, однокомпонентный. Сколько стоит и сколько ждать?

Оператор
│ Однокомпонентный Berger — 14 950 рублей за 5 литров. Какой объём нужен?

_________________________Клиент
_________________________│ 15 литров, матовый.

Оператор
│ Сейчас проверю остатки… На складе есть, привезём во вторник.

…
```

In production at an online flooring store since June 2026. The current version is a modular LangGraph / LangChain application with tests; its behaviour was verified against the previous version on real data.

## Problem

- Calls go through a cloud PBX; the recording lands in AmoCRM as a link in a contact note.
- Managers don't have time to re-listen to calls. Details such as article, area and price get lost, and the head of sales can't review conversations.
- Deal fields ("what the client wanted", "how many m²") are filled in inconsistently.
- Goal: every new call becomes text, then a summary, then a note and fields in the deal, with no human involved.

## Business impact

- **Calls are processed automatically.** The full pipeline on a real recording takes about 16 seconds.
- **Supervision without listening.** The head of sales reads the conversation like a chat transcript, with product, quantity, price and agreements up front.
- **Deal fields come from the conversation.** Only empty fields are filled, and only with values that match the CRM's option lists, so manual input is never overwritten.
- **Less wasted AI spend.** Log analysis showed that 90 of 115 paid transcriptions over 3 days were retries of the same empty recordings (silence, dial tones). Calls shorter than 5 seconds are now skipped for free using the duration from the AmoCRM note, and any other empty recording is tried at most 3 times.
- **Works when an AI provider is down.** Both transcription and analysis have a fallback provider. If both fail, no error note is written to the CRM.

## How it works

```mermaid
flowchart TD
    S([start]) --> F[find_record<br/>latest recording in deal and contacts]
    F -->|already transcribed / no recordings /<br/>done / call under 5 s / 3 empty attempts| E([end])
    F -->|transcript cached:<br/>only analysis failed last time| A
    F --> D[download<br/>5 retries]
    D -->|error| E
    D --> T[transcribe<br/>OpenRouter → ProxyAPI]
    T -->|silence / failure| E
    T --> A[analyze<br/>LangChain: DeepSeek + fallback]
    A -->|both providers failed| E
    A --> N[write_note]
    N -->|CRM rejected| E
    N --> FF[fill_fields<br/>structured output → deal fields]
    FF --> E
```

`end` is the end of one run, not "call forgotten". If a run stops on an error or an empty transcript, the deal goes to a retry list (`state.json`) and runs through the graph again 5 minutes later: an empty recording at most 3 times, a failure until it succeeds, for up to 24 hours.

- **Events.** The AmoCRM webhook, a background scan of the "Unsorted" stage every 5 minutes (the recording sometimes appears after the webhook), a scan of new call notes across the whole CRM every 5 minutes (calls from known clients skip "Unsorted" and their webhook carries no recording), and the service's own retry list of deals whose run was cut short, so a deal already moved out of "Unsorted" is not lost when a provider fails. Deals go to a 3-worker queue, and a deal already in progress is never queued twice.
- **Processing graph.** Each call runs through a LangGraph `StateGraph` ([app/graph.py](app/graph.py)). Every node updates its own part of `CallState`, and all branches are declared in one place. Graph state lives only for one run: no LangGraph checkpointer is used.
- **Transcription.** `gpt-4o-mini-transcribe` via OpenRouter, falling back to ProxyAPI on any error.
- **Analysis.** A LangChain chain, `prompt | ChatOpenAI(...).with_fallbacks([...]) | StrOutputParser()`, using DeepSeek V4 Flash.
- **Deal fields.** Pydantic `DealFields` via `with_structured_output`, with a retry on malformed JSON and then the fallback provider. Option lists are read from AmoCRM hourly.
- **Idempotency without an extra database.** The service checks CRM data directly: the latest recording must be followed by a transcription note. Repeated webhooks, scans and restarts therefore never create duplicates. Processing state across restarts (done records, empty attempts) is kept by the service itself in `data/state.json` (`state.py`), not by LangGraph.

## Engineering highlights

| Problem | Solution |
|---|---|
| Empty recordings were re-transcribed every 5 minutes all day (90 of 115 paid calls in 3 days). | Two filters. A free one: calls shorter than 5 seconds (duration is in the AmoCRM note) are never downloaded or sent for transcription. Duration doesn't catch everything (a client may listen to the IVR and hang up), so a per-recording attempt counter gives up after 3 empty results. Provider outages don't count as attempts. |
| The scan only sees the "Unsorted" stage. If a manager had already moved the deal on and a provider failed at that moment, the call would stay untranscribed and nobody would know. | A retry list of unfinished deals in `state.json`: a run that stops early adds the deal, a background task retries it every 5 minutes, success or a deliberate skip removes it. After 24 hours without success, a warning goes to the log. |
| Calls from returning clients were never transcribed: the PBX creates the deal straight in a working stage (or adds the call to an open deal), and the webhook has no note text. Only 30 of 90 calls in a week were transcribed. | A scan of call notes (`call_in`, `call_out`) on deals and contacts every 5 minutes, with the checkpoint kept in `state.json`. A contact's call goes to the open deal, or to the latest closed one if none is open; in closed deals only calls up to 5 minutes are transcribed. While a recording is being transcribed it is locked, so a long call is never sent twice from another deal of the same contact. |
| Nobody could tell how many calls were actually transcribed. | A weekly Telegram report to the owner: total calls, calls with a conversation, transcribed, the reasons for the rest, and links to problem deals for manual review (`app/report.py`, `GET /weekly-report` for a preview). |
| An AI provider ran out of credit, and the old version posted "analysis error" notes on every scan. | A fallback provider at every step. If both fail, the graph stops before writing, the deal is retried on the next scan, and the cached transcript is reused. |
| Parallel processing hit the AmoCRM rate limit (7 req/s, HTTP 429). Notes that failed to load looked like "not transcribed", which would mean a duplicate. | A global 5 req/s throttle and retries for 429/5xx. If AmoCRM still fails, `AmoError` is raised and the deal is left untouched. |
| The model emitted `**` and sometimes swapped client and operator. | Prompt rules (decide roles from the meaning of the whole call, no markdown) plus markdown stripping, validated on 6 past calls before rollout. |
| Extracted fields could be wrong (an invented product type or manager). | Values are validated against CRM option lists. The manager is set only if they introduced themselves, and only empty fields are filled. |
| Refactoring a live service without breaking notes. | Equivalence tests against the old code: note format, prompt and parsing match exactly. Decisions match on 35 webhooks and 30 live deals (read-only). The new version first ran in `DRY_RUN` alongside the old one, with one-command rollback. |

## Run

```bash
cp .env.example .env        # AmoCRM and AI provider keys, deal field ids
docker compose up -d --build
curl localhost:8000/health
pip install -r requirements.txt -r requirements-dev.txt && pytest -q   # 28 tests, no network
```

`DRY_RUN=1` writes notes to `data/dry_run/` instead of the CRM. `GET /test-transcribe/{lead_id}` processes one deal immediately.

## Limitations

- Requires an AmoCRM account with a long-lived integration token and keys for OpenAI-compatible AI providers.
- Built for one scenario: the recording link arrives in a contact or deal note. The note format depends on the telephony widget.
- The prompt and product types are tuned for flooring sales. Another niche needs its own prompt and field lists.
- Roles are inferred by the model. There were no errors on the validation calls, but this isn't guaranteed.

## Stack

Python 3.11, FastAPI, LangGraph, LangChain (langchain-openai, structured output, fallbacks), Pydantic, OpenAI-compatible providers (OpenRouter, ProxyAPI, KodikRouter), AmoCRM API v4, requests, Docker, nginx, pytest, GitHub Actions.

## My role

I was responsible for the project as a whole: gathered requirements with the sales team, chose models and providers, tuned prompts and the AmoCRM / PBX integration, and deployed the service on a VPS. I continue to maintain and develop it: log analysis, cost optimisation, the move to LangGraph.

## License

MIT, see [LICENSE](LICENSE).
