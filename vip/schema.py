"""
Схема ответа LLM. Модель обязана вернуть ровно эту структуру —
иначе ответ не проходит валидацию и запрос повторяется.

Коды ошибок и сигналов берутся из rules.py, поэтому LLM не может
придумать свою категорию: только выбрать из нашего списка.
"""
from typing import Literal

from pydantic import BaseModel, Field

from .rules import ISSUES, OWNERS, RG_SIGNALS

IssueCode = Literal[tuple(ISSUES.keys())]
RGCode = Literal[tuple(RG_SIGNALS.keys())]
Owner = Literal[tuple(OWNERS)]

Intent = Literal[
    "payment_issue", "withdrawal", "bonus_request", "complaint", "rg_signal",
    "churn_signal", "info_question", "competitor", "social", "reactivation",
    "onboarding", "birthday", "feedback", "other", "none",
]


class Issue(BaseModel):
    code: IssueCode
    evidence: str = Field(description="Дословная цитата из переписки, подтверждающая ошибку")
    comment: str = Field(description="Одно предложение: почему это ошибка и чем грозит")


class RGSignal(BaseModel):
    code: RGCode
    evidence: str = Field(description="Дословная цитата игрока")


class Scores(BaseModel):
    responsiveness: int = Field(ge=1, le=5)
    problem_solving: int = Field(ge=1, le=5)
    personalization: int = Field(ge=1, le=5)
    responsible_gambling: int = Field(ge=1, le=5)
    accuracy: int = Field(ge=1, le=5)

    def overall(self) -> float:
        return round(sum(self.model_dump().values()) / 5, 2)


class NextAction(BaseModel):
    owner: Owner
    action: str = Field(description="Конкретное действие, 1–2 предложения")
    deadline: Literal["today", "48h", "this_week"]


class Analysis(BaseModel):
    summary: str = Field(description="1–2 предложения: что происходит с игроком")
    player_intent: Intent
    player_sentiment: Literal["positive", "neutral", "negative", "angry"]
    needs_reply: bool = Field(description="Последнее сообщение игрока требует ответа менеджера")
    resolved: bool = Field(description="Вопрос игрока закрыт")
    churn_risk: Literal["low", "medium", "high"]
    rg_signals: list[RGSignal] = Field(default_factory=list)
    issues: list[Issue] = Field(default_factory=list)
    strengths: list[str] = Field(default_factory=list, description="Что менеджер сделал хорошо")
    scores: Scores | None = Field(default=None, description="null, если переписки нет")
    next_action: NextAction
    draft_reply: str | None = Field(
        default=None,
        description="Черновик следующего сообщения игроку на его языке; null, если писать не нужно",
    )
