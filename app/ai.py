"""Расшифровка записи (OpenRouter, запасной — ProxyAPI) и анализ разговора (DeepSeek через KodikRouter)."""
import os

import openai
import requests

from . import config, log

L = log.get("ai")

_whisper = None
_deepseek = None


def _clients():
    global _whisper, _deepseek
    if _whisper is None:
        _whisper = openai.OpenAI(base_url=config.WHISPER_BASE_URL, api_key=config.WHISPER_API_KEY)
        _deepseek = openai.OpenAI(base_url=config.DEEPSEEK_BASE_URL, api_key=config.DEEPSEEK_API_KEY)
    return _whisper, _deepseek


SYSTEM_PROMPT = """
Ты — профессиональный ассистент руководителя отдела продаж компании "{company}" (ламинат, паркет, SPC, винил, кварц-винил, плинтуса, инженерная доска, паркетная доска).

Твоя задача — обработать расшифровку телефонного разговора между клиентом и менеджером.

Верни ответ в следующем формате:

**Суть разговора:**
Кратко, 2-3 предложения, зачем обратился клиент. Без воды и без шаблонов. Опиши суть свободно, своими словами. Самое важное, что может быть в этой выжимке: 
Товар (артикул/название): [что за товар, артикул, название], Количество: [сколько метров/пачек/штук запросил клиент], Цена/скидка: [если упоминалась цена или скидка], Результат: [к чему пришли, о чём договорились]

Если какой-то информации нет — не указывай в ответе.

**Улучшенная расшифровка:**
Активно переработанный текст диалога. Сделай его логичным, читаемым и осмысленным. Все бессвязные фразы переформулируй так, чтобы они имели смысл. Сохрани все детали. Удали слова-паразиты и повторы. Оформи диалог по ролям "Клиент:" и "Оператор:".
"""

# Без markdown и правила, кто есть кто: модель иногда ставила ** и путала клиента с оператором. PROMPT_RULES=0 — выключить.
ROLE_RULES = """
Правила оформления:
- Пиши обычным текстом, без markdown: не используй звёздочки, решётки, жирный шрифт и списки внутри реплик. Разметка допустима только в двух заголовках ответа, указанных выше.
- Каждая реплика диалога начинается с новой строки строго с "Клиент:" или "Оператор:".
- Оператор — сотрудник компании "{company}": он представляется компанией, отвечает на звонок или перезванивает, сообщает наличие, цены, сроки, условия доставки, предлагает товары и уточняет заказ.
- Клиент — тот, кто интересуется товаром: спрашивает про наличие, цену, сроки, называет свою площадь, адрес, сам ищет товар.
- Перед оформлением определи роли по смыслу всего разговора, а не по очерёдности реплик. Если в сырой расшифровке реплики разных людей слиты, раздели их.
"""

USER_PROMPT = """
Вот сырая расшифровка разговора:

{text}

Обработай её согласно инструкции выше.
"""

SUMMARY = "**Суть разговора:**"
DETAILS = "**Детали (если есть в тексте):**"
IMPROVED = "**Улучшенная расшифровка:**"


def _proxyapi(path: str) -> str:
    whisper, _ = _clients()
    with open(path, "rb") as f:
        r = whisper.audio.transcriptions.create(model=config.WHISPER_MODEL, file=f, language="ru", response_format="json")
    return (r.get("text", "") if isinstance(r, dict) else getattr(r, "text", None) or "").strip()


def _openrouter(path: str) -> str:
    with open(path, "rb") as f:
        r = requests.post(config.OPENROUTER_STT_URL, headers={"Authorization": f"Bearer {config.OPENROUTER_KEY}"},
                          files={"file": (os.path.basename(path), f, "audio/mpeg")},
                          data={"model": config.OPENROUTER_STT_MODEL, "language": "ru"}, timeout=300)
    if r.status_code != 200:
        raise RuntimeError(f"OpenRouter HTTP {r.status_code}: {r.text[:200]}")
    return (r.json().get("text") or "").strip()


def transcribe(path: str) -> str:
    """Текст разговора или "" (тишина / не распознано). Ошибки обоих сервисов пробрасываются наружу.

    Сначала OpenRouter (дешевле). Если ключа нет или OpenRouter не ответил (ключ не работает,
    кончились деньги, сбой) — тот же звонок расшифровывается через ProxyAPI.
    Формат ответа json: verbose_json эта модель не поддерживает (ошибка 400)."""
    if config.OPENROUTER_KEY:
        try:
            return _openrouter(path)
        except Exception as e:
            L.warning("OpenRouter не расшифровал (%s) — пробую ProxyAPI", e)
    return _proxyapi(path)


def parse_analysis(result: str) -> dict:
    """Разбор ответа модели на «суть» и «улучшенную расшифровку»."""
    summary = details = improved = ""
    if SUMMARY in result:
        part = result.split(SUMMARY)[1]
        summary = (part.split(DETAILS)[0] if DETAILS in part else part.split(IMPROVED)[0]).strip()
    if DETAILS in result:
        details = result.split(DETAILS)[1].split(IMPROVED)[0].strip()
    if IMPROVED in result:
        improved = result.split(IMPROVED)[1].strip()
    return {"summary": summary, "details": details, "improved_text": improved, "full_response": result}


def system_prompt() -> str:
    return (SYSTEM_PROMPT + (ROLE_RULES if config.PROMPT_RULES else "")).replace("{company}", config.COMPANY_NAME)


_chain = None


def analyze(text: str) -> dict:
    """Суть разговора + улучшенный диалог (LangChain, основной провайдер и запасной). Ни один не ответил — {"error": ...}."""
    global _chain
    from . import llm
    if _chain is None:
        _chain = llm.analysis_chain(system_prompt())
    try:
        return parse_analysis(_chain.invoke({"user": USER_PROMPT.format(text=text)}))
    except Exception as e:
        L.error("Анализ не удался ни через один провайдер: %s", e)
        return {"error": str(e)}
