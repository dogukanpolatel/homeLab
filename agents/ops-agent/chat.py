"""Chat screen for developer requests.

The model turns a free sentence into data (which job, which values). It cannot run
or approve anything: flows.yaml decides the steps, a button press runs them.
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

from desk import BUNDLES, FIELDS, JOBS, Desk, clean, label, lower, slug

MODEL = "deepseek-flash"
llm = None
if "LITELLM_URL" in os.environ:
    llm = OpenAI(base_url=os.environ["LITELLM_URL"] + "/v1", api_key=os.environ["OPS_KEY"],
                 timeout=30, max_retries=0)

router = APIRouter()
desks = {}  # session id -> Desk. In memory: a restart clears the conversations.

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
  You cannot run or approve anything, and never say that you did.""" % (
    "\n".join(f"  {i}: {x['title']}" for i, x in {**BUNDLES, **JOBS}.items()),
    "\n".join(f"  {i}: {x['ask']}" + (f" one of {list(x['choices'])}" if "choices" in x else "")
              for i, x in FIELDS.items()),
)


# --- Understanding a message ---

def understand(text, question, session):
    """Ask the model. Key words are the fallback when it is missing or fails."""
    if llm:
        try:
            reply = llm.chat.completions.create(
                model=MODEL,
                messages=[
                    {"role": "system", "content": PROMPT},
                    {"role": "user", "content": f"Current question: {question}\nMessage: {text}"},
                ],
                extra_body={"metadata": {"trace_name": "request-chat", "session_id": session,
                                         "trace_user_id": "ops-agent"}},
            ).choices[0].message.content
            return json.loads(re.search(r"\{.*\}", reply, re.S).group())
        except Exception as e:
            print(f"  [chat] model failed, using key words: {type(e).__name__}: {str(e)[:200]}")
    return by_key_words(text)


def by_key_words(text):
    text = lower(text)
    if any(w in text for w in ("neden", "niye", "çalışmıyor", "crash")):
        return {"problem": True}
    for names in (BUNDLES, JOBS):
        if found := [i for i, x in names.items() if any(w in text for w in x["words"])]:
            return {"jobs": found}
    return {}


def in_message(field, value, text):
    """Keep only what the user really wrote: the model must not fill in a value itself."""
    if "choices" in FIELDS[field]:
        return True
    return all(slug(part) in slug(text) for part in str(value).split(","))


# --- One turn ---

def talk(desk, session, text):
    step = desk.step()
    said = lower(text).strip(" .!")
    if step:
        for answer, words in SHORT.items():
            if said in words:
                return act(desk, answer)
        # A plain value for the asked field needs no model
        if step[0] == "field" and " " not in text.strip() and clean(step[2], text):
            return [desk.set_field(step[2], text)]

    heard = understand(text, question(desk)["text"], session)
    if heard.get("problem"):
        return [diagnose(text, session)]
    lines = []
    for field, value in (heard.get("fields") or {}).items():
        if field in FIELDS and value and in_message(field, value, text):
            lines.append(desk.set_field(field, value))
    jobs = [j for j in heard.get("jobs") or [] if j in JOBS or j in BUNDLES]
    before = desk.plan()
    for job in jobs:
        if desk.status.get(job) in ("done", "waiting"):
            lines.append(f"{JOBS[job]['title']} bu sohbette işlendi. Başka bir servis için yeni sohbet aç.")
        desk.want(job)
    if desk.plan() != before:
        lines.append(overview(desk))
    elif not lines and heard.get("answer") in ("yes", "no", "have", "skip") and step:
        # The model may read an answer, but "run it" needs the button or a plain "evet"
        if step[0] == "confirm" and heard["answer"] == "yes":
            return ["Başlamam için butona bas ya da sadece “evet” yaz."]
        return act(desk, heard["answer"])
    if heard.get("reply"):
        lines.append(str(heard["reply"]))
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


def diagnose(text, session):
    """The ops agent: looks at the real cluster, read-only."""
    try:
        from agent import ask
        return "🔎 Ops agent cluster'a baktı:\n\n" + ask(text, session)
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
            return {"text": "Şu an senden bir şey beklemiyorum, DevOps onayını bekliyorum.", "buttons": []}
        if "done" in desk.status.values():
            return {"text": "Hepsi bitti. Çalışmayan bir pod olursa buraya yaz, ops agent bakar.", "buttons": []}
        return {"text": "Ne lazım? Kendi cümlenle yazabilirsin. Çalışmayan bir pod'u da sorabilirsin.",
                "buttons": []}

    kind, job, field = step
    title = JOBS[job]["title"]
    if kind == "ask":
        if parent := desk.needed_by(job):
            why = desk.needs(parent)[job]
            return {"text": f"**{title}** hazır mı? {why}.",
                    "buttons": [button("Zaten var", "have"), button("Yok, tanımla", "open")]}
        return {"text": f"**{title}** ister misin?",
                "buttons": [button("Evet, isterim", "open"), button("İhtiyacım yok", "skip")]}
    if kind == "field":
        rule = FIELDS[field]
        if "choices" in rule:
            return {"text": rule["ask"], "buttons": [button(v, text=v) for v in rule["choices"].values()]}
        return {"text": f"{rule['ask']} (örnek: {rule['example']})", "buttons": []}

    values = ", ".join(label(f, desk.fields[f]) for f in JOBS[job].get("fields", []))
    note = "\nBu iş DevOps onayı istiyor, onaya göndereceğim." if desk.needs_approval(job) else ""
    return {"text": f"**{title}** için her şey tamam: {values}.{note}\nBaşlayayım mı?",
            "buttons": [button("Onaya gönder" if note else "Yap", "yes"), button("İhtiyacım yok", "skip")]}


def screen(desk, lines):
    ask = question(desk)
    step = desk.step()
    text = "\n\n".join([x for x in lines if x] + [ask["text"]])
    return {
        "reply": text,
        "buttons": ask["buttons"],
        "plan": [{"job": j, "title": JOBS[j]["title"], "status": desk.status.get(j, "ask"),
                  "now": bool(step and step[1] == j), "result": desk.result.get(j, ""),
                  "values": [label(f, desk.fields[f]) for f in JOBS[j].get("fields", []) if f in desk.fields]}
                 for j in desk.plan()],
        "log": desk.log,
    }


# --- HTTP ---

class Message(BaseModel):
    session: str = Field(min_length=8, max_length=64)
    text: str = Field("", max_length=2000)
    action: str = Field("", pattern="^(|yes|have|open|skip)$")


class Approval(BaseModel):
    session: str
    job: str


@router.get("/chat")
def page():
    return FileResponse(Path(__file__).with_name("chat.html"))


@router.post("/chat")
def chat(body: Message):
    if body.session not in desks and len(desks) >= 500:
        desks.pop(next(iter(desks)))  # drop the oldest
    desk = desks.setdefault(body.session, Desk())
    if body.action:
        lines = act(desk, body.action)
    elif body.text.strip():
        lines = talk(desk, body.session, body.text)
    else:
        lines = []
    return screen(desk, lines)


@router.post("/chat/approve")
def approve(body: Approval):
    """DEMO: open to everyone. In production only DevOps may call this, behind a login."""
    desk = desks.get(body.session)
    line = desk and desk.approve(body.job)
    if not line:
        raise HTTPException(404, "nothing to approve")
    return screen(desk, ["DevOps onayladı.", line])


app = FastAPI(title="request-chat")  # for running the chat alone on a laptop
app.include_router(router)
