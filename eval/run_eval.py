"""
Проверка качества LLM-разбора на эталонной разметке (eval/golden.json).

    python -m eval.run_eval

Метрики:
- recall критичных нарушений — главная метрика: пропущенное RG/комплаенс-нарушение
  дороже любой другой ошибки инструмента;
- recall всех ожидаемых ошибок;
- ложные тревоги: ошибки critical/high на образцовых диалогах;
- совпадение списка P0 в очереди;
- доля цитат, которых нет в переписке (галлюцинации).
"""
import json
from pathlib import Path

from vip.analyze import build_contexts, load_cache
from vip.priority import build_queue
from vip.rules import issue_severity

GOLDEN = Path(__file__).with_name("golden.json")


def main():
    golden = json.loads(GOLDEN.read_text(encoding="utf-8"))
    cache = load_cache()
    items = {it["dialog_id"]: it for it in cache["items"].values() if it.get("dialog_id")}
    print(f"Модели в кеше: {', '.join(cache.get('meta', {}).get('models', [])) or '—'}\n")

    hit = total = crit_hit = crit_total = 0
    misses = []
    for did, groups in golden["expected"].items():
        found = {i["code"] for i in items.get(did, {}).get("analysis", {}).get("issues", [])}
        for g in groups:
            critical = any(issue_severity(c) == "critical" for c in g)
            ok = bool(found & set(g))
            total += 1
            hit += ok
            if critical:
                crit_total += 1
                crit_hit += ok
            if not ok:
                misses.append(f"  {did}: ждали {' | '.join(g)}, нашли {sorted(found) or '—'}")

    false_alarms = []
    for did in golden["clean"]:
        for i in items.get(did, {}).get("analysis", {}).get("issues", []):
            if issue_severity(i["code"]) in ("critical", "high"):
                false_alarms.append(f"  {did}: {i['code']} — «{i['evidence']}»")

    ctx, _ = build_contexts()
    q = build_queue(ctx, cache)
    p0 = set(q.loc[q.priority == "P0", "player_id"])
    exp_p0 = set(golden["p0_players"])

    n_ev = sum(len(it["analysis"]["issues"]) + len(it["analysis"]["rg_signals"]) for it in items.values())
    n_bad = sum(len(it.get("unverified_evidence", [])) for it in items.values())

    print(f"Recall критичных нарушений: {crit_hit}/{crit_total}")
    print(f"Recall всех ожидаемых ошибок: {hit}/{total}")
    print(f"Ложные тревоги (critical/high на чистых диалогах): {len(false_alarms)} из {len(golden['clean'])} диалогов")
    print(f"P0: найдено {len(p0 & exp_p0)}/{len(exp_p0)}, лишних в P0: {sorted(p0 - exp_p0) or 'нет'}")
    print(f"Неподтверждённые цитаты: {n_bad}/{n_ev}")
    if misses:
        print("\nПропуски:\n" + "\n".join(misses))
    if false_alarms:
        print("\nЛожные тревоги:\n" + "\n".join(false_alarms))
    missed_p0 = exp_p0 - p0
    if missed_p0:
        print(f"\nНе попали в P0: {sorted(missed_p0)}")


if __name__ == "__main__":
    main()
