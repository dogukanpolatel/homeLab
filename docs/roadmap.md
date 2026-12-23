# Roadmap

This homelab is a place to experiment, learn and build towards **AI Platform / AgentOps
engineering**. The goal is not to run many agents. It is to operate **one agent the way a
company would**: secure, measured, affordable, and recoverable when it breaks.

Three skills grow in every step: **Kubernetes**, **networking** and **LLMOps**.

## How each step works

```
Hypothesis -> Build -> Break it on purpose -> Measure -> Fix -> Write it down
```

A step is done when its "Done when" line is true, not when the software is installed.
Each experiment leaves a short note in `docs/experiments/`: what I expected, what
happened, what I changed.

## What the homelab stands for

| Concern | Here | In a company | What is missing here |
|---|---|---|---|
| Kubernetes | k3s, one node per cluster | EKS, GKE, AKS, OpenShift | High availability, node autoscaling |
| Delivery | ArgoCD, ApplicationSet | ArgoCD or Flux | Separate dev / staging / prod, required reviewers |
| Secrets | Sealed Secrets | Vault, or a cloud secret manager with External Secrets | Automatic rotation, access audit |
| Private access | Tailscale | Zero-trust access (ZTNA), VPN, private endpoints | Single sign-on, device policy |
| Cluster to cluster | Tailscale | VPC peering, transit gateway, service mesh | Network team, non-overlapping IP plan |
| LLM gateway | LiteLLM | A central AI gateway (LiteLLM, Kong, cloud API gateways) | Several teams sharing it, chargeback |
| LLM traces | Langfuse | Langfuse, LangSmith, Datadog and similar | Data retention rules, masking of personal data |
| Metrics | Prometheus, Grafana | The same, or a managed service | On-call rotation, SLOs agreed with users |
| Database | Postgres in the cluster | RDS, Cloud SQL, or an operator such as CloudNativePG | Point-in-time recovery, replicas |
| Object storage | SeaweedFS | S3, GCS, Azure Blob | Durability across zones |

## Steps

### 1. Foundation

- [x] GitOps for both clusters
- [x] Private access over the tailnet, no NodePorts
- [x] LLM gateway with traces in Langfuse
- [ ] Restore test for the Sealed Secrets keys
- [ ] Admin access to nodes over the tailnet only
- [ ] LiteLLM teams and one budgeted key per agent
- [ ] Postgres with backups (CloudNativePG, pgvector)
- [ ] Alerts (Alertmanager)

| | |
|---|---|
| Kubernetes | StatefulSets, volumes, operators, backup and restore |
| Networking | Firewalls, ports, who can reach what |
| LLMOps | Virtual keys, budgets, model access |
| In a company | Disaster recovery with an agreed RPO/RTO; showback or chargeback per team |

**Done when** a deleted database is restored from backup and the time it took is written down.

### 2. Agent v1: read-only Ops agent

Answers questions such as "why did this pod crash?" using the Kubernetes API and logs.
Runs on `ideapad`, calls models only through LiteLLM, cannot change anything.

| | |
|---|---|
| Kubernetes | ServiceAccount, RBAC, resource limits |
| Networking | Services, DNS, the path from a pod to the API server |
| LLMOps | Prompt and tool design, a trace for every step |
| In a company | Least privilege and a separate identity per agent; an internal SRE assistant |

**Done when** it explains a real failure, and `kubectl auth can-i` proves it cannot write or read Secrets.

### 3. Measurement

A set of about 30 known failures with known causes. Evals run on `oracle`, away from the
workload they judge.

| | |
|---|---|
| Kubernetes | Jobs, CronJobs |
| Networking | Cross-cluster traffic |
| LLMOps | Test sets, LLM-as-judge, checking the judge against human labels |
| In a company | A quality gate and an SLO for the agent: success rate, latency, cost per task |

**Done when** there is a baseline: success rate, p95 latency and cost per task.

### 4. Lifecycle

| | |
|---|---|
| Kubernetes | Rollouts, rollbacks, probes |
| Networking | Splitting traffic between two versions |
| LLMOps | Versioned prompts and models, evals in CI |
| In a company | Change management: review, canary release, audit trail, rollback |

**Done when** a deliberately worse prompt is stopped by CI, and a bad release is rolled back through Git.

### 5. Reliability and cost

Experiments: provider down, slow provider, agent stuck in a loop, node restart, full disk.

| | |
|---|---|
| Kubernetes | Pod and node failure, alerts |
| Networking | Timeouts, retries, added latency, broken connections |
| LLMOps | Fallback model, caching, step limits, cheap vs expensive model |
| In a company | Incident response, blameless postmortems, FinOps, error budgets |

**Done when** each failure raises an alert, has a runbook, and one has a full postmortem.

### 6. Security

Basic protection (read-only access, own key, budget) exists from step 2. This step attacks it.
Experiment: put instructions in a pod's log and see whether the agent follows them.

| | |
|---|---|
| Kubernetes | Pod Security Standards, admission policies |
| Networking | NetworkPolicy, restricted egress |
| LLMOps | Prompt injection, guardrails, data leakage |
| In a company | Threat modelling, red teaming, OWASP Top 10 for LLM applications |

**Done when** there is a threat model, and every attack that worked has a fix and a regression test.

### 7. More autonomy

The agent proposes a fix as a pull request. A human merges it.

| | |
|---|---|
| Kubernetes | Narrow, auditable write permissions |
| Networking | Controlled egress to GitHub only |
| LLMOps | Human approval, audit log |
| In a company | Separation of duties, approval workflows, AI governance |

**Done when** a real problem is fixed by a merged agent PR, and the trace shows how it got there.

### Later

- GPU: local embeddings and a small fallback model (vLLM), compared with the hosted model using step 3
- RAG over the docs in this repo, with retrieval measured separately from the answers

## What a homelab cannot teach

Real users, large traffic, working across teams, compliance audits. Those have to come
from work and open source contributions. The parts here that last longer than any tool are
Linux, networking, distributed systems, security, databases, debugging and measuring.
