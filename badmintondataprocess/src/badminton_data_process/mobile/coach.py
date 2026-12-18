"""Optional same-host coaching. The server owns evidence IDs and numeric facts."""
import os
import re
from threading import BoundedSemaphore

import httpx

_GATE = BoundedSemaphore(1)


def _generate(payload):
    socket = os.environ["BBA_COACH_SOCKET"]
    with httpx.Client(transport=httpx.HTTPTransport(uds=socket), timeout=7.0, trust_env=False) as client:
        response = client.post("http://localhost/generate", json=payload).raise_for_status()
        data = response.json()
    return data["text"].strip(), data["model"]


def expand(result, report, question):
    """Add coaching advice only. Never let the model supply the underlying observations."""
    side = question.side
    card = next((c for c in report["coach_cards"] if c["side"] == side), None)
    evidence = result["evidence"][:2]
    if not evidence and card and any(k in question.query for k in ("建议", "战术", "训练", "改进", "打法")):
        evidence = [e for e in report["evidence"] if e["id"] in card["evidence_ids"]][:2]
    if not evidence:
        result["fallback_reason"] = "no_evidence"
        return
    if not _GATE.acquire(blocking=False):
        result["fallback_reason"] = "busy"
        return
    try:
        sequences = []
        for item in evidence:
            events = []
            for event in item["events"][:5]:
                hitter = event.get("side")
                role = ("本方" if hitter == side else "对手") if hitter else "未确认"
                events.append(dict(role=role, stroke=event.get("stroke"), source=event.get("source"),
                                   pressure=event.get("pressure"), level=event.get("level")))
            sequences.append(events)
        payload = dict(query=question.query, side=side, sequences=sequences,
                       observation=result["answer"][:500], drill=card["drill"][:180] if card else "")
        text, model = _generate(payload)
        if (not isinstance(model, str) or not 10 <= len(text) <= 280 or
                re.search(r"[0-9%％]|https?://|<[^>]*>|比分|胜率|必胜|必然|候选球种|(?:对手|对方)(?:在|的)?高点.{0,14}抢攻", text)):
            result["fallback_reason"] = "invalid_output"
            return
        if not result["evidence"]:
            result.update(evidence=evidence, evidence_ids=[e["id"] for e in evidence],
                          sample_size=card["sample_size"], answer=card["detail"])
        result.update(engine="llm", model=model, answer=result["answer"] + "\n\n训练建议：" + text)
    except httpx.TimeoutException:
        result["fallback_reason"] = "timeout"
    except (httpx.HTTPError, OSError, KeyError, ValueError, TypeError, AttributeError):
        result["fallback_reason"] = "model_unavailable"
    finally:
        _GATE.release()
