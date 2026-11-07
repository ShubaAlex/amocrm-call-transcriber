"""LLM-цепочки на LangChain: анализ разговора и извлечение полей сделки.

Провайдеры: основной (DEEPSEEK_BASE_URL, по умолчанию KodikRouter) и запасной (та же модель через OpenRouter),
переключение — штатным .with_fallbacks(). Поля сделки — structured output по Pydantic-схеме."""
from typing import List, Optional

from langchain_core.output_parsers import StrOutputParser
from langchain_core.prompts import ChatPromptTemplate
from langchain_openai import ChatOpenAI
from pydantic import BaseModel, Field

from . import config, log

L = log.get("llm")


def _models(**kw) -> list:
    out = [ChatOpenAI(base_url=config.DEEPSEEK_BASE_URL, api_key=config.DEEPSEEK_API_KEY, model=config.DEEPSEEK_MODEL,
                      max_retries=1, timeout=180, **kw)]
    if config.OPENROUTER_KEY:
        out.append(ChatOpenAI(base_url=config.OPENROUTER_LLM_URL, api_key=config.OPENROUTER_KEY, model=config.OPENROUTER_LLM_MODEL,
                              max_retries=1, timeout=180, **kw))
    return out


def with_fallbacks(runnables: list):
    return runnables[0].with_fallbacks(runnables[1:]) if len(runnables) > 1 else runnables[0]


# ---------- анализ разговора ----------

def analysis_chain(system_prompt: str):
    """(text) -> ответ модели строкой: «Суть разговора» + «Улучшенная расшифровка»."""
    prompt = ChatPromptTemplate.from_messages([("system", "{system}"), ("user", "{user}")]).partial(system=system_prompt)
    return prompt | with_fallbacks(_models(temperature=0.4, max_tokens=15000)) | StrOutputParser()


# ---------- поля сделки ----------

class DealFields(BaseModel):
    """Данные для карточки сделки. Всё, чего нет в разговоре, — null / пустой список."""
    product_types: List[str] = Field(default_factory=list, description="Типы товара, о которых шёл разговор, только из списка вариантов")
    product_name: Optional[str] = Field(None, description="Название, коллекция или артикул товара, который нужен клиенту, как прозвучало (не замена, которую предложили и которая не подошла)")
    area: Optional[str] = Field(None, description="Сколько квадратных метров нужно клиенту, например «38 м²»")
    discount: Optional[str] = Field(None, description="Скидка, если её назвали или о ней договорились, например «5%»")
    manager_name: Optional[str] = Field(None, description="Имя сотрудника магазина, только если он сам представился")


FIELDS_SYSTEM = """Из расшифровки телефонного разговора (компания: {company}) извлеки данные для карточки сделки.
Верни JSON-объект с ключами product_types, product_name, area, discount, manager_name.
product_types — только из вариантов: {types}.
product_name — товар, который нужен клиенту (название, коллекция, артикул); если предложили замену и она не подошла, пиши то, что искал клиент.
manager_name — только если сотрудник сам назвал своё имя, не угадывай.
Ничего не придумывай: если данных в разговоре нет — null или []."""


def fields_chain(types: list):
    prompt = ChatPromptTemplate.from_messages([("system", FIELDS_SYSTEM), ("user", "Разговор:\n{dialog}")]).partial(
        company=config.COMPANY_NAME, types=", ".join(types))
    structured = [m.with_structured_output(DealFields, method="json_mode") for m in _models(temperature=0, max_tokens=800)]
    # пустой/битый JSON у модели бывает: повторяем, затем запасной провайдер
    structured = [m.with_retry(stop_after_attempt=2) for m in structured]
    return prompt | with_fallbacks(structured)
