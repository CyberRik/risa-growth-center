"""Tool-calling loop for the Growth Analyst copilot.

Flow per request:
  live context -> system prompt -> model <-> tools (max MAX_ROUNDS) -> answer
  -> deterministic grounding check (every stated number must be in tool/calculate output)
  -> if unverified numbers: one corrective round -> re-check -> flag what is still unverified.
"""
from __future__ import annotations

import datetime as dt
import hashlib
import json
import logging
import os
import re
import time
from collections import OrderedDict
from typing import Any

from app.chat import prompts
from app.chat.grounding import NumberPool, check_grounding, normalize, uncalled_citations
from app.chat.tools import SQL_RULES, TOOL_SPECS, ToolContext, compact_schema, run_tool

log = logging.getLogger("app.chat")

# Fast first, then accurate. Qwen3.8-27B on Cerebras: best eval pass rate of all candidates at ~3 s median per
# answer (Qwen3-235B on its default providers: 8-12 s median, 25-35 s p90). Next: gpt-oss-120b on Cerebras (~2 s,
# about one question less accurate), then the slower proven models on other providers in case Cerebras is down.
# Benchmark: evals/results.md ("Model / provider latency benchmark").
DEFAULT_MODEL = "Qwen/Qwen3.8-27B:cerebras"
FALLBACK_MODELS = ["openai/gpt-oss-120b:cerebras", "Qwen/Qwen3-235B-A22B-Instruct-2507", "openai/gpt-oss-120b",
                   "meta-llama/Llama-3.3-70B-Instruct"]
FAST_PROVIDERS = (":cerebras", ":groq", ":sambanova")
MAX_ROUNDS = 6
TEMPERATURE = 0.1
MAX_TOKENS = 1600
MAX_HISTORY_MESSAGES = 16
REASONING_EFFORT = "low"  # gpt-oss only
# thinking models: hidden reasoning counts against max_tokens, so give them room for reasoning + a full answer
THINKING_MODELS = ("openai/gpt-oss", "Qwen/Qwen3.8")
MAX_TOKENS_THINKING = 4000
LLM_TIMEOUT = 60  # seconds per call
FAST_TIMEOUT = 20  # a fast provider answers in < 6 s; if it hangs, move on to the next model instead of waiting

# reply-hash -> tool trace of the turn that produced it (so follow-ups know what was looked at)
_TURN_CACHE: "OrderedDict[str, list[dict]]" = OrderedDict()
_TURN_CACHE_MAX = 500


def _models() -> list[str]:
    first = os.environ.get("LLM_MODEL") or DEFAULT_MODEL
    fb = os.environ.get("LLM_FALLBACKS")
    if fb is not None:  # comma-separated; "" or "none" disables fallbacks (used by the model benchmark)
        fallbacks = [m.strip() for m in fb.split(",") if m.strip() and m.strip().lower() != "none"]
    else:  # an LLM_MODEL override still falls back to the fast default first
        fallbacks = [DEFAULT_MODEL] + FALLBACK_MODELS
    out = [first]
    for m in fallbacks:
        if m not in out:
            out.append(m)
    return out


def _is_thinking(model: str) -> bool:
    return model.split(":")[0].startswith(THINKING_MODELS)


def _model_kwargs(model: str, no_think: bool = False) -> dict:
    """Per-model request options. gpt-oss: low reasoning effort cuts latency a lot on these lookups.
    no_think=True is the rescue call after a thinking model spent its whole token budget reasoning."""
    base = model.split(":")[0]
    if base.startswith("openai/gpt-oss"):
        effort = "low" if no_think else os.environ.get("LLM_REASONING_EFFORT", REASONING_EFFORT)
        return {"extra_body": {"reasoning_effort": effort}} if effort else {}
    if base.startswith("Qwen/Qwen3.8") and no_think:
        return {"extra_body": {"reasoning_effort": "none"}}
    return {}


def _client(timeout: float = LLM_TIMEOUT):
    from huggingface_hub import InferenceClient

    return InferenceClient(token=os.environ.get("HF_TOKEN"), timeout=timeout)


def _hash(text: str) -> str:
    return hashlib.sha1((text or "").strip().encode("utf-8")).hexdigest()


def _remember(reply: str, trace: list[dict]):
    _TURN_CACHE[_hash(reply)] = [{"tool": t["tool"], "args": t["args"], "summary": t["summary"]} for t in trace]
    while len(_TURN_CACHE) > _TURN_CACHE_MAX:
        _TURN_CACHE.popitem(last=False)


# ------------------------------------------------------------------ live context
def live_context(conn, as_of: str | None) -> dict:
    ev = conn.execute("SELECT * FROM event LIMIT 1").fetchone()
    ev = dict(ev) if ev else {}
    hist_end = ev.get("history_end") or "2025-04-20"
    as_of = as_of or hist_end
    rng = conn.execute("SELECT min(activity_date), max(activity_date) FROM campaign_daily").fetchone()
    camps = conn.execute(
        "SELECT campaign_id, campaign_name, channel, owner_name, COALESCE(status,'active') FROM campaigns ORDER BY campaign_id"
    ).fetchall()
    start, end = str(ev.get("event_starts_at") or ""), str(ev.get("event_ends_at") or "")
    if end and as_of > end[:10]:
        status = "the event has ENDED (post-event review; attendance is final)"
    elif start and as_of >= start[:10]:
        status = "the event is IN PROGRESS"
    elif start:
        status = "the event has NOT started yet (pre-event; projections apply)"
    else:
        status = "unknown"
    return {
        "today": dt.date.today().isoformat(),
        "as_of": as_of,
        "history_start": ev.get("history_start"),
        "history_end": hist_end,
        "daily_min": rng[0] if rng else None,
        "daily_max": rng[1] if rng else None,
        "event_name": ev.get("event_name", "CampusFest 2025"),
        "event_start": start,
        "event_end": end,
        "event_status": status,
        "schema": compact_schema(conn),
        "sql_rules": SQL_RULES,
        "campaigns": "; ".join(f"{c[0]} = {c[1]} / {c[2]} / {c[3]} / {c[4]}" for c in camps),
    }


def build_system_prompt(ctx: dict) -> str:
    return prompts.SYSTEM_TEMPLATE.format(**ctx)


# ------------------------------------------------------------------ message handling
def _history(messages: list[dict]) -> list[dict]:
    out = []
    for m in messages[-MAX_HISTORY_MESSAGES:]:
        role = m.get("role")
        content = str(m.get("content") or "")
        if role not in ("user", "assistant") or not content.strip():
            continue
        if role == "assistant":
            trace = m.get("tool_trace") or _TURN_CACHE.get(_hash(content))
            if trace:
                calls = "; ".join(
                    f"{t['tool']}({json.dumps(t.get('args') or {}, ensure_ascii=False, separators=(',', ':'))[:160]})"
                    for t in trace[:10]
                )
                content = content + f"\n\n[context for follow-ups - tools used in this turn: {calls}]"
        out.append({"role": role, "content": content})
    return out


def _parse_args(raw: Any) -> dict:
    if isinstance(raw, dict):
        return raw
    if not raw:
        return {}
    try:
        v = json.loads(raw)
        return v if isinstance(v, dict) else {}
    except (ValueError, TypeError):
        # tolerate trailing junk / single quotes from some providers
        m = re.search(r"\{.*\}", str(raw), re.S)
        if m:
            try:
                return json.loads(m.group(0))
            except ValueError:
                pass
    return {}


def _strip_think(text: str) -> str:
    return normalize(re.sub(r"<think>.*?</think>", "", text or "", flags=re.S)).strip()


class LLMUnavailable(RuntimeError):
    pass


class _Caller:
    """Calls the first model that works; sticks to it for the rest of the turn."""

    def __init__(self, client=None):
        self.client = client or _client()
        self.fast_client = client or _client(FAST_TIMEOUT)
        self.models = _models()
        self.idx = 0
        self.errors: list[str] = []
        self.calls: list[float] = []  # seconds per successful LLM call

    @property
    def model(self) -> str:
        return self.models[min(self.idx, len(self.models) - 1)]

    def __call__(self, messages, tools=True):
        while self.idx < len(self.models):
            model = self.models[self.idx]
            for attempt in range(2):
                try:
                    thinking = _is_thinking(model)
                    kw = dict(messages=messages, model=model, temperature=TEMPERATURE,
                              max_tokens=MAX_TOKENS_THINKING if thinking else MAX_TOKENS)
                    kw.update(_model_kwargs(model))
                    if tools:
                        kw["tools"] = TOOL_SPECS
                        kw["tool_choice"] = "auto"
                    cl = self.fast_client if model.endswith(FAST_PROVIDERS) else self.client
                    t0 = time.perf_counter()
                    r = cl.chat_completion(**kw)
                    self.calls.append(round(time.perf_counter() - t0, 2))
                    msg = r.choices[0].message
                    if thinking and not msg.tool_calls and not _strip_think(msg.content or ""):
                        # the whole budget went into hidden reasoning: ask again for the answer, without thinking
                        log.warning("%s returned no answer (finish=%s); retrying without reasoning", model,
                                    getattr(r.choices[0], "finish_reason", None))
                        kw.update(_model_kwargs(model, no_think=True))
                        t0 = time.perf_counter()
                        r = cl.chat_completion(**kw)
                        self.calls.append(round(time.perf_counter() - t0, 2))
                        msg = r.choices[0].message
                    return msg
                except Exception as e:  # provider / network / bad request
                    msg = f"{model}: {type(e).__name__}: {str(e)[:200]}"
                    self.errors.append(msg)
                    log.warning("LLM call failed: %s", msg)
                    if attempt == 0 and re.search(r"429|5\d\d|timeout|timed out|connection", str(e), re.I):
                        time.sleep(1.5)
                        continue
                    break
            self.idx += 1
        raise LLMUnavailable("; ".join(self.errors[-3:]))


def _assistant_msg(msg) -> dict:
    calls = []
    for tc in msg.tool_calls or []:
        args = tc.function.arguments
        calls.append({
            "id": tc.id or f"call_{len(calls)}",
            "type": "function",
            "function": {"name": tc.function.name, "arguments": args if isinstance(args, str) else json.dumps(args)},
        })
    d = {"role": "assistant", "content": msg.content or ""}
    if calls:
        d["tool_calls"] = calls
    return d


def _run_rounds(call: _Caller, convo: list[dict], ctx: ToolContext, max_rounds: int) -> str:
    for _ in range(max_rounds):
        msg = call(convo)
        if not msg.tool_calls:
            return _strip_think(msg.content or "")
        am = _assistant_msg(msg)
        convo.append(am)
        for tc in am["tool_calls"]:
            name = tc["function"]["name"]
            args = _parse_args(tc["function"]["arguments"])
            result = run_tool(ctx, name, args)
            convo.append({"role": "tool", "tool_call_id": tc["id"], "name": name, "content": result})
    convo.append({"role": "user", "content": prompts.FINAL_NUDGE})
    msg = call(convo, tools=False)
    return _strip_think(msg.content or "")


_ACTION_CLAIM_RE = re.compile(
    r"\b(?:I(?:'ve| have)? propos|has been (?:proposed|created|added|paused|stopped|updated|set|scheduled)|"
    r"(?:task|note|change|action|update) (?:is|was) (?:proposed|created|added)|click \**confirm)"
    r"|\"type\"\s*:\s*\"(?:create_task|update_campaign|add_note)\"",
    re.I,
)
_EXECUTED_CLAIM_RE = re.compile(
    r"\b(?:has|have) been (?:created|added|paused|stopped|updated|set|scheduled|applied)\b(?![^.]*\b(?:once|after|when) you (?:click|confirm))",
    re.I,
)
_REFUSAL_RE = re.compile(
    r"cannot answer|can't answer|can not answer|not (?:available|captured|tracked|recorded) in|does(?:n't| not) (?:contain|include|have)|no data (?:on|for|about)",
    re.I,
)


# the user asked for something to be done (task / pause / budget / note / "propose")
_USER_ACTION_RE = re.compile(
    r"\b(?:propose|create|add|make|open|log|assign|raise)\b[^.?!]{0,40}\b(?:task|action|note|ticket|to-?do)\b"
    r"|\bpropose\b|\b(?:pause|stop|resume|reactivate)\b[^.?!]{0,40}\b(?:campaign|it|that|this|C0\d)\b"
    r"|\bset\b[^.?!]{0,40}\bbudget\b|\b(?:go ahead|do it|yes,? (?:please|do it|create|go))\b",
    re.I,
)
# the model asked for permission in text instead of emitting a proposal (the Confirm card IS the permission step)
_ASKS_PERMISSION_RE = re.compile(
    r"\b(?:shall I|should I|do you want me to|would you like me to|want me to|let me know if you(?:'d| would)? like me to|"
    r"if you(?:'d| would)? like,? I can|I can)\b[^.?!]{0,60}?\b(?:proceed|create|add|propose|pause|stop|set up|"
    r"assign|log|open|reallocate|update)\b",
    re.I,
)


def _post_check(reply: str, ctx: ToolContext, last_user: str = "") -> tuple[dict, list[str]]:
    """Deterministic checks on a draft answer. Returns (grounding report, corrective instructions)."""
    g = check_grounding(reply, ctx.pool)
    called = {t["tool"] for t in ctx.trace}
    g["uncalled_citations"] = uncalled_citations(reply, called)
    issues = []
    if g["unverified"]:
        issues.append(prompts.GROUNDING_RETRY.format(nums=", ".join(g["unverified"])))
    if not ctx.proposals and (
        _ACTION_CLAIM_RE.search(reply or "")
        or _USER_ACTION_RE.search(last_user or "")
        or _ASKS_PERMISSION_RE.search(reply or "")
    ):
        issues.append(prompts.ACTION_RETRY)
    elif ctx.proposals and _EXECUTED_CLAIM_RE.search(reply or ""):
        issues.append(prompts.EXECUTED_CLAIM_RETRY)
    elif ctx.proposals and "?" in (last_user or "") and len((reply or "").strip()) < 300:
        # proposing must not replace the analysis the user asked for
        issues.append(prompts.FULL_ANSWER_RETRY)
    if not called and _REFUSAL_RE.search(reply or ""):
        issues.append(prompts.REFUSAL_VERIFY)
    if g["uncalled_citations"]:
        tools = ", ".join(g["uncalled_citations"])
        issues.append(prompts.CITATION_RETRY.format(tools=tools, it="it" if len(g["uncalled_citations"]) == 1 else "them"))
    return g, issues


# ------------------------------------------------------------------ public entry point
def chat(messages: list[dict], as_of: str | None = None, *, conn=None, db_path: str | None = None,
         client=None, max_rounds: int = MAX_ROUNDS) -> dict:
    from app import db as appdb

    t_start = time.perf_counter()
    own = conn is None
    if own:
        conn = appdb.get_conn(db_path)
    db_file = str(db_path or appdb.db_path())
    try:
        live = live_context(conn, as_of)
        ctx = ToolContext(conn=conn, db_path=db_file, as_of=live["as_of"])
        system = build_system_prompt(live)
        hist = _history(messages)
        last_user = hist[-1]["content"] if hist else ""
        ctx.last_user = last_user if hist and hist[-1]["role"] == "user" else ""
        if not hist or hist[-1]["role"] != "user":
            return {"reply": "Ask me a question about the campaign data.", "tool_trace": [], "proposed_actions": [],
                    "model": None, "as_of": live["as_of"], "grounding": {"checked": 0, "verified": 0, "unverified": [], "uncalled_citations": []}}
        # numbers the user typed and numbers in earlier (already checked) answers are legitimate sources
        for m in hist:
            ctx.pool.add_text(m["content"])
        ctx.pool.add_text(live["as_of"])
        convo = [{"role": "system", "content": system}] + hist
        call = _Caller(client)
        try:
            reply = _run_rounds(call, convo, ctx, max_rounds)
            grounding, issues = _post_check(reply, ctx, last_user)
            retried = False
            first_pass = {"unverified": list(grounding["unverified"]), "uncalled_citations": list(grounding["uncalled_citations"])}
            if issues:
                retried = True
                convo.append({"role": "assistant", "content": reply})
                convo.append({"role": "user", "content": " ".join(issues)})
                try:
                    reply2 = _run_rounds(call, convo, ctx, 3)
                except LLMUnavailable:
                    reply2 = ""
                only_proposal = (reply2 and "evidence" in reply.lower() and "evidence" not in reply2.lower()
                                 and len(reply) > len(reply2))
                if reply2 and (only_proposal or (len(reply2.strip()) < 300 and len(reply) > 2 * len(reply2)
                                                 and not grounding["unverified"])):
                    # the corrective round only added the proposal: keep the analysis, drop the permission question
                    kept = "\n".join(ln for ln in reply.splitlines() if not _ASKS_PERMISSION_RE.search(ln)).rstrip()
                    reply2 = kept + "\n\n" + reply2.strip()
                if reply2:
                    g2, _ = _post_check(reply2, ctx, last_user)
                    if len(g2["unverified"]) + len(g2["uncalled_citations"]) <= len(grounding["unverified"]) + len(grounding["uncalled_citations"]):
                        reply, grounding = reply2, g2
            grounding["retried"] = retried
            grounding["first_pass"] = first_pass
            if grounding["unverified"]:
                reply += (
                    "\n\n> **Grounding check:** these figures could not be matched to a tool result and should be "
                    "treated as unverified: " + ", ".join(grounding["unverified"])
                )
            if grounding["uncalled_citations"]:
                reply += (
                    "\n\n> **Citation check:** this answer cites " + ", ".join(grounding["uncalled_citations"])
                    + " but that tool was not run for this answer; treat those statements as unverified."
                )
        except LLMUnavailable as e:
            log.error("all models failed: %s", e)
            reply = (
                "The language model is unavailable right now, so I can't analyse this question. "
                "The dashboard numbers are unaffected. Please retry in a minute."
            )
            grounding = {"checked": 0, "verified": 0, "unverified": [], "uncalled_citations": [], "retried": False}
        if not reply.strip():
            reply = "I could not produce an answer from the data for this question. Please rephrase or narrow it."
        _remember(reply, ctx.trace)
        return {
            "reply": reply,
            "tool_trace": ctx.trace,
            "proposed_actions": [
                {"id": p["id"], "type": p["type"], "payload": p["payload"], "summary": p["summary"],
                 "rationale": p.get("rationale", "")}
                for p in ctx.proposals
            ],
            "model": call.model if "call" in locals() else None,
            "as_of": live["as_of"],
            "grounding": grounding,
            "timing": {
                "seconds": round(time.perf_counter() - t_start, 2),
                "llm_calls": len(call.calls) if "call" in locals() else 0,
                "llm_seconds": round(sum(call.calls), 2) if "call" in locals() else 0,
            },
        }
    finally:
        if own:
            conn.close()
