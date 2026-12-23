# homeLab

GitOps repo for a two-cluster homelab, managed by ArgoCD running on `ideapad`.

| Cluster | Hardware | Role |
|---|---|---|
| `ideapad` | x86, 16 GB, GTX 1650 Ti (4 GB) | Workloads: LiteLLM, agents, GPU |
| `oracle` | arm64, 2 vCPU, 12 GB | Ops: traces and evals (Langfuse), kept apart from the workloads they observe |

Clusters reach each other over Tailscale.

Where this is going, and what each part corresponds to in a company: [docs/roadmap.md](docs/roadmap.md).

## Layout

```
bootstrap/                          Done by hand once
  root.yaml                           The only Application applied by hand
  argocd-values.yaml                  Helm values for ArgoCD itself
clusters/
  appset.yaml                         Turns every app folder into an Application
  <cluster>/
    argocd-cluster.yaml               Registers the cluster with ArgoCD (name = folder name)
    platform/<app>/                   Cluster services: sealed-secrets, monitoring, ...
    apps/<app>/                       What we actually run: litellm, agents, ...
```

**What runs on a cluster is exactly what is in its folder.** `ls clusters/oracle/*/` is the answer.

## Adding an app

1. Create `clusters/<cluster>/<group>/<app>/` with a `kustomization.yaml`.
2. Push. The ApplicationSet creates the Application `<app>-<cluster>`.

Each app folder says everything about itself:

```yaml
# kustomization.yaml
namespace: my-app
resources:
  - namespace.yaml
  - deployment.yaml
helmCharts:                     # optional: a Helm chart
  - name: some-chart
    repo: https://example.github.io/charts
    version: 1.2.3
    releaseName: my-app         # never change once deployed
    namespace: my-app
    kubeVersion: v1.36.5
    valuesFile: values.yaml
```

- Prefix a folder with `_` to disable it (e.g. `clusters/ideapad/apps/_vllm`).
- Deleting a folder removes the Application but not the running resources.

## Access

Nothing is exposed with NodePorts. Services are reached over the tailnet only,
through Ingresses with `ingressClassName: tailscale`
(one operator per cluster, in `clusters/<cluster>/platform/tailscale`):

| Service | URL | Ingress |
|---|---|---|
| ArgoCD | `https://argocd.<tailnet>.ts.net` | `clusters/ideapad/platform/argocd/ingress.yaml` |
| Grafana | `https://grafana.<tailnet>.ts.net` | `clusters/ideapad/platform/monitoring/ingress.yaml` |
| LiteLLM | `https://litellm.<tailnet>.ts.net` | `clusters/ideapad/apps/litellm/ingress.yaml` |
| Langfuse | `https://langfuse.<tailnet>.ts.net` | `clusters/oracle/apps/langfuse/ingress.yaml` |

To expose a new service, add an Ingress like these next to the app.

## Secrets

Only SealedSecrets (`*.sealed.yaml`) are committed. Seal with the public cert of the
cluster the Secret will live on:

```bash
kubeseal --cert clusters/<cluster>/platform/sealed-secrets/sealing.crt --format yaml \
  < secret.yaml > x.sealed.yaml
```

## Not in Git

- k3s on both nodes; NVIDIA driver, toolkit and `nvidia` RuntimeClass on `ideapad`
- ArgoCD: `helm install` with `bootstrap/argocd-values.yaml`, then `kubectl apply -f bootstrap/root.yaml`
- Tailscale: `tagOwners` for `tag:k8s-operator` and `tag:k8s`, one OAuth client per cluster, HTTPS certificates
- `argocd-manager` ServiceAccount + ClusterRoleBinding on `oracle`
- `grafana-admin` Secret (not sealed yet)
- Sealed Secrets private keys (backed up in a password manager)
