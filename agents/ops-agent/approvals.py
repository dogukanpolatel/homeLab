"""Approval screen: every waiting request from every chat, decided one by one or in bulk.

DEMO: there is no login, the approver only types a name. In production the name and the
right to approve come from the company login (SSO), and requests live in a database.
"""
import time
import uuid
from pathlib import Path
from threading import Lock

from fastapi import APIRouter, HTTPException
from fastapi.responses import FileResponse
from pydantic import BaseModel, Field

from desk import FLOWS, Desk, desks, slug
from tracing import trace

router = APIRouter()
decisions = []  # newest first
lock = Lock()  # two approvers can press the button at the same moment


def waiting():
    return [(session, desk, job) for session, desk in list(desks.items())
            for job, s in list(desk.status.items()) if s == "waiting"]


def row(desk, job):
    ticket = desk.tickets[job]
    return {
        "no": ticket["no"],
        "flow": desk.flow,
        "flow_name": desk.rules["name"],
        "job": desk.jobs[job]["title"],
        "who": desk.who or "isimsiz",
        "values": desk.values(job),
        "minutes": int((time.time() - ticket["since"]) / 60),
        "critical": desk.critical(job),
        "checks": desk.checks(job),
    }


class Decision(BaseModel):
    numbers: list[str] = Field(min_length=1, max_length=200)
    approve: bool
    who: str = Field(min_length=1, max_length=60)
    reason: str = Field("", max_length=300)


class Samples(BaseModel):
    flow: str


@router.get("/approvals")
def page():
    return FileResponse(Path(__file__).with_name("approvals.html"))


@router.get("/approvals/list")
def listing():
    rows = sorted((row(desk, job) for _, desk, job in waiting()), key=lambda r: r["no"])
    return {
        "waiting": rows,
        "decisions": decisions[:30],
        "flows": [{"id": i, "name": f["name"]} for i, f in FLOWS.items()],
    }


@router.post("/approvals/decide")
def decide(body: Decision):
    who, reason = body.who.strip(), body.reason.strip()
    if not who or not (body.approve or reason):
        raise HTTPException(422, "a name is needed, and a reason to reject")
    done, refused = [], []
    with lock:
        for session, desk, job in waiting():
            no = desk.tickets[job]["no"]
            if no not in body.numbers:
                continue
            if body.approve and desk.rules.get("four_eyes") and slug(who) == slug(desk.who):
                refused.append(f"{no}: kendi talebini onaylayamazsın")
                continue
            decisions.insert(0, {"no": no, "job": desk.jobs[job]["title"], "values": desk.values(job),
                                 "approved": body.approve, "who": who, "reason": reason,
                                 "time": time.strftime("%H:%M")})
            # Same session as the chat: request and decision are next to each other in Langfuse
            with trace("dodo-approval", session, who, row(desk, job), [desk.flow]) as box:
                news = desk.approve(job, who) if body.approve else desk.reject(job, who, reason)
                box.update(output=news)
            desk.news.append(news)
            done.append(no)
        del decisions[200:]
    return {"done": done, "refused": refused}


@router.post("/approvals/samples")
def samples(body: Samples):
    """Example requests from the flow file, so the screen is not empty in a demo."""
    if body.flow not in FLOWS:
        raise HTTPException(404, "no such flow")
    for sample in FLOWS[body.flow].get("samples", []):
        desk = Desk(body.flow, sample["who"])
        job = sample["job"]
        desk.wanted, desk.status[job] = [job], "open"
        for need in desk.needs(job):
            desk.status[need] = "have" if need in sample.get("have", []) else "done"
        for field, value in sample["fields"].items():
            desk.set_field(field, value)
        desk.run(job)
        desks[f"sample-{uuid.uuid4()}"] = desk
    return {}
