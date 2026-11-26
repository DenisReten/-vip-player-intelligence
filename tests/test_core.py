"""Тесты без сети: сигналы, приоритеты и LLM-пайплайн на фейковой модели.

    python -m pytest -q
"""
import copy
import json

import pytest

from vip.analyze import analyze_one, build_contexts, load_cache, unverified_evidence
from vip.llm import ANALYSIS_SCHEMA
from vip.priority import build_queue, player_reasons
from vip.prompt import system_prompt
from vip.schema import Analysis
from vip.rules import ISSUES


@pytest.fixture(scope="module")
def ctx():
    return build_contexts()


def codes(c):
    return {s.code for s in c.signals}


def test_chasing_pattern_detected(ctx):
    c, _ = ctx
    for pid in ["P1003", "P1008", "P1009", "P1049"]:
        assert "CHASING_PATTERN" in codes(c[pid]), pid
    assert "CHASING_PATTERN" not in codes(c["P1042"])  # рост, а не догон
    assert "UPGRADE_CANDIDATE" in codes(c["P1042"])


def test_churn_and_money_signals(ctx):
    c, _ = ctx
    assert {"DEPOSIT_DROP", "DORMANT"} <= codes(c["P1041"])
    assert "PAYMENT_FAILS" in codes(c["P1001"])
    assert "PENDING_WITHDRAWAL" in codes(c["P1005"])


def test_response_times(ctx):
    c, _ = ctx
    assert c["P1001"].stats.response_times_min == [95.0, 60.0]
    assert c["P1012"].stats.max_response_min == 560.0
    assert c["P1006"].stats.waiting_hours > 70  # «больше у вас не играю» без ответа


def test_prompt_and_schema_cover_all_issue_codes():
    sp = system_prompt()
    for code in ISSUES:
        assert code in sp
    assert "$ref" not in json.dumps(ANALYSIS_SCHEMA)  # схема развёрнута для любого провайдера


def test_self_excluded_not_reactivated(ctx):
    c, _ = ctx
    q = build_queue(c, load_cache())
    row = q.set_index("player_id").loc["P1011"]
    assert row.priority == "P3"
    assert not any(r["code"] in ("DEPOSIT_DROP", "DORMANT") for r in row.reasons)


class FakeLLM:
    """Отдаёт заранее заготовленные ответы — первым можно подсунуть битый JSON."""
    def __init__(self, responses):
        self.responses = list(responses)
        self.calls = 0

    def complete(self, system, user):
        self.calls += 1
        return self.responses.pop(0)


def _good_answer():
    items = load_cache()["items"]
    return copy.deepcopy(items["P1010"]["analysis"])


def test_pipeline_retries_on_invalid_answer(ctx):
    c, as_of = ctx
    good = _good_answer()
    bad = dict(good, churn_risk="катастрофа")  # значение вне схемы
    llm = FakeLLM([bad, good])
    res = analyze_one(llm, c["P1010"], as_of)
    assert llm.calls == 2
    assert res["analysis"]["issues"][0]["code"] == "RG_SELF_EXCLUSION_OBSTRUCTED"
    assert res["unverified_evidence"] == []


def test_hallucinated_quote_is_flagged(ctx):
    c, as_of = ctx
    ans = _good_answer()
    ans["issues"][0]["evidence"] = "Этой фразы в переписке не было"
    res = analyze_one(FakeLLM([ans]), c["P1010"], as_of)
    assert "Этой фразы в переписке не было" in res["unverified_evidence"]


def test_quote_with_transcript_prefix_is_verified(ctx):
    c, _ = ctx
    d = c["P1003"].dialog
    m = d["messages"][1]
    who = "ИГРОК" if m["from"] == "player" else f"МЕНЕДЖЕР ({d['manager']})"
    ans = _good_answer()
    first = dict(ans["issues"][0], evidence=f"[2] {m['sent_at']:%Y-%m-%d %H:%M} · {who}: {m['text'][:30]}")
    ans["issues"] = [first, dict(first, evidence="2026-11-17 03:33 ... нет такого")]
    ans["rg_signals"] = []
    bad = unverified_evidence(Analysis(**ans), d)
    assert bad == [ans["issues"][1]["evidence"]]


def test_unanalyzed_player_message_is_raised(ctx):
    c, _ = ctx
    q = build_queue(c, {"items": {}}).set_index("player_id")  # разбора нет ни у кого
    assert q.loc["P1006", "priority"] == "P1"  # последнее сообщение от игрока — его надо прочитать
    assert any(r["code"] == "NEW_MESSAGE" for r in q.loc["P1006", "reasons"])


def test_open_self_exclusion_request_is_p0(ctx):
    c, _ = ctx
    item = {"model": "test", "hash": "x", "analysis": dict(_good_answer(), issues=[], scores=None,
            rg_signals=[{"code": "self_exclusion_request", "evidence": "закройте аккаунт"}])}
    reasons = player_reasons(c["P1010"], item)
    assert reasons[0]["priority"] == "P0" and reasons[0]["code"] == "SELF_EXCLUSION_OPEN"
