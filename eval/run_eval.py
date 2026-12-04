"""Run the fixed evaluation set against /ai/chat and log experiment results (one variable changed per run).

Usage (after docker compose up and scripts/seed_docs.py):
  python eval/run_eval.py baseline
  python eval/run_eval.py E1      # prompt v1 plain vs v2 structured vs v3 few-shot
  python eval/run_eval.py E2      # temperature 0.0/0.3/0.7/1.0, 5 repeats, consistency
  python eval/run_eval.py E3      # chunk size 300/600/1000 (re-ingests into separate collections)
  python eval/run_eval.py E4      # top-k 2/4/8
  python eval/run_eval.py E5      # with RAG vs model only
  python eval/run_eval.py E4 "note" '{"collection": "exp_chunk300"}'   # optional base overrides for every config
Tip: set AI_RATE_LIMIT_PER_MINUTE=120 in .env while running experiments (the script also waits on 429).
"""
import csv
import datetime as dt
import json
import pathlib
import sys
import time

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent.parent / "scripts"))
from bankapi import admin_token, request  # noqa: E402

HERE = pathlib.Path(__file__).resolve().parent
LOG = HERE / "experiment_log.csv"
ANSWERABLE = {"answerable", "multi-document"}

EXPERIMENTS = {
    "baseline": [("default", {})],
    "E1": [(f"prompt_{v}", {"prompt_version": v}) for v in ("v1", "v2", "v3")],
    "E2": [(f"temp_{t}", {"temperature": t}) for t in (0.0, 0.3, 0.7, 1.0)],
    "E3": [(f"chunk_{s}", {"collection": f"exp_chunk{s}"}) for s in (300, 600, 1000)],
    "E4": [(f"topk_{k}", {"top_k": k}) for k in (2, 4, 8)],
    "E5": [("with_rag", {"use_rag": True}), ("model_only", {"use_rag": False})],
}
E3_CHUNKING = {300: 40, 600: 80, 1000: 150}  # overlap kept at ~13-15% of chunk size


def ask(token, question, overrides):
    while True:
        t0 = time.perf_counter()
        status, r = request("POST", "/ai/chat", token, body={"question": question, "overrides": overrides})
        if status == 429:
            print("  rate limited, waiting 20s...")
            time.sleep(20)
            continue
        return status, r, int((time.perf_counter() - t0) * 1000)


def score(row, status, r):
    actual = r.get("status") if isinstance(r, dict) else f"HTTP_{status}"
    answer = (r.get("answer") or "") if isinstance(r, dict) else ""
    status_ok = row["expected_status"] == "ANY" or actual == row["expected_status"] or (
        row["expected_status"] == "ANSWERED" and actual == "UNGROUNDED_EXPERIMENT")
    keywords = [k for k in row["expected_keywords"].split(";") if k]
    norm = answer.lower().replace(",", "")
    keywords_ok = all(k.lower().replace(",", "") in norm for k in keywords)
    retrieved = {s["document"] for s in (r.get("retrieved") or [])} if isinstance(r, dict) else set()
    return {"actual_status": actual, "correct": status_ok and keywords_ok,
            "source_hit": (row["expected_source"] in retrieved) if row["expected_source"] else "",
            "format_ok": r.get("format_ok") if isinstance(r, dict) else False, "answer": answer,
            "cited": json.dumps(r.get("sources") if isinstance(r, dict) else None),
            "pii_masked": ",".join(r.get("guardrails", {}).get("pii_masked", [])) if isinstance(r, dict) else ""}


def main():
    exp = sys.argv[1] if len(sys.argv) > 1 else "baseline"
    note = sys.argv[2] if len(sys.argv) > 2 else ""
    base = json.loads(sys.argv[3]) if len(sys.argv) > 3 else {}
    rows = list(csv.DictReader(open(HERE / "eval_set.csv", encoding="utf-8")))
    token = admin_token()
    repeats = 5 if exp == "E2" else 1
    if exp == "E2":
        rows = [r for r in rows if r["type"] in ANSWERABLE][:5]
    (HERE / "results").mkdir(exist_ok=True)
    stamp = dt.datetime.now().strftime("%Y%m%d-%H%M%S")

    for label, overrides in EXPERIMENTS[exp]:
        overrides = {**base, **overrides}
        if exp == "E3":
            size = int(label.split("_")[1])
            s, rep = request("POST", "/ai/ingest", token, body={"chunk_size": size, "chunk_overlap": E3_CHUNKING[size],
                                                                "collection": overrides["collection"]})
            print(f"ingest {overrides['collection']}: {s} points={rep.get('collection_points') if s == 200 else rep}")
        results = []
        for row in rows:
            answers = []
            for _ in range(repeats):
                status, r, latency = ask(token, row["question"], overrides or None)
                res = {**row, **score(row, status, r), "latency_ms": latency,
                       "total_tokens": (r.get("usage") or {}).get("total_tokens", 0) if isinstance(r, dict) else 0,
                       "embedding_tokens": (r.get("usage") or {}).get("embedding_tokens", 0) if isinstance(r, dict) else 0}
                results.append(res)
                answers.append(res["answer"].strip().lower())
            if repeats > 1:
                for res in results[-repeats:]:
                    res["distinct_answers"] = len(set(answers))
            print(f"  [{label}] q{row['id']:>2} {results[-1]['actual_status']:<22} correct={results[-1]['correct']}")

        out = HERE / "results" / f"{exp}_{label}_{stamp}.csv"
        with open(out, "w", newline="", encoding="utf-8") as f:
            w = csv.DictWriter(f, fieldnames=list(results[0].keys()))
            w.writeheader()
            w.writerows(results)

        ans = [r for r in results if r["type"] in ANSWERABLE]
        hits = [r for r in results if r["source_hit"] != ""]
        llm = [r for r in results if r["total_tokens"]]
        summary = {
            "date": dt.datetime.now().isoformat(timespec="seconds"), "experiment": exp, "label": label,
            "config": json.dumps(overrides), "questions": len(rows), "runs": len(results),
            "accuracy": round(sum(r["correct"] for r in results) / len(results), 3),
            "answerable_accuracy": round(sum(r["correct"] for r in ans) / len(ans), 3) if ans else "",
            "retrieval_hit_rate": round(sum(bool(r["source_hit"]) for r in hits) / len(hits), 3) if hits else "",
            "format_ok_rate": round(sum(r["format_ok"] is True for r in llm) / len(llm), 3) if llm else "",
            "avg_total_tokens": round(sum(r["total_tokens"] for r in llm) / len(llm)) if llm else 0,
            "avg_latency_ms": round(sum(r["latency_ms"] for r in results) / len(results)),
            "avg_distinct_answers": round(sum(r.get("distinct_answers", 1) for r in results) / len(results), 2)
            if repeats > 1 else "",
            "results_file": out.name, "note": note}
        new = not LOG.exists()
        with open(LOG, "a", newline="", encoding="utf-8") as f:
            w = csv.DictWriter(f, fieldnames=list(summary.keys()))
            if new:
                w.writeheader()
            w.writerow(summary)
        print(json.dumps(summary, indent=2))


if __name__ == "__main__":
    main()
