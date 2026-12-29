"""HTTP front of the agent: POST /ask with a question, get the answer back."""
import uuid

from fastapi import FastAPI
from pydantic import BaseModel, Field

from agent import ask
from chat import router
from tracing import link, trace

app = FastAPI(title="ops-agent")
app.include_router(router)  # GET /chat: request screen for developers


class Question(BaseModel):
    question: str = Field(min_length=1, max_length=2000)


@app.get("/healthz")
def healthz():
    return {"status": "ok"}


@app.post("/ask")
def ask_agent(body: Question):
    session = str(uuid.uuid4())  # find this id under Sessions in Langfuse
    print(f"session={session} question={body.question!r}")
    with trace("ops-agent", session, "api", body.question) as box:
        answer = ask(body.question)
        box.update(output=answer)
        return {"session": session, "answer": answer, "trace": link()}
