"""Chat screen for requests: a new agent, a key, an address...

The model turns a free sentence into data (which job, which values). It cannot run
or approve anything: flows/*.yaml decides the steps, a button press runs them.
Without a model the buttons and key words still work:  uvicorn chat:app
"""
import json
import os
import re
from pathlib import Path

from fastapi import APIRouter, FastAPI, HTTPException
from fastapi.responses import FileResponse
from openai import OpenAI
from pydantic import BaseModel, Field

import approvals
from desk import FLOWS, Desk, desks, lower, slug
from tracing import for_litellm, link, note, trace

MODEL = "deepseek-flash"
llm = None
if "LITELLM_URL" in os.environ:
    llm = OpenAI(base_url=os.environ["LITELLM_URL"] + "/v1", api_key=os.environ["OPS_KEY"],
                 timeout=30, max_retries=0)

router = APIRouter()
router.include_router(approvals.router)

SHORT = {
    "yes": ["evet", "olur", "tamam", "onayla", "onaylıyorum", "isterim"],
    "open": ["yap", "aç", "tanımla", "başla"],
    "no": ["hayır", "yok", "yapmadım", "henüz yok"],
    "have": ["var", "zaten var", "yaptım", "hazır", "mevcut"],
    "skip": ["ihtiyacım yok", "ihtiyaç yok", "gerek yok", "istemiyorum", "lazım değil", "geç"],
}

PROMPT = """You read messages in a DevOps request chat. Turn the user's message into JSON. Return only the JSON:
{"jobs": [], "fields": {}, "answer": null, "problem": false, "reply": ""}

jobs: ids of what the user newly asks for. Empty when they only answer the question. Ids:
%s
fields: only values the user wrote in this message. Never invent one. Ids:
%s
answer: the user's answer to the current question: "yes", "no", "have" (it exists already),
  "skip" (they do not need it), or null.
problem: true when something that runs is broken and they want to know why (a pod, an error).
reply: only when they ask a general question: a short answer in Turkish, two sentences at most.
  You cannot run or approve anything, and never say that you did."""


def prompt(desk):
    jobs = "\n".join(f"  {i}: {x['title']}" for i, x in {**desk.bundles, **desk.jobs}.items())
    fields = "\n".join(f"  {i}: {x['ask']}" + (f" one of {list(x['choices'])}" if "choices" in x else "")
                       for i, x in desk.all_fields.items())
    return PROMPT % (jobs, fields)


# --- Understanding a message ---

def understand(desk, text):
    """Ask the model. Key words are the fallback when it is missing, fails or finds nothing."""
    if llm:
        try:
            reply = llm.chat.completions.create(
                model=MODEL,
                messages=[
                    {"role": "system", "content": prompt(desk)},
                    {"role": "user", "content": f"Current question: {question(desk)['text']}\nMessage: {text}"},
                ],
                **for_litellm("understand"),
            ).choices[0].message.content
            heard = tidy(json.loads(re.search(r"\{.*\}", reply, re.S).group()))
            if any(heard.values()):
                return heard
        except Exception as e:
            print(f"  [chat] model failed, using key words: {type(e).__name__}: {str(e)[:200]}")
            note("model failed", level="WARNING", status_message=f"{type(e).__name__}: {str(e)[:200]}")
    return by_key_words(desk, text)


def tidy(heard):
    """The model may write 5 for "5", or one word for a list. Bring it into the shape we expect."""
    jobs, fields = heard.get("jobs"), heard.get("fields")
    jobs = [jobs] if isinstance(jobs, str) else jobs if isinstance(jobs, list) else []
    fields = fields if isinstance(fields, dict) else {}
    return {
        "jobs": [j for j in jobs if isinstance(j, str)],
        "fields": {f: str(v) for f, v in fields.items() if isinstance(v, (str, int, float))},
        "answer": heard["answer"] if isinstance(heard.get("answer"), str) else None,
        "problem": heard.get("problem") is True,
        "reply": heard["reply"] if isinstance(heard.get("reply"), str) else "",
    }


def by_key_words(desk, text):
    text = lower(text)
    if any(w in text for w in ("neden", "niye", "çalışmıyor", "crash")):
        return {"problem": True}
    for names in (desk.bundles, desk.jobs):
        if found := [i for i, x in names.items()
                     if any(all(part in text for part in w.split()) for w in x["words"])]:
            return {"jobs": found}
    return {}


def in_message(desk, field, value, text):
    """Keep only what the user really wrote: the model must not fill in a value itself."""
    step = desk.step()
    if "choices" in desk.all_fields[field]:
        asked = step and step[2] == field  # "sadece ben" can answer the open question
        return asked or slug(value) in slug(text) or slug(desk.label(field, value)) in slug(text)
    return all(slug(part) in slug(text) for part in str(value).split(","))


# --- One turn ---

def talk(desk, text):
    step = desk.step()
    said = lower(text).strip(" .!")
    if step:
        for answer, words in SHORT.items():
            if said in words:
                return act(desk, answer)
        # A plain value or one of the choices needs no model
        plain = step[0] == "field" and (" " not in text.strip() or "choices" in desk.all_fields[step[2]])
        if plain and desk.clean(step[2], text):
            return [desk.set_field(step[2], text)]

    # The buttons on the first screen are known sentences
    heard = by_key_words(desk, text) if text in desk.rules["start"] else understand(desk, text)
    if heard.get("problem"):
        return [diagnose(text)]
    lines = []
    for field, value in (heard.get("fields") or {}).items():
        if field in desk.all_fields and value and in_message(desk, field, value, text):
            lines.append(desk.set_field(field, value))
    jobs = [j for j in heard.get("jobs") or [] if j in desk.jobs or j in desk.bundles]
    before = desk.plan()
    for job in jobs:
        if desk.status.get(job) in ("done", "waiting"):
            lines.append(f"{desk.jobs[job]['title']} bu sohbette işlendi. Başka biri için yeni sohbet aç.")
        desk.want(job)
    if desk.plan() != before:
        lines.append(overview(desk))
    elif not lines and heard.get("answer") in ("yes", "no", "have", "skip") and step:
        # The model may read an answer, but "run it" needs the button or a plain "evet"
        if step[0] == "confirm" and heard["answer"] == "yes":
            return ["Başlamam için butona bas ya da sadece “evet” yaz."]
        return act(desk, heard["answer"])
    if heard.get("reply"):
        lines.append(heard["reply"])
    if not lines and step and step[0] == "field":
        lines.append(desk.set_field(step[2], text))
    return lines or ["Tam anlayamadım, başka türlü yazar mısın?"]


def act(desk, answer):
    """A button, or a short answer like "evet"."""
    step = desk.step()
    if not step:
        return []
    kind, job, _ = step
    if answer == "skip":
        return [desk.skip(job)]
    if kind == "ask":
        required = desk.needed_by(job)
        if answer == "have" or (answer == "yes" and required):  # "Hazır mı?" - "Evet"
            return [desk.have(job)]
        if answer == "open" or required or answer == "yes":
            return [desk.open(job)]
        return [desk.skip(job)]
    if kind == "confirm":
        return [desk.run(job)] if answer in ("yes", "open") else ["Neyi değiştireyim? Yeni değeri yazman yeterli."]
    if answer == "have":
        return [desk.have(job)]
    return ["Bunu bilmem lazım."]


def diagnose(text):
    """The ops agent: looks at the real cluster, read-only."""
    try:
        from agent import ask
        return "🔎 Ops agent cluster'a baktı:\n\n" + ask(text)
    except Exception as e:
        print(f"  [chat] ops agent failed: {type(e).__name__}: {str(e)[:200]}")
        return "Ops agent'a şu an ulaşamıyorum, cluster'a bakamadım."


# --- What the screen shows ---

def overview(desk):
    count = len(desk.plan())
    return f"Bunun için {count} adım var, sırasını ben takip edeceğim." if count > 1 else None


def button(label, action=None, text=None):
    return {"label": label, "action": action, "text": text}


def question(desk):
    step = desk.step()
    if not step:
        if "waiting" in desk.status.values():
            return {"text": "Şu an senden bir şey beklemiyorum, onay gelince buraya yazacağım.", "buttons": []}
        if "done" in desk.status.values():
            return {"text": "Hepsi bitti. Çalışmayan bir pod olursa buraya yaz, ops agent bakar.", "buttons": []}
        return {"text": "Selam, ben Dodo. Ne lazım? Kendi cümlenle yazabilirsin, çalışmayan bir pod'u da sorabilirsin.",
                "buttons": []}

    kind, job, field = step
    title = desk.jobs[job]["title"]
    if kind == "ask":
        if parent := desk.needed_by(job):
            why = desk.needs(parent)[job]
            return {"text": f"**{title}** hazır mı? {why}.",
                    "buttons": [button("Zaten var", "have"), button("Yok, tanımla", "open")]}
        return {"text": f"**{title}** ister misin?",
                "buttons": [button("Evet, isterim", "open"), button("İhtiyacım yok", "skip")]}
    if kind == "field":
        rule = desk.all_fields[field]
        if "choices" in rule:
            return {"text": rule["ask"], "buttons": [button(v, text=v) for v in rule["choices"].values()]}
        return {"text": f"{rule['ask']} (örnek: {rule['example']})", "buttons": []}

    note = "\nBu iş onay ekranına düşecek." if desk.needs_approval(job) else ""
    return {"text": f"**{title}** için her şey tamam: {desk.values(job)}.{note}\nBaşlayayım mı?",
            "buttons": [button("Onaya gönder" if note else "Yap", "yes"), button("İhtiyacım yok", "skip")]}


def screen(desk, lines):
    ask = question(desk)
    step = desk.step()
    lines, desk.news = desk.news + lines, []
    text = "\n\n".join([x for x in lines if x] + [ask["text"]])
    return {
        "title": desk.rules["title"],
        "flows": [{"id": i, "name": f["name"]} for i, f in FLOWS.items()],
        "start": desk.rules["start"],
        "reply": text,
        "buttons": ask["buttons"],
        "plan": [{"job": j, "title": desk.jobs[j]["title"], "status": desk.status.get(j, "ask"),
                  "now": bool(step and step[1] == j), "result": desk.result.get(j, ""),
                  "ticket": desk.tickets.get(j, {}).get("no", "")}
                 for j in desk.plan()],
        "log": desk.log,
    }


# --- HTTP ---

class Message(BaseModel):
    session: str = Field(min_length=8, max_length=64)
    flow: str = "homelab"  # which rules; read only when the conversation starts
    id: str = Field("", max_length=64)  # the same id again: the answer got lost on the way
    text: str = Field("", max_length=2000)
    action: str = Field("", pattern="^(|yes|have|open|skip)$")


@router.get("/chat")
def page():
    return FileResponse(Path(__file__).with_name("chat.html"))


@router.post("/chat")
def chat(body: Message):
    if body.flow not in FLOWS:
        raise HTTPException(404, "no such flow")
    if body.session not in desks and len(desks) >= 500:
        idle = (i for i, d in desks.items() if "waiting" not in d.status.values())
        desks.pop(next(idle, next(iter(desks))))  # drop the oldest, one without a request if possible
    desk = desks.setdefault(body.session, Desk(body.flow))
    with desk.lock:
        if not body.id or desk.answered[0] != body.id:
            desk.answered = body.id, answer(desk, body)
        return desk.answered[1]


def answer(desk, body):
    if not body.action and not body.text.strip():  # the page was opened, nothing was said
        return screen(desk, [])

    asked, written = question(desk), len(desk.log)
    said = body.text or next((b["label"] for b in asked["buttons"] if b["action"] == body.action), body.action)
    with trace("dodo", body.session, {"question": asked["text"], "user": said}, [desk.flow]) as box:
        lines = act(desk, body.action) if body.action else talk(desk, body.text)
        for entry in desk.log[written:]:  # what the rules did
            note(entry["job"], output=entry["text"])
        shown = screen(desk, lines)
        box.update(output=shown["reply"])
        return {**shown, "trace": link()}


@router.get("/chat/news/{session}")
def news(session: str, id: str = ""):
    """The screen asks this every few seconds while a request waits for approval."""
    desk = desks.get(session)
    if not desk:
        return {}
    with desk.lock:
        if id and desk.answered[0] == id:
            return desk.answered[1]
        if not desk.news:
            return {}
        desk.answered = id, screen(desk, [])
        return desk.answered[1]


app = FastAPI(title="request-chat")  # for running the chat alone on a laptop
app.include_router(router)
