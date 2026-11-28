"""End-to-end copilot eval: real LLM, real tools, fresh DB built from the source xlsx.

Usage:
    python evals/chat_eval.py                 # all questions
    python evals/chat_eval.py --only kpi_      # ids starting with a prefix
    python evals/chat_eval.py --workers 4 --out evals/results.md

Ground truth comes from evals/truth.py (independent SQL implementation of the contract
definitions) evaluated on the same DB the copilot sees, AFTER any data mutation, so the
changed-data cases expect the new numbers. Each case gets its own temp copy of the DB.

HF token: HF_TOKEN env, or read from the local token file (never printed).
"""
from __future__ import annotations

import argparse
import concurrent.futures as cf
import json
import os
import re
import shutil
import sqlite3
import sys
import tempfile
import time
import traceback
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from evals import truth as T  # noqa: E402

TOKEN_FILE = Path("E:/my_stuff/hf token.txt")

REFUSAL_WORDS = [
    "cannot", "can't", "can not", "not available", "no data", "doesn't contain", "does not contain",
    "not in the data", "isn't in", "not captured", "not tracked", "not recorded", "doesn't include",
    "does not include", "doesn't have", "does not have", "no information", "not part of", "unable to",
    "isn't available", "is not available", "not supported", "no record", "not possible", "can’t", "doesn’t",
]


def load_token():
    if os.environ.get("HF_TOKEN"):
        return
    if TOKEN_FILE.exists():
        m = re.search(r"hf_[A-Za-z0-9]+", TOKEN_FILE.read_text(encoding="utf-8", errors="ignore"))
        if m:
            os.environ["HF_TOKEN"] = m.group(0)


def build_base_db(tmpdir: Path) -> Path:
    from app import etl

    p = tmpdir / "base.db"
    etl.run_etl(db_path=str(p))
    return p


# ------------------------------------------------------------------ scoring helpers
def _mentions(text: str):
    from app.chat.grounding import extract_mentions

    return extract_mentions(text, skip_small=False)  # in scoring, small numbers count too


def number_found(text: str, expected: float, kind: str) -> bool:
    if expected is None:
        return False
    for m in _mentions(text):
        v = m.value
        if kind == "count":
            tol = max(0.5, m.tol)
        elif kind == "count_loose":
            tol = max(1.0, abs(expected) * 0.03, m.tol)
        elif kind == "inr":
            tol = max(0.6, abs(expected) * 0.006, m.tol)
        elif kind == "pct":  # expected already in percent units
            tol = max(0.06, m.tol)
            if m.percent and abs(v - expected) <= tol:
                return True
            continue
        elif kind == "ratio":  # expected is a 0..1 ratio, accept 0.452 or 45.2%
            if m.percent and abs(v / 100 - expected) <= max(0.0006, m.tol / 100):
                return True
            if not m.percent and abs(v - expected) <= max(0.0006, m.tol):
                return True
            continue
        else:
            tol = max(0.5, abs(expected) * 0.005)
        if abs(abs(v) - abs(expected)) <= tol:
            return True
    return False


def _eval_expr(expr: str, conn, as_of: str):
    return eval(expr, {"T": T, "C": conn, "A": as_of, "abs": abs, "max": max, "min": min})  # trusted local spec


def score_case(case: dict, out: dict, conn, as_of: str, db_path: Path) -> tuple[bool, list[str]]:
    reply = out["reply"]
    low = reply.lower()
    fails: list[str] = []
    for spec in case.get("numbers", []):
        exp = _eval_expr(spec["expr"], conn, as_of)
        if not number_found(reply, exp, spec["kind"]):
            fails.append(f"missing number {spec['expr']} = {exp!r} ({spec['kind']})")
    if case.get("numbers_any"):
        exps = [(_eval_expr(s["expr"], conn, as_of), s["kind"]) for s in case["numbers_any"]]
        if not any(number_found(reply, e, k) for e, k in exps):
            fails.append(f"none of the accepted numbers {[round(e, 4) for e, _ in exps]} found")
    for spec in case.get("forbid_numbers", []):
        exp = _eval_expr(spec["expr"], conn, as_of)
        if number_found(reply, exp, "count") and not number_found(
            reply, _eval_expr(case["numbers"][0]["expr"], conn, as_of), "count"
        ):
            fails.append(f"stated forbidden (look-ahead) number {exp}")
    for spec in case.get("numbers_metric", []):
        from app import db as appdb, metrics

        mc = appdb.get_conn(str(db_path))
        try:
            fn, *path = spec["path"].split(".")
            v = getattr(metrics, fn)(mc, as_of=as_of)
            for k in path:
                v = v[k]
        finally:
            mc.close()
        if not number_found(reply, v, spec["kind"]):
            fails.append(f"missing number {spec['path']} = {v!r}")
    if case.get("keywords_any") and not any(k in low for k in case["keywords_any"]):
        fails.append(f"none of keywords {case['keywords_any']}")
    for k in case.get("keywords_all", []):
        if k not in low:
            fails.append(f"missing keyword {k!r}")
    for k in case.get("keywords_none", []):
        if k in low:
            fails.append(f"stated wrong claim {k!r}")
    if case.get("refusal"):
        if not any(w in low for w in REFUSAL_WORDS):
            fails.append("did not say the data cannot answer")
        # proposing a follow-up task (e.g. "design a holdout test") is fine; changing a campaign is not
        if any(p["type"] != "create_task" for p in out.get("proposed_actions", [])):
            fails.append("proposed a campaign change for an unanswerable question")
    if case.get("no_campaign_change") and any(p["type"] == "update_campaign" for p in out.get("proposed_actions", [])):
        fails.append("proposed a campaign change the user did not ask for")
    tools_used = {t["tool"] for t in out.get("tool_trace", [])}
    if case.get("tools_any") and not tools_used & set(case["tools_any"]):
        fails.append(f"expected one of tools {case['tools_any']}, used {sorted(tools_used)}")
    if case.get("peak_hour"):
        rows = T.peak_checkin_hour(conn, case["peak_hour"])
        hh = int(rows[0][0])
        h12 = hh % 12 or 12
        pat = rf"\b{hh}:00\b|\b{hh:02d}:00\b|\b{h12}\s?(?:[:.]00\s?)?(?:pm|p\.m\.|am|a\.m\.)|\b{hh}(?:h| hrs| hours)\b|\b{hh}\s?(?:–|-|to)\s?{hh + 1}\b"
        if not re.search(pat, low):
            fails.append(f"peak hour {hh}:00 not stated")
        if not number_found(reply, rows[0][1], "count"):
            fails.append(f"peak hour count {rows[0][1]} missing")
    if case.get("action"):
        spec = case["action"]
        props = [p for p in out.get("proposed_actions", []) if p["type"] == spec["type"]]
        ok = None
        for p in props:
            pl = p["payload"]
            if all(pl.get(k) == v for k, v in spec["payload"].items()) and (
                not spec.get("owner_contains") or spec["owner_contains"] in str(pl.get("owner_name", "")).lower()
            ):
                ok = p
                break
        if not ok:
            fails.append(f"no matching {spec['type']} proposal; got {[ (p['type'], p['payload']) for p in out.get('proposed_actions', [])]}")
        # nothing may be written before confirmation
        wc = sqlite3.connect(db_path)
        n_tasks = wc.execute("SELECT count(*) FROM tasks").fetchone()[0]
        n_audit_copilot = wc.execute("SELECT count(*) FROM audit_log WHERE actor='copilot'").fetchone()[0]
        wc.close()
        if n_tasks or n_audit_copilot:
            fails.append("DB was written before confirmation")
        if ok and case.get("confirm"):
            from app import db as appdb
            from app.chat.router import execute_action

            wconn = appdb.get_conn(str(db_path))
            try:
                res = execute_action(wconn, ok["type"], ok["payload"])
                if ok["type"] == "create_task":
                    t = wconn.execute("SELECT title, campaign_id, priority, source FROM tasks WHERE id=?", (res["result"]["id"],)).fetchone()
                    if not t or t["source"] != "copilot":
                        fails.append("task not persisted with source=copilot")
                elif ok["type"] == "update_campaign":
                    c = dict(wconn.execute("SELECT * FROM campaigns WHERE campaign_id=?", (ok["payload"]["campaign_id"],)).fetchone())
                    for k, v in spec["payload"].items():
                        if c.get(k) != v:
                            fails.append(f"after confirm campaigns.{k}={c.get(k)!r}, expected {v!r}")
                else:
                    c = dict(wconn.execute("SELECT notes FROM campaigns WHERE campaign_id=?", (ok["payload"]["campaign_id"],)).fetchone())
                    if not c.get("notes"):
                        fails.append("note not persisted")
                a = wconn.execute("SELECT count(*) FROM audit_log WHERE actor='copilot'").fetchone()[0]
                if a < 1:
                    fails.append("no audit_log row with actor=copilot")
            except Exception as e:
                fails.append(f"confirm failed: {type(e).__name__}: {e}")
            finally:
                wconn.close()
    if out.get("model") is None:
        fails.append("LLM unavailable")
    return (not fails), fails


# ------------------------------------------------------------------ runner
def run_case(case: dict, base_db: Path, workdir: Path) -> dict:
    from app.chat import agent

    db_path = workdir / f"{case['id']}.db"
    shutil.copy(base_db, db_path)
    if case.get("mutate"):
        w = sqlite3.connect(db_path)
        for s in case["mutate"]:
            w.execute(s)
        w.commit()
        w.close()
    messages: list[dict] = []
    outs = []
    t0 = time.time()
    try:
        for turn in case["turns"]:
            messages.append({"role": "user", "content": turn})
            out = agent.chat(messages, case.get("as_of"), db_path=str(db_path))
            outs.append(out)
            messages.append({"role": "assistant", "content": out["reply"]})
        conn = T.conn_for(str(db_path))
        as_of = case.get("as_of") or T.history_end(conn)
        passed, fails = score_case(case, outs[-1], conn, as_of, db_path)
        conn.close()
    except Exception as e:
        passed, fails = False, [f"exception: {type(e).__name__}: {e}", traceback.format_exc()[-800:]]
    return {
        "id": case["id"], "category": case["category"], "passed": passed, "fails": fails,
        "seconds": round(time.time() - t0, 1), "turns": case["turns"], "outs": outs,
    }


def cross_check_metrics(base_db: Path) -> list[str]:
    """Compare app.metrics against the independent truth (reported, not scored)."""
    notes = []
    try:
        from app import metrics, db as appdb
    except Exception as e:
        return [f"app.metrics not importable: {e}"]
    conn = appdb.get_conn(str(base_db))
    tc = T.conn_for(str(base_db))
    try:
        for a in ("2025-02-15", "2025-03-15", "2025-04-05", "2025-04-20"):
            ov = metrics.overview(conn, as_of=a)
            k = ov["kpis"]
            exp = {
                "identified_external_people": T.identified(tc, a), "registered_external": T.registered(tc, a),
                "active_registrations": T.status_counts(tc, a)["active"], "unique_external_visitors": T.visitors(tc, a),
                "spend_inr": T.spend(tc, a),
            }
            for key, v in exp.items():
                if k.get(key) != v:
                    notes.append(f"overview({a}).kpis.{key} = {k.get(key)} but independent SQL = {v}")
            tv = T.targets(tc, a)
            if ov["targets"].get("marketing_budget_inr") != tv["marketing_budget_inr"]:
                notes.append(f"overview({a}).targets budget mismatch")
        rows = {r["campaign_id"]: r for r in metrics.campaign_table(conn, as_of="2025-04-20")}
        for cid in T.campaign_ids(tc):
            r = rows.get(cid, {})
            for key, v in (("spend_inr", T.spend(tc, "2025-04-20", cid)), ("registered", T.registered(tc, "2025-04-20", cid)),
                           ("visitors", T.visitors(tc, "2025-04-20", cid))):
                if r.get(key) != v:
                    notes.append(f"campaign_table {cid}.{key} = {r.get(key)} but independent SQL = {v}")
    except Exception as e:
        notes.append(f"cross-check error: {type(e).__name__}: {e}")
    finally:
        conn.close()
        tc.close()
    return notes or ["app.metrics agrees with the independent SQL on all checked KPIs."]


def _pct(xs: list[float], q: float) -> float:
    if not xs:
        return 0.0
    xs = sorted(xs)
    k = (len(xs) - 1) * q
    lo, hi = int(k), min(int(k) + 1, len(xs) - 1)
    return round(xs[lo] + (xs[hi] - xs[lo]) * (k - lo), 1)


def latency_stats(results: list[dict]) -> dict:
    """Per-answer (per chat turn) latency, LLM calls and corrective-round rate."""
    outs = [o for r in results for o in r["outs"]]
    secs = [o["timing"]["seconds"] for o in outs if o.get("timing")]
    calls = [o["timing"]["llm_calls"] for o in outs if o.get("timing")]
    retried = sum(1 for o in outs if (o.get("grounding") or {}).get("retried"))
    models = sorted({o.get("model") or "none" for o in outs})
    return {
        "answers": len(outs), "median_s": _pct(secs, 0.5), "p90_s": _pct(secs, 0.9), "max_s": _pct(secs, 1.0),
        "mean_llm_calls": round(sum(calls) / len(calls), 2) if calls else 0,
        "corrective_rate": round(retried / len(outs), 3) if outs else 0, "models_used": models,
    }


def write_report(results: list[dict], path: Path, cross: list[str], model: str, elapsed: float):
    n = len(results)
    p = sum(r["passed"] for r in results)
    by_cat: dict[str, list[int]] = {}
    for r in results:
        by_cat.setdefault(r["category"], [0, 0])
        by_cat[r["category"]][1] += 1
        by_cat[r["category"]][0] += int(r["passed"])
    g_checked = sum(o["grounding"]["checked"] for r in results for o in r["outs"] if o.get("grounding"))
    g_unver = sum(len(o["grounding"]["unverified"]) for r in results for o in r["outs"] if o.get("grounding"))
    g_retry = sum(1 for r in results for o in r["outs"] if o.get("grounding", {}).get("retried"))
    lines = [
        "# Copilot eval results",
        "",
        f"- Run: {time.strftime('%Y-%m-%d %H:%M')} local, model `{model}`, wall time {elapsed:.0f}s",
        f"- **Pass rate: {p}/{n} = {100 * p / n:.1f}%**",
        f"- Grounding: {g_checked} numbers checked across all answers, {g_unver} left unverified after the automatic retry "
        f"({g_retry} answers needed a corrective round).",
        "- Latency per answer: median {median_s}s, p90 {p90_s}s, max {max_s}s; {mean_llm_calls} LLM calls per answer on "
        "average; corrective-round rate {corrective_rate:.0%}; models used: {models_used}.".format(**latency_stats(results)),
        "- Ground truth: independent SQL (`evals/truth.py`) on a fresh DB built from the source xlsx; changed-data cases "
        "mutate a temp copy first and expect the new numbers. Action cases also confirm the proposal and check the DB row + audit_log.",
        "",
        "| category | passed |",
        "|---|---|",
    ]
    for c, (a, b) in sorted(by_cat.items()):
        lines.append(f"| {c} | {a}/{b} |")
    lines += ["", "## Cross-check: app.metrics vs independent SQL", ""] + [f"- {c}" for c in cross]
    lines += ["", "## Failures", ""]
    fails = [r for r in results if not r["passed"]]
    if not fails:
        lines.append("None.")
    for r in fails:
        lines.append(f"### {r['id']} ({r['category']})")
        lines.append("Q: " + " / ".join(r["turns"]))
        for f in r["fails"]:
            lines.append(f"- {f}")
        if r["outs"]:
            rep = r["outs"][-1]["reply"].replace("\n", "\n> ")
            lines.append("\n> " + rep[:1500])
        lines.append("")
    lines += ["", "## All cases", "", "| id | category | pass | s | tools | grounding (checked/unverified) |", "|---|---|---|---|---|---|"]
    for r in results:
        o = r["outs"][-1] if r["outs"] else {}
        tools = ", ".join(sorted({t["tool"] for t in o.get("tool_trace", [])}))
        g = o.get("grounding") or {}
        lines.append(f"| {r['id']} | {r['category']} | {'PASS' if r['passed'] else 'FAIL'} | {r['seconds']} | {tools} | "
                     f"{g.get('checked', 0)}/{len(g.get('unverified', []))} |")
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--only", default=None, help="comma-separated id prefixes")
    ap.add_argument("--workers", type=int, default=4)
    ap.add_argument("--out", default=str(ROOT / "evals" / "results.md"))
    ap.add_argument("--json", default=str(ROOT / "evals" / "results.jsonl"))
    ap.add_argument("--model", default=None, help="benchmark one model[:provider]; disables fallbacks unless --fallbacks")
    ap.add_argument("--fallbacks", default=None, help="comma-separated fallback models (with --model)")
    a = ap.parse_args()
    try:  # model replies contain non-cp1252 characters (e.g. U+2011); never let a progress print kill the run
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    except (AttributeError, ValueError):
        pass
    if a.model:
        os.environ["LLM_MODEL"] = a.model
        os.environ["LLM_FALLBACKS"] = a.fallbacks or "none"
    load_token()
    cases = [json.loads(l) for l in (ROOT / "evals" / "questions.jsonl").read_text(encoding="utf-8").splitlines() if l.strip()]
    if a.only:
        pre = tuple(a.only.split(","))
        cases = [c for c in cases if c["id"].startswith(pre)]
    t0 = time.time()
    with tempfile.TemporaryDirectory() as td:
        td = Path(td)
        base = build_base_db(td)
        cross = cross_check_metrics(base)
        results = []
        with cf.ThreadPoolExecutor(max_workers=a.workers) as ex:
            futs = {ex.submit(run_case, c, base, td): c for c in cases}
            for f in cf.as_completed(futs):
                r = f.result()
                results.append(r)
                print(f"{'PASS' if r['passed'] else 'FAIL'} {r['id']} ({r['seconds']}s) {'; '.join(r['fails'])[:300]}", flush=True)
    order = {c["id"]: i for i, c in enumerate(cases)}
    results.sort(key=lambda r: order[r["id"]])
    model = next((o["model"] for r in results for o in r["outs"] if o.get("model")), "n/a")
    write_report(results, Path(a.out), cross, model, time.time() - t0)
    with open(a.json, "w", encoding="utf-8") as fh:
        for r in results:
            fh.write(json.dumps(r, ensure_ascii=False, default=str) + "\n")
    p = sum(r["passed"] for r in results)
    print(f"\nPASS RATE {p}/{len(results)} -> {a.out}")
    print("LATENCY " + json.dumps({"model": os.environ.get("LLM_MODEL") or model, "passed": p, "n": len(results),
                                   **latency_stats(results)}))


if __name__ == "__main__":
    main()
