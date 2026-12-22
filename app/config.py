"""Все настройки сервиса в одном месте, значения берутся из окружения (.env)."""
import os
from datetime import timedelta, timezone

from dotenv import load_dotenv

load_dotenv()


def _int(name: str, default: int) -> int:
    return int(os.getenv(name, default))


def _bool(name: str, default: bool = False) -> bool:
    return os.getenv(name, "1" if default else "0").strip().lower() in ("1", "true", "yes", "on")


# Компания: подставляется в промпт
COMPANY_NAME = os.getenv("COMPANY_NAME", "интернет-магазин напольных покрытий")

# AmoCRM
AMO_DOMAIN = os.getenv("AMO_DOMAIN")
AMO_TOKEN = os.getenv("AMO_TOKEN")

# Расшифровка: основной путь — OpenRouter (дешевле); если ключа нет или он не работает — ProxyAPI
OPENROUTER_KEY = os.getenv("OPENROUTER_KEY")
OPENROUTER_STT_URL = os.getenv("OPENROUTER_STT_URL", "https://openrouter.ai/api/v1/audio/transcriptions")
OPENROUTER_STT_MODEL = os.getenv("OPENROUTER_STT_MODEL", "openai/gpt-4o-mini-transcribe")
WHISPER_API_KEY = os.getenv("WHISPER_API_KEY")
WHISPER_BASE_URL = os.getenv("WHISPER_BASE_URL", "https://api.proxyapi.ru/openai/v1")
WHISPER_MODEL = os.getenv("WHISPER_MODEL", "gpt-4o-mini-transcribe")

# Анализ звонка: DeepSeek через KodikRouter
DEEPSEEK_API_KEY = os.getenv("DEEPSEEK_API_KEY")
DEEPSEEK_BASE_URL = os.getenv("DEEPSEEK_BASE_URL", "https://api.kodikrouter.ru/v1")
DEEPSEEK_MODEL = os.getenv("DEEPSEEK_MODEL", "deepseek/deepseek-v4-flash")
# Запасной путь для анализа, если KodikRouter не ответил (нет денег, сбой)
OPENROUTER_LLM_URL = os.getenv("OPENROUTER_LLM_URL", "https://openrouter.ai/api/v1")
OPENROUTER_LLM_MODEL = os.getenv("OPENROUTER_LLM_MODEL", "deepseek/deepseek-v4-flash")
PROMPT_RULES = _bool("PROMPT_RULES", True)      # правила «без markdown» и «кто клиент, кто оператор» (0 — выключить)

# Записи звонков: если АТС отдаёт записи только с разрешённых адресов, домен АТС подменяется на свой прокси.
# Оба пустые — ссылка используется как есть.
PBX_ORIGIN = os.getenv("PBX_ORIGIN", "")
PBX_PROXY = os.getenv("PBX_PROXY", "")

MAX_WORKERS = _int("MAX_WORKERS", 3)

# Временные файлы
TEMP_FILE_PREFIX = "amo_call_"
CLEANUP_INTERVAL_SECONDS = 86400
MAX_FILE_AGE_HOURS = 48

# Мониторинг «Неразобранного»
UNSORTED_PIPELINE_ID = _int("UNSORTED_PIPELINE_ID", 0)
UNSORTED_STATUS_ID = _int("UNSORTED_STATUS_ID", 0)
UNSORTED_SCAN_INTERVAL = _int("UNSORTED_SCAN_INTERVAL", 300)
UNSORTED_SCAN_ENABLED = _bool("UNSORTED_SCAN_ENABLED", True) and bool(UNSORTED_PIPELINE_ID and UNSORTED_STATUS_ID)
# Обход заметок о звонках по всей CRM (любой этап, сделки и контакты): ловит звонки, которые не попали
# в «Неразобранное» и не прислали вебхук
CALL_SCAN_ENABLED = _bool("CALL_SCAN_ENABLED", True)
CALL_SCAN_INTERVAL = _int("CALL_SCAN_INTERVAL", 300)
CALL_SCAN_LOOKBACK_HOURS = _int("CALL_SCAN_LOOKBACK_HOURS", 24)     # с какого момента смотреть при самом первом обходе
CLOSED_LEAD_MAX_CALL_SECONDS = _int("CLOSED_LEAD_MAX_CALL_SECONDS", 300)   # в закрытых сделках — только звонки не длиннее
# Еженедельный отчёт владельцу в Telegram (бот-помощник): понедельник, час по Москве
HELPER_BOT_TOKEN = os.getenv("HELPER_BOT_TOKEN")
HELPER_OWNER_CHAT = os.getenv("HELPER_OWNER_CHAT")
REPORT_ENABLED = _bool("REPORT_ENABLED", True)
REPORT_WEEKDAY = _int("REPORT_WEEKDAY", 0)
REPORT_HOUR = _int("REPORT_HOUR", 10)
WORK_START_HOUR = 9
WORK_END_HOUR = 22
MSK = timezone(timedelta(hours=3))

# Сколько раз пробовать запись, которая не распознаётся (тишина, гудки),
# прежде чем перестать её трогать (иначе такая запись перерасшифровывалась бы на каждом скане).
MAX_ATTEMPTS_PER_RECORD = _int("MAX_ATTEMPTS_PER_RECORD", 3)
# Звонок короче этого (по длительности из заметки AmoCRM) не скачиваем и не расшифровываем: гудки, сброс, автоответчик
MIN_CALL_SECONDS = _int("MIN_CALL_SECONDS", 5)
# Сделки, где обработка оборвалась (сбой провайдера, AmoCRM, скачивания), повторяем сами — даже если их уже увели
# из «Неразобранного». Через столько часов без успеха сдаёмся и пишем в лог предупреждение.
RETRY_HOURS = _int("RETRY_HOURS", 24)
STATE_FILE = os.getenv("STATE_FILE", "data/state.json")

# Поля сделки из разговора (только пустые). id полей — из GET /api/v4/leads/custom_fields; 0 — поле не заполняется
FILL_FIELDS = _bool("FILL_FIELDS", False)
FIELD_PRODUCT_TYPE = _int("FIELD_PRODUCT_TYPE", 0)   # список (multiselect) «Тип товара»
FIELD_PRODUCT_NAME = _int("FIELD_PRODUCT_NAME", 0)   # текст «Наименование»
FIELD_AREA = _int("FIELD_AREA", 0)                   # текст «Метраж»
FIELD_DISCOUNT = _int("FIELD_DISCOUNT", 0)           # текст «Скидка»
FIELD_MANAGER = _int("FIELD_MANAGER", 0)             # список (select) «Менеджер»
# Как сотрудники называют себя в разговоре -> вариант списка «Менеджер», JSON: {"Иван": ["иван", "ваня"]}
MANAGER_ALIASES = os.getenv("MANAGER_ALIASES", "{}")

# Тестовый режим — заметки в AmoCRM не пишутся, а сохраняются в файл
DRY_RUN = _bool("DRY_RUN", False)
DRY_RUN_DIR = os.getenv("DRY_RUN_DIR", "data/dry_run")
