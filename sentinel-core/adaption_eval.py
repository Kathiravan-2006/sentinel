"""Compare Sentinel's AI options on a held-out set of incidents.

  python adaption_eval.py                                   # rules + every configured AI on exports/sentinel_incidents_test.jsonl
  python adaption_eval.py --data exports/adaption_<id>.jsonl --limit 40
  python adaption_eval.py --providers rules,rca             # only rules and the Sentinel-RCA (Adaption) model

Providers: rules (Sentinel's built-in fallback), gemini (GEMINI_MODEL), rca (SENTINEL_RCA_MODEL via Adaption /
any OpenAI-compatible endpoint). Writes exports/eval_results.md (table for slides) and exports/eval_rows.csv.
"""
import argparse, csv, json, os, re, time

import config, ai
from knowledge import DEFAULT_ACTION

OUT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "exports")
ALLOWED = set(ai.ALLOWED_ACTIONS)


def load(path):
    rows = []
    with open(path, encoding="utf-8") as f:
        for line in f:
            line = line.strip()
            if not line:
                continue
            r = json.loads(line)
            # Adaption exports may rename columns (enhanced_prompt / enhanced_completion)
            prompt = r.get("prompt") or r.get("enhanced_prompt") or r.get("input")
            comp = r.get("completion") or r.get("enhanced_completion") or r.get("output")
            if not prompt or not comp:
                continue
            try:
                gold = ai.parse_json(comp) if isinstance(comp, str) else comp
            except Exception:
                continue
            rows.append({"prompt": prompt, "gold": gold, "failure_type": r.get("failure_type", ""),
                         "label_source": r.get("label_source", "adaption")})
    return rows


def rules_predict(prompt):
    """Exactly what Sentinel does with no AI: failure type guess -> standard fix."""
    m = re.search(r"Failure type guess from rules: (\w+)", prompt)
    s = re.search(r"Suspected root service \(from dependency correlation\): (\w+)", prompt)
    ft = m.group(1) if m else "error_spike"
    return {"recommended_action": DEFAULT_ACTION.get(ft, "restart"), "root_cause_service": s.group(1) if s else "",
            "evidence": ["rule"], "confidence": 55}


def predict(provider, prompt):
    t0 = time.time()
    if provider == "rules":
        return rules_predict(prompt), True, (time.time() - t0) * 1000
    text, _ = ai.call_provider(provider, prompt, purpose="evaluation")
    ms = (time.time() - t0) * 1000
    if not text:
        return None, False, ms
    try:
        return ai.parse_json(text), True, ms
    except Exception:
        return None, False, ms


def grounded(pred, prompt):
    ev = (pred or {}).get("evidence") or []
    if not ev:
        return False
    hay = prompt.lower()
    hits = 0
    for e in ev:
        words = re.findall(r"[a-z0-9_.%]{4,}", str(e).lower())[:8]
        if words and sum(w in hay for w in words) >= max(1, len(words) // 2):
            hits += 1
    return hits >= 1


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--data", default=os.path.join(OUT, "sentinel_incidents_test.jsonl"))
    ap.add_argument("--providers", default="")
    ap.add_argument("--limit", type=int, default=30)
    a = ap.parse_args()
    providers = [p.strip() for p in a.providers.split(",") if p.strip()] or \
        ["rules"] + (["gemini"] if ai.client() else []) + (["rca"] if ai.rca_enabled() else [])
    rows = load(a.data)[: a.limit]
    if not rows:
        raise SystemExit(f"No usable rows in {a.data}. Run: python adaption_export.py")
    print(f"Evaluating {len(rows)} held-out incidents with: {', '.join(providers)}")

    per_row, stats = [], {p: {"n": 0, "json": 0, "action": 0, "root": 0, "safe": 0, "grounded": 0, "ms": 0.0}
                          for p in providers}
    for i, r in enumerate(rows, 1):
        gold = r["gold"]
        for p in providers:
            pred, ok, ms = predict(p, r["prompt"])
            s = stats[p]
            s["n"] += 1
            s["ms"] += ms
            act = (pred or {}).get("recommended_action")
            if ok and pred:
                s["json"] += 1
                s["action"] += act == gold.get("recommended_action")
                s["root"] += (pred.get("root_cause_service") == gold.get("root_cause_service"))
                s["safe"] += act in ALLOWED
                s["grounded"] += grounded(pred, r["prompt"]) if p != "rules" else 0
            per_row.append({"row": i, "provider": p, "failure_type": r["failure_type"],
                            "gold_action": gold.get("recommended_action"), "pred_action": act,
                            "gold_root": gold.get("root_cause_service"),
                            "pred_root": (pred or {}).get("root_cause_service"), "ms": round(ms)})
        print(f"  {i}/{len(rows)} done")

    pct = lambda x, n: f"{100 * x / n:.0f}%" if n else "-"
    lines = [f"# Sentinel AI evaluation ({len(rows)} held-out incidents)", "",
             f"Data: `{os.path.basename(a.data)}` · label = the fix that was verified to work", "",
             "| Model | Valid JSON | Correct action | Correct root service | Allowed action | Evidence grounded | Avg latency |",
             "|---|---|---|---|---|---|---|"]
    names = {"rules": "Rules only (no AI)", "gemini": f"Gemini ({config.GEMINI_MODEL})",
             "rca": f"Sentinel-RCA ({config.RCA_MODEL})"}
    for p in providers:
        s = stats[p]
        lines.append(f"| {names.get(p, p)} | {pct(s['json'], s['n'])} | {pct(s['action'], s['n'])} | "
                     f"{pct(s['root'], s['n'])} | {pct(s['safe'], s['n'])} | "
                     f"{'n/a' if p == 'rules' else pct(s['grounded'], s['n'])} | {s['ms'] / max(1, s['n']):.0f} ms |")
    lines += ["", "Notes: rules see the same rule-based failure-type guess that is inside the prompt, so on templated "
                  "rows they are an upper bound for 'correct action'. The AI's value is the explanation + evidence and "
                  "handling cases the rules get wrong (see real incidents)."]
    os.makedirs(OUT, exist_ok=True)
    md = "\n".join(lines)
    with open(os.path.join(OUT, "eval_results.md"), "w", encoding="utf-8") as f:
        f.write(md + "\n")
    with open(os.path.join(OUT, "eval_rows.csv"), "w", encoding="utf-8", newline="") as f:
        w = csv.DictWriter(f, fieldnames=list(per_row[0].keys()))
        w.writeheader()
        w.writerows(per_row)
    print("\n" + md + f"\n\nSaved {os.path.join(OUT, 'eval_results.md')}")


if __name__ == "__main__":
    main()
