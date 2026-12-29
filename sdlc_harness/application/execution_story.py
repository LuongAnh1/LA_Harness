"""Phase 4 told from its journal: what each agent turn did, what the Harness found when it checked, and where it is now."""

from datetime import datetime

# Turns of reviewers and testers have no TurnStarted row: the role says what they do.
_ROLE_STEPS = (("reviewer-scope", "reviewer-scope"), ("reviewer-qa", "qa_review"), ("reviewer-base", "reviewer-base"),
               ("reviewer-final", "reviewer-final"), ("qa-", "qa"),
               ("reviewer-ux", "ux_review"), ("ux", "ux_fix"))
_RECHECKS = {"reviewer-final": "finding_recheck", "ux_review": "ux_recheck"}
_TIMES = ("started_at", "ended_at", "received_at", "finished_at", "merged_at")


def instant(text):
    return datetime.fromisoformat(text.replace("Z", "+00:00")).timestamp()


def during(turns, role, moment):
    """The turn of a role that was running at a moment; one role never runs two turns at once."""
    return next((t for t in reversed(turns) if t["role"] == role and instant(t["started_at"]) <= moment <= instant(t["ended_at"])), None)


def execution_story(rows):
    """`turns` measured so far with their outcome, `checks` of the Harness, `stages` as (start, stage), the `orders`
    writers are working on and the `last` thing recorded. A row without a time happened at the latest time before it."""

    turns, checks, stages, orders = [], [], [], {}
    latest, numbers, testers, scenarios = {}, {}, {}, set()
    stage = at = last = groups = measured = None

    def outcome(role, **fields):
        latest.get(role, {}).update(fields)

    def check(name, **fields):
        checks.append({"at": at, "type": "check", "check": name, "phase": "execution", "stage": stage, **fields})
        return checks[-1]

    for row in rows:
        kind, agent = row["type"], row.get("agent_id")
        at = max([time for time in (at, *(row.get(key) for key in _TIMES)) if time], default=None)
        gate = row.get("gate") or {}
        failed_stage = None if gate.get("ok") else gate.get("stage")
        scope = f"reviewer-scope-{agent}"
        if kind == "StageStarted":
            stage = row["stage"]
            stages += [(instant(at), stage)] if at else []
        elif kind == "TurnStarted":
            orders[agent] = {"step": row.get("turn_kind"), "part": row.get("integration_pass"), "cause": (row.get("fix_packet") or {}).get("kind")}
        elif kind == "TurnMeasured":
            role = row["role"]
            turn = {**orders.get(role, {}), "step": row.get("turn_kind"), "role": role, "stage": row.get("stage") or stage,
                    "started_at": row["started_at"], "ended_at": row["ended_at"], "cut_off": bool(row.get("transport_failed"))}
            if not turn["cut_off"] and not row.get("format_only"):
                key = (turn["stage"], role, turn["step"], turn.get("part"), turn["step"] == "fix" and turn.get("cause"))
                numbers[key] = turn["number"] = numbers.get(key, 0) + 1
            turns.append(turn)
            latest[role] = turn
        elif kind == "ScopeExtended":
            if any(item.get("reviewed") is False for item in (row.get("evidence") or {}).values()):
                check("extra_files", agent=agent, files=len(row["files"]), result="passed")
            else:
                outcome(scope, rejected=0, total=len(row["files"]))
        elif kind == "TestDispute":
            outcome(scope, tests=latest.get(scope, {}).get("tests", 0) + 1)
        elif kind == "TurnChecked":
            rejected = sum(cause.get("cause") == "review_rejected" for cause in row.get("causes") or [])
            if rejected:  # The reviewer's own row tells it.
                outcome(scope, rejected=rejected, total=len(row["files"]))
            else:
                check("turn", agent=agent, step=row.get("turn_kind"), result=row["result"], failed_stage=failed_stage)
        elif kind == "MergeFinished" and ("finished_at" in row or row["result"] != "merged"):  # Not a repeat of the turn's own check.
            check("merge", agent=agent, result=row["result"], failed_stage=failed_stage)
        elif kind in ("TestFirstCorrection", "TestFirstChecked"):
            check("test_first", agent=agent, result="passed" if kind == "TestFirstChecked" else "failed")
        elif kind == "PipelineFinished":
            check("pipeline", result=row["status"], failed_stage=row.get("stage"), attempt=row.get("attempt"))
        elif kind == "FinalReview":
            outcome("reviewer-final", found=len(row["findings"]))
        elif kind == "FindingRecheck":
            seen = latest.get("reviewer-final", {})
            outcome("reviewer-final", total=seen.get("total", 0) + 1, passed=seen.get("passed", 0) + (row["verdict"] in ("ok", "resolved")))
        elif kind == "FindingTest":
            check("finding", finding=row["finding_id"], test=row["phase"], result=row["status"])
        elif kind == "QaSlots" and row.get("reason") == "start":
            groups, scenarios = check("qa_groups", groups=row.get("groups"), scenarios=0), set()
        elif kind == "QaTurnStarted":
            testers.update(dict.fromkeys(row["group"], row.get("role") or "qa"))
            scenarios.update(row["group"])
            if groups:
                groups["scenarios"] = len(scenarios)
        elif kind == "QaTurnChecked":
            results = row.get("results") or {}
            outcome(row.get("role"), result=row["status"], total=len(row["group"]),
                    passed=sum(result.get("status") == "pass" for result in results.values()))
        elif kind == "QaEvidenceRun":
            check("qa_run", result=row["status"])
        elif kind == "QaReview":
            bad = {verdict["sc"] for verdict in row["verdicts"] if verdict["verdict"] != "satisfied"}
            outcome("reviewer-" + testers.get(row["group"][0], "qa"), total=len(row["group"]), passed=len(row["group"]) - len(bad))
        elif kind == "UxEvidenceRun" and not row.get("kept_from"):
            check("ux_run", result=row["status"], tag=row.get("tag"))
        elif kind == "UxDossier":
            measured = check("ux_measure", found=row.get("ax"))
        elif kind == "UxFixAnswer" and measured and measured["found"] is None:  # Runs before the count was in the journal.
            measured["found"] = sum(item["id"].startswith("AX-") for item in row["rows"])
        elif kind == "UxReview":
            outcome("reviewer-ux", found=len(row["findings"]))
        elif kind == "UxRecheck":
            good = sum(verdict["verdict"] in ("resolved", "rejection_accepted") for verdict in row["verdicts"])
            outcome("reviewer-ux", total=len(row["verdicts"]), passed=good)
        elif kind == "UxTurnChecked":
            check("turn", agent="ux", step="ux_fix", result="queued" if row["status"] == "accepted" else "failed",
                  failed_stage=next((issue.get("stage") for issue in row.get("issues") or [] if isinstance(issue, dict)), None))
        last = {"event": kind, "stage": stage, "result": row.get("result") or row.get("status"), "attempt": row.get("attempt"),
                "tag": row.get("tag"), "browser_only": bool(row.get("browser_only_failure"))}
    return {"turns": turns, "checks": checks, "stages": stages, "orders": orders, "last": last}


def running(story, role):
    """What the turn a role is running now does: nothing measured it yet."""
    if order := story["orders"].get(role):
        return order
    step = next((step for prefix, step in _ROLE_STEPS if role.startswith(prefix)), None)
    if step in _RECHECKS and any(turn["role"] == role and "found" in turn for turn in story["turns"]):
        step = _RECHECKS[step]
    return {"step": step}
