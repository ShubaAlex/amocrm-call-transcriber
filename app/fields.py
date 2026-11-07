"""Поля сделки из разговора: тип товара, наименование, метраж, скидка, менеджер.

Модель отдаёт JSON по схеме; значения списков сверяются с вариантами AmoCRM. В сделку пишется только то,
что однозначно совпало, и только в пустые поля: ручной ввод менеджера не перезаписывается."""
from . import log

L = log.get("fields")

import json

from . import config

F_TYPE = config.FIELD_PRODUCT_TYPE
F_NAME = config.FIELD_PRODUCT_NAME
F_AREA = config.FIELD_AREA
F_DISCOUNT = config.FIELD_DISCOUNT
F_MANAGER = config.FIELD_MANAGER

# Варианты по умолчанию, если список «Тип товара» не удалось прочитать из AmoCRM
PRODUCT_TYPES = ["Ламинат", "Кварц-винил", "SPC", "Паркетная доска", "Инженерная доска", "Плинтус", "Подложка", "Химия", "Другое"]
MANAGERS = {k: [a.lower() for a in v] for k, v in json.loads(config.MANAGER_ALIASES or "{}").items()}


_chains = {}


def extract(dialog: str, types: list = None) -> dict:
    """DealFields как dict (structured output, LangChain) или {} при ошибке.
    types — варианты «Типа товара» из AmoCRM: добавили новый тип в CRM — модель сразу его знает."""
    from . import llm
    key = tuple(types or PRODUCT_TYPES)
    if key not in _chains:
        _chains[key] = llm.fields_chain(list(key))
    _chain = _chains[key]
    try:
        return _chain.invoke({"dialog": dialog}).model_dump()
    except Exception as e:
        L.warning("Поля: модель не ответила по схеме: %s", e)
        return {}


def manager_enum(name):
    if not name:
        return None
    n = name.strip().lower().replace("ё", "е")
    hits = [k for k, aliases in MANAGERS.items() if n in [a.replace("ё", "е") for a in aliases]]
    return hits[0] if len(hits) == 1 else None


def _text(v, limit=250):
    v = (v or "").strip() if isinstance(v, str) else ""
    return v[:limit] or None


def to_amo(data: dict, enums: dict) -> dict:
    """Ответ модели -> {field_id: value} с проверкой по спискам AmoCRM. enums: {field_id: {"Ламинат": enum_id, ...}}."""
    out = {}
    types = [t for t in (data.get("product_types") or []) if t in enums.get(F_TYPE, {})]
    if types:
        out[F_TYPE] = [{"enum_id": enums[F_TYPE][t]} for t in dict.fromkeys(types)]
    for fid, key in ((F_NAME, "product_name"), (F_AREA, "area"), (F_DISCOUNT, "discount")):
        v = _text(data.get(key))
        if v and fid:
            out[fid] = [{"value": v}]
    mgr = manager_enum(data.get("manager_name"))
    if mgr and mgr in enums.get(F_MANAGER, {}):
        out[F_MANAGER] = [{"enum_id": enums[F_MANAGER][mgr]}]
    return out


def only_empty(update: dict, lead: dict) -> dict:
    """Убирает поля, которые в сделке уже заполнены."""
    filled = {f["field_id"] for f in (lead or {}).get("custom_fields_values") or [] if f.get("values")}
    return {fid: v for fid, v in update.items() if fid not in filled}


def describe(update: dict, enums: dict) -> dict:
    """Для логов и превью: {имя поля: значение}."""
    names = {F_TYPE: "Тип товара", F_NAME: "Наименование", F_AREA: "Метраж", F_DISCOUNT: "Скидка", F_MANAGER: "Менеджер"}
    rev = {fid: {v: k for k, v in e.items()} for fid, e in enums.items()}
    out = {}
    for fid, vals in update.items():
        out[names[fid]] = ", ".join(rev.get(fid, {}).get(x["enum_id"], "?") if "enum_id" in x else x["value"] for x in vals)
    return out
