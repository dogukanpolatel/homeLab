import json
import os
import sys
import uuid

from kubernetes import client, config
from openai import OpenAI

from tracing import for_litellm, langfuse, step, trace

MODEL = "deepseek-flash"
MAX_STEPS = 8

SYSTEM = """You are a read-only Kubernetes Ops agent.
Find the root cause using the tools. Never guess: every claim needs evidence from a tool.
If the evidence is not enough, say what is missing.
Answer in the user's language: cause, evidence, suggested fix."""

llm = OpenAI(
    base_url=os.environ["LITELLM_URL"] + "/v1",
    api_key=os.environ["OPS_KEY"],
    timeout=60,
)

conf = client.Configuration()
if "K8S_HOST" in os.environ:  # on a laptop, through an SSH tunnel
    conf.host = os.environ["K8S_HOST"]
    conf.ssl_ca_cert = os.environ["K8S_CA"]
    conf.api_key = {"authorization": "Bearer " + os.environ["K8S_TOKEN"]}
else:  # in a pod: Kubernetes mounts the ServiceAccount's token and CA
    config.load_incluster_config(client_configuration=conf)
k8s = client.CoreV1Api(client.ApiClient(conf))


# --- Tools: plain functions that return text ---

def list_pods(namespace):
    lines = []
    for p in k8s.list_namespaced_pod(namespace).items:
        lines.append(f"{p.metadata.name} phase={p.status.phase}")
        for c in p.status.container_statuses or []:  # empty until the pod gets a node
            now = c.state.waiting or c.state.terminated
            last = c.last_state.terminated
            lines.append(
                f"  container={c.name} ready={c.ready} "
                f"restarts={c.restart_count} state={now.reason if now else 'Running'} "
                f"last_exit={f'{last.reason} code={last.exit_code}' if last else 'none'}"
            )
    if not lines:
        # The API returns an empty list for a missing namespace too. This call fails if so.
        k8s.read_namespace(namespace)
        return f"namespace {namespace} exists but has no pods"
    return "\n".join(lines)


def get_events(namespace, name):
    events = k8s.list_namespaced_event(
        namespace, field_selector=f"involvedObject.name={name}"
    ).items
    return "\n".join(f"{e.type} {e.reason}: {e.message}" for e in events) or "no events"


def get_logs(namespace, name):
    parts = []
    for c in k8s.read_namespaced_pod(name, namespace).status.container_statuses or []:
        runs = []
        if c.state.running or c.state.terminated:
            runs.append(("current run", False))
        if c.last_state.terminated:  # it restarted: the reason is in the run before
            runs.append(("previous run", True))
        for label, previous in runs:
            text = k8s.read_namespaced_pod_log(
                name, namespace, container=c.name, previous=previous, tail_lines=100
            )
            parts.append(f"--- {c.name}, {label} ---\n{(text or 'empty')[-2500:]}")
    return "\n".join(parts) or "no logs: no container has started yet"


FUNCTIONS = {"list_pods": list_pods, "get_events": get_events, "get_logs": get_logs}


# --- What the model sees: name, purpose and arguments of each tool ---

def tool(name, description, *args):
    return {
        "type": "function",
        "function": {
            "name": name,
            "description": description,
            "parameters": {
                "type": "object",
                "properties": {a: {"type": "string"} for a in args},
                "required": list(args),
            },
        },
    }


TOOLS = [
    tool("list_pods", "Status, restarts and last exit of every pod in a namespace", "namespace"),
    tool("get_events", "Kubernetes events of one pod", "namespace", "name"),
    tool("get_logs", "Last log lines of one pod, including the run before a crash. "
         "Use it when a container exits with an error", "namespace", "name"),
]


def run_tool(call):
    with step(call.function.name, as_type="tool", input=call.function.arguments) as box:
        try:
            args = json.loads(call.function.arguments)
            result = FUNCTIONS[call.function.name](**args)
        except Exception as e:  # the model sees the error and can try something else
            result = f"ERROR {type(e).__name__}: {str(e)[:300]}"
            box.update(level="ERROR", status_message=result)
        result = result[-6000:]
        box.update(output=result)
    print(f"  [tool] {call.function.name}({call.function.arguments}) -> {len(result)} chars")
    return result


# --- The agent loop ---

def ask(question):
    with step("ops-agent", as_type="agent", input=question) as box:
        answer = loop(question)
        box.update(output=answer)
    return answer


def loop(question):
    messages = [
        {"role": "system", "content": SYSTEM},
        {"role": "user", "content": question},
    ]
    for number in range(1, MAX_STEPS + 1):
        reply = llm.chat.completions.create(
            model=MODEL,
            messages=messages,
            tools=TOOLS,
            **for_litellm(f"think {number}"),
        ).choices[0].message

        # Send the whole message back: DeepSeek rejects it without its reasoning_content.
        messages.append(reply.model_dump(exclude_none=True))

        if not reply.tool_calls:
            return reply.content
        for call in reply.tool_calls:
            messages.append(
                {"role": "tool", "tool_call_id": call.id, "content": run_tool(call)}
            )
    return f"Stopped: no answer after {MAX_STEPS} steps."


if __name__ == "__main__":
    with trace("ops-agent", str(uuid.uuid4()), "laptop", sys.argv[1]):
        print(ask(sys.argv[1]))
    langfuse.flush()  # send the trace before the program ends
