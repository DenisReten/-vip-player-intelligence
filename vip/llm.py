"""
Обёртка над LLM. Два провайдера:
- anthropic — Claude, структурированный ответ через forced tool use;
- openai    — любой OpenAI-совместимый API (OpenAI, OpenRouter, Gemini, локальные модели):
              JSON mode + схема в промпте.

Настройки — через переменные окружения (или .env / секреты Streamlit):
LLM_PROVIDER, LLM_MODEL, ANTHROPIC_API_KEY | OPENAI_API_KEY, OPENAI_BASE_URL.
"""
import json
import os
import re

from .schema import Analysis

try:
    from dotenv import load_dotenv
    load_dotenv()
except ImportError:  # dotenv необязателен
    pass

DEFAULT_MODELS = {"anthropic": "claude-sonnet-5-5", "openai": "gpt-4o-mini"}


class LLMNotConfigured(RuntimeError):
    pass


def _inline_refs(schema: dict) -> dict:
    """Разворачивает $defs/$ref: так схема проще и надёжнее для любого провайдера."""
    defs = schema.pop("$defs", {})

    def walk(node):
        if isinstance(node, dict):
            if "$ref" in node:
                return walk(dict(defs[node["$ref"].split("/")[-1]]))
            return {k: walk(v) for k, v in node.items()}
        if isinstance(node, list):
            return [walk(x) for x in node]
        return node

    return walk(schema)


ANALYSIS_SCHEMA = _inline_refs(Analysis.model_json_schema())


def _extract_json(text: str) -> dict:
    text = text.strip()
    m = re.search(r"\{.*\}", text, re.S)
    return json.loads(m.group(0) if m else text)


class AnthropicLLM:
    def __init__(self, model: str):
        if not os.getenv("ANTHROPIC_API_KEY"):
            raise LLMNotConfigured("Не задан ANTHROPIC_API_KEY")
        import anthropic
        self.client = anthropic.Anthropic()
        self.model = model

    def complete(self, system: str, user: str) -> dict:
        resp = self.client.messages.create(
            model=self.model,
            max_tokens=2500,
            # системный промпт и схема одинаковы для всех игроков — кешируем их (prompt caching)
            system=[{"type": "text", "text": system, "cache_control": {"type": "ephemeral"}}],
            tools=[{
                "name": "submit_analysis",
                "description": "Сохранить разбор переписки",
                "input_schema": ANALYSIS_SCHEMA,
            }],
            tool_choice={"type": "tool", "name": "submit_analysis"},
            messages=[{"role": "user", "content": user}],
        )
        for block in resp.content:
            if block.type == "tool_use":
                return block.input
        raise ValueError("Модель не вернула tool_use")


class OpenAICompatLLM:
    def __init__(self, model: str):
        if not os.getenv("OPENAI_API_KEY"):
            raise LLMNotConfigured("Не задан OPENAI_API_KEY")
        from openai import OpenAI
        self.client = OpenAI(base_url=os.getenv("OPENAI_BASE_URL") or None)
        self.model = model

    def complete(self, system: str, user: str) -> dict:
        user = (f"{user}\n\nВерни ТОЛЬКО JSON-объект по этой JSON-схеме, без пояснений:\n"
                f"{json.dumps(ANALYSIS_SCHEMA, ensure_ascii=False)}")
        msgs = [{"role": "system", "content": system}, {"role": "user", "content": user}]
        try:
            resp = self.client.chat.completions.create(
                model=self.model, messages=msgs, response_format={"type": "json_object"})
        except Exception:  # не все совместимые API поддерживают JSON mode
            resp = self.client.chat.completions.create(model=self.model, messages=msgs)
        return _extract_json(resp.choices[0].message.content)


def get_llm():
    provider = os.getenv("LLM_PROVIDER", "anthropic").lower()
    model = os.getenv("LLM_MODEL") or DEFAULT_MODELS.get(provider, "")
    if provider == "anthropic":
        return AnthropicLLM(model)
    if provider == "openai":
        return OpenAICompatLLM(model)
    raise LLMNotConfigured(f"Неизвестный LLM_PROVIDER: {provider}")


def llm_label() -> str:
    provider = os.getenv("LLM_PROVIDER", "anthropic").lower()
    return f"{provider}:{os.getenv('LLM_MODEL') or DEFAULT_MODELS.get(provider, '?')}"
