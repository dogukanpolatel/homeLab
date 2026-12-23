# Platform roadmap

homeLab is a two-cluster platform for developing and operating LLM agents. This document
defines what gets built next, in which order, and what has to be true before a milestone
counts as complete.

**Objective:** run one production-style agent end to end, with controlled access, known
cost, measured quality and a tested recovery path, before adding more agents.

## Engineering principles

- **Git is the source of truth.** Changes ship through pull requests and ArgoCD.
- **Least privilege by default.** Every workload has its own identity, key and budget.
- **No release without a measurement.** Prompt, model and tool changes are compared with a baseline.
- **Failure is tested, not assumed.** Each milestone includes fault injection.
- **Autonomy is earned.** An agent gets write access only after its quality and limits are proven.

Design decisions are recorded in `docs/adr/`, experiment results in `docs/experiments/`,
and operating procedures in `docs/runbooks/`.

## Architecture and enterprise equivalents

| Concern | Implementation | Enterprise equivalent | Known gap |
|---|---|---|---|
| Kubernetes | k3s, one node per cluster | EKS, GKE, AKS, OpenShift | High availability, node autoscaling |
| Delivery | ArgoCD, ApplicationSet | ArgoCD, Flux | Separate dev / staging / prod, required reviewers |
| Secrets | Sealed Secrets | Vault, or a cloud secret manager with External Secrets | Automatic rotation, access audit |
| Private access | Tailscale | Zero-trust access (ZTNA), VPN, private endpoints | Single sign-on, device policy |
| Cross-cluster network | Tailscale | VPC peering, transit gateway, service mesh | Non-overlapping IP plan |
| LLM gateway | LiteLLM | Central AI gateway (LiteLLM, Kong, cloud API gateways) | Multi-team tenancy, chargeback |
| LLM observability | Langfuse | Langfuse, LangSmith, Datadog | Retention policy, masking of personal data |
| Metrics | Prometheus, Grafana | The same, or a managed service | SLOs, on-call rotation |
| Database | Postgres in the cluster | RDS, Cloud SQL, CloudNativePG | Point-in-time recovery, replicas |
| Object storage | SeaweedFS | S3, GCS, Azure Blob | Durability across zones |

## Milestones

| # | Milestone | Outcome | Status |
|---|---|---|---|
| 1 | Platform foundation | Recoverable platform with per-agent access control | In progress |
| 2 | Ops agent v1 | Read-only agent that diagnoses cluster failures | Planned |
| 3 | Evaluation pipeline | Reproducible quality, latency and cost baseline | Planned |
| 4 | Release lifecycle | Gated releases with rollback | Planned |
| 5 | Reliability and cost control | Defined behaviour under failure, bounded spend | Planned |
| 6 | Security hardening | Threat model backed by regression tests | Planned |
| 7 | Controlled autonomy | Agent-authored fixes with human approval | Planned |

### 1. Platform foundation

**Deliverables**

- [x] GitOps for both clusters
- [x] Private ingress over the tailnet, no NodePorts
- [x] LLM gateway with tracing to Langfuse
- [ ] Backup and restore procedure for the Sealed Secrets keys
- [ ] Node administration over the tailnet only
- [ ] LiteLLM teams with one budgeted key per agent
- [ ] Postgres on CloudNativePG with scheduled backups and pgvector
- [ ] Alerting through Alertmanager

**Engineering scope**

- Kubernetes: operators, stateful workloads, backup and restore
- Networking: host firewall, private ingress
- LLMOps: key management, budgets, model access policy
- Enterprise practice: disaster recovery with an RPO and RTO, cost showback per team

**Acceptance criteria:** a deleted database is restored from backup, and the measured
recovery time and data loss are recorded in a runbook.

### 2. Ops agent v1

Diagnoses failures ("why did this pod crash?") from the Kubernetes API and logs. Runs on
`ideapad` and reaches models only through LiteLLM.

**Deliverables**

- [ ] Agent service with typed tools, step limit and timeouts
- [ ] Dedicated ServiceAccount with a read-only Role, no access to Secrets
- [ ] Default-deny NetworkPolicy with explicit egress
- [ ] Trace for every model call and tool call, grouped by session

**Engineering scope**

- Kubernetes: RBAC, workload identity, resource limits
- Networking: service discovery, egress control, API server access
- LLMOps: prompt and tool design, trace instrumentation
- Enterprise practice: non-human identity per agent, internal SRE assistant

**Acceptance criteria:** the agent finds the root cause of an injected failure, and
`kubectl auth can-i` confirms it cannot write resources or read Secrets.

### 3. Evaluation pipeline

**Deliverables**

- [ ] Versioned dataset of about 30 failures with known root causes
- [ ] Eval runner on `oracle`, isolated from the workload it evaluates
- [ ] LLM judge validated against human labels
- [ ] Dashboard for success rate, p95 latency and cost per task

**Engineering scope**

- Kubernetes: Jobs, CronJobs
- Networking: cross-cluster traffic
- LLMOps: datasets, scoring, judge calibration
- Enterprise practice: SLOs and quality gates for AI services

**Acceptance criteria:** the same agent version can be evaluated repeatedly, and the
baseline is published together with its run-to-run variance.

### 4. Release lifecycle

**Deliverables**

- [ ] Versioned prompts, model settings and agent image
- [ ] CI job that blocks a pull request when eval results regress
- [ ] Canary release between two agent versions
- [ ] Rollback through Git

**Engineering scope**

- Kubernetes: rollout strategies, probes
- Networking: weighted traffic between versions
- LLMOps: regression evals, prompt and model versioning
- Enterprise practice: change management, audit trail

**Acceptance criteria:** CI blocks a deliberately degraded prompt, and a faulty release is
rolled back through Git with the recovery time recorded.

### 5. Reliability and cost control

**Deliverables**

- [ ] Timeouts, bounded retries and a fallback model
- [ ] Limits on steps, tokens and spend per task
- [ ] Fault injection: provider outage, added latency, agent loop, node restart, full disk
- [ ] Alerts and a runbook for each failure mode

**Engineering scope**

- Kubernetes: pod and node failure handling
- Networking: latency, connection failures, retry behaviour
- LLMOps: model routing, caching, cost per task
- Enterprise practice: incident response, blameless postmortems, error budgets, FinOps

**Acceptance criteria:** every injected fault triggers its alert and is resolved with its
runbook, and at least one has a full postmortem.

### 6. Security hardening

Read-only access, a dedicated key and a budget are in place from milestone 2. This
milestone tests those controls against an attacker.

**Deliverables**

- [ ] Threat model covering the agent, its tools and its data
- [ ] Attack suite: prompt injection through logs, data exfiltration, tool misuse
- [ ] Pod Security Standards and admission policies
- [ ] Guardrails on model input and output

**Engineering scope**

- Kubernetes: Pod Security, policy enforcement
- Networking: egress restriction, segmentation
- LLMOps: prompt injection defence, data leakage prevention
- Enterprise practice: threat modelling, red teaming, OWASP Top 10 for LLM applications

**Acceptance criteria:** every successful attack has a mitigation and a regression test in CI.

### 7. Controlled autonomy

**Deliverables**

- [ ] Agent opens pull requests with a proposed fix; a human merges them
- [ ] Repository-scoped, short-lived credentials
- [ ] Audit log linking each pull request to its trace

**Engineering scope**

- Kubernetes: changes applied by ArgoCD, never by the agent
- Networking: controlled egress to GitHub
- LLMOps: human-in-the-loop approval, evaluation of proposed changes
- Enterprise practice: separation of duties, approval workflows, AI governance

**Acceptance criteria:** a real failure is fixed by a merged agent pull request that can be
traced from alert to deployment.

## Backlog

- **GPU inference:** local embeddings and a small fallback model on vLLM, benchmarked
  against the hosted model with the milestone 3 pipeline
- **RAG service:** retrieval over platform documentation, with retrieval quality evaluated
  separately from answer quality

## Out of scope

Multi-zone availability, production-scale traffic and formal compliance. The hardware does
not support them; the gaps are listed under
[Architecture and enterprise equivalents](#architecture-and-enterprise-equivalents).
