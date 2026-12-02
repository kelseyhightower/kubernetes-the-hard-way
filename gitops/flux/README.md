# Flux on the AWS lab

Flux polls the public house-price-predictor repository over HTTPS and installs
the `house-price` Helm release in the `house-price` namespace. GitHub Actions
publishes the API image and updates the lab values in Git. Flux uses a
namespace-scoped service account to manage the release.

## Run with Meshwork

The [Meshwork graph](../../meshwork/flux/graph.flux-lab.meshwork.yaml) runs preflight
checks, verifies DNS and HTTPS from both workers, installs the controllers,
pauses Argo CD when migrating, reconciles the release, tests a real prediction,
and then retires the old Application. The executable uses the same graph and
step code in both modes.

Install the standalone CLI with Go 1.23 or newer. The workflow also requires
Python 3.10 or newer.

```bash
go install github.com/cakesmith/meshwork/cmd/meshwork@bf3a03ca92f8c62311624193420a02a215180010
export PATH="$(go env GOPATH)/bin:$PATH"
```

Run the complete simulated suite or select a scenario to see its exact
command sequence. The simulations run Meshwork locally, with fixture
responses in place of Kubernetes, Helm, Flux, Git, and SSH commands.

```bash
meshwork/flux-workflow test
meshwork/flux-workflow scenarios
meshwork/flux-workflow scenario prediction-fails
meshwork/flux-workflow test prediction-fails --trace
```

Use `scenarios` for one-line summaries and `scenario NAME` for the simulated
inputs, passing criteria, expected command order, and any expected failure.
Both commands work without Meshwork installed.

The [scenario fixtures](../../meshwork/flux/scenarios.py) define command responses,
execution order, and the expected stopping point. Add a case there to
exercise a new cluster state or failure. A passing failure scenario confirms
that the workflow stops issuing commands at the expected step. The suite
exercises orchestration. Live service behavior is verified during deployment.

For a live run, install `kubectl` and the Flux CLI from the manual steps below,
start `make kube-tunnel` in another terminal, and run one of these commands.
Add `--configure-dns` when the lab still needs CoreDNS or worker DNS setup.
This option also requires Helm and the worker SSH aliases.

```bash
# Fresh deployment with DNS already configured
meshwork/flux-workflow apply

# Fresh deployment that needs CoreDNS and worker DNS configured
meshwork/flux-workflow apply --configure-dns

# Existing Argo CD deployment after reviewing the migration prerequisites
meshwork/flux-workflow apply --migrate
```

Before using `--migrate`, pause promotions, disable older CI jobs that deploy
directly, and compare the chart on `main` with the running workload as described
in [the migration steps](#migrate-from-argo-cd). The workflow verifies the Git
revision, waits for Argo CD to finish any active sync, and runs a prediction
from the Streamlit pod through its configured API URL. It then removes the
old Application without cascading and deletes its project if no other
Applications use it and no ApplicationSets exist. Handle cluster-wide Argo CD
uninstallation separately using the steps below.

### Recover from a failed run

A failure prints the stage, the last attempted command step, and what to
check before retrying. Use the printed retry command after fixing the issue.
It preserves `--configure-dns` and `--migrate` when applicable. Recovery starts
at preflight and rereads the lab state before repeating the necessary commands.
Changes that Kubernetes already accepted persist.

Once a migration has identified the Argo CD Application, the retry command
includes `--expect-argo-uid`. Preflight refuses to proceed if the Application
is missing or has been replaced. A retry can continue with Argo CD already
paused or with the old Application's finalizers already cleared. Once handoff
has checked the Git revision, the retry also requires that same commit.
Keep promotions paused during the retry. If rolling back, follow the
procedure below before re-enabling Argo CD.

If deletion is still pending, wait and inspect the Application before retrying.
If the original Application is gone, verify Flux with `make flux-status`.
Review any leftover AppProject separately. Remove it only after checking for
other Applications that reference it and for existing ApplicationSets.

The recovery scenarios run both attempts through Meshwork with simulated
responses. For example:

```bash
meshwork/flux-workflow scenario resume-delete-conflict
meshwork/flux-workflow test resume-delete-conflict --trace
```

## Install Flux

1. Run `make kube-tunnel` in a separate terminal. The API serving certificate
   must cover the Kubernetes Service IP (`10.0.0.1` in this lab). If cluster DNS
   needs to be set up, run the CoreDNS and worker configuration scripts.

   ```bash
   export KUBECONFIG="$HOME/.kube/kthw-aws.yaml"
   gitops/flux/scripts/install-core-dns.sh
   gitops/flux/scripts/configure-worker-dns.sh
   ```

   CoreDNS uses `kube-system/kube-dns` at `10.0.0.10`. The worker script
   requires a ready DNS endpoint and the `node-0` and `node-1` SSH aliases
   with passwordless sudo. It backs up each changed kubelet config, then
   restarts and verifies the kubelet. Confirm DNS and HTTPS from fresh pods on
   both workers.

2. Use the [Flux v2.7.5 CLI](https://github.com/fluxcd/flux2/releases/tag/v2.7.5)
   to install the source and Helm controllers. The lab pins Kubernetes to
   1.32.3, which is compatible with the
   [Flux 2.7 series](https://github.com/fluxcd/flux2/releases/tag/v2.7.0#kubernetes-compatibility).
   Flux 2.7 has [reached end of life](https://fluxcd.io/blog/2026/10/flux-v2.10.0/).

   ```bash
   export KUBECONFIG="$HOME/.kube/kthw-aws.yaml"
   flux install --version=v2.7.5 --components=source-controller,helm-controller
   kubectl -n flux-system rollout status deployment/source-controller --timeout=5m
   kubectl -n flux-system rollout status deployment/helm-controller --timeout=5m
   ```

## Deploy the house-price predictor

If Argo CD already manages this app, complete steps 1 and 2 of
[the migration](#migrate-from-argo-cd) before running these commands. Disable
any older CI job that deploys directly to the lab.

```bash
kubectl apply --server-side -k gitops/flux/apps
kubectl -n house-price wait --for=condition=Ready gitrepository/house-price --timeout=3m
kubectl -n house-price wait --for=condition=Ready helmrelease/house-price --timeout=10m
make flux-status
make house-price-tunnel
```

Keep `make kube-tunnel` running. Open `http://localhost:8501` and submit a
prediction to verify the UI and API together.

## Migrate from Argo CD

1. Install the Flux controllers. Pause image promotions during the cutover.
   Record the running images and Argo CD's synced revision. Check for a
   pre-existing Helm release named `house-price` in the `house-price`
   namespace. Flux uses that name and namespace for both workloads and Helm
   storage. Compare the chart rendered from `main` with the running workload
   and resolve any unexpected changes before proceeding.

   ```bash
   kubectl -n argocd get applications.argoproj.io house-price \
     -o jsonpath='{.status.sync.revision}{"\n"}'
   kubectl -n house-price get deployments \
     -o 'custom-columns=NAME:.metadata.name,IMAGE:.spec.template.spec.containers[*].image'
   helm list -n house-price --filter '^house-price$' \
     --deployed --failed --pending --superseded --uninstalled --uninstalling
   ```

2. Disable Argo CD's automated sync and let any in-progress sync finish before
   applying the Flux manifests. Avoid manual Argo CD syncs during the handoff.

   ```bash
   kubectl -n argocd patch applications.argoproj.io house-price --type=merge \
     -p '{"spec":{"syncPolicy":{"automated":{"enabled":false}}}}'
   ```

3. Follow [the deployment steps](#deploy-the-house-price-predictor). Helm
   adopts the existing Deployments and Services in place if Argo CD created
   them. Verify the release is ready and test a prediction before removing
   the Argo CD Application. If the handoff fails, run
   `flux suspend helmrelease house-price -n house-price`, wait for any active
   Helm action to finish, and re-enable Argo CD automated sync. Keep the
   HelmRelease suspended during rollback because deleting it uninstalls the
   release.

4. Remove the old Application without cascading to its workloads. Check its
   finalizers first. If the Argo CD resource finalizer is present, remove it
   before deleting the Application. The patch below assumes the Application
   has only Argo CD finalizers. Resume image promotions after verification.

   ```bash
   kubectl -n argocd get applications.argoproj.io house-price \
     -o jsonpath='{.metadata.finalizers}{"\n"}'
   kubectl -n argocd patch applications.argoproj.io house-price --type=merge \
     -p '{"metadata":{"finalizers":[]}}'
   kubectl -n argocd delete applications.argoproj.io house-price --cascade=orphan
   kubectl -n argocd delete appprojects.argoproj.io house-price
   ```

   If this was the only Argo CD application and the lab used the previous
   pinned install, remove those controllers and CRDs after verifying the
   Flux-managed workload. Deleting the CRDs removes all remaining Argo CD
   Application, ApplicationSet, and AppProject resources across the cluster.

   ```bash
   kubectl -n argocd delete --ignore-not-found -f \
     https://raw.githubusercontent.com/argoproj/argo-cd/v3.4.14/manifests/install.yaml
   kubectl delete namespace argocd --ignore-not-found
   ```

## Move an existing release to the `deployment/helm` chart

After merging the chart move into the app's `main`, keep `make kube-tunnel`
running and run `../house-price-predictor/meshwork/house-price-iam-workflow cutover`
from the lab repository root. For details and Terraform follow-up, see
[the Meshwork rollout](../../infrastructure/terraform/README.md#add-the-house-price-role-to-an-existing-lab).

For a manual cutover, use the following steps.

1. Keep `make kube-tunnel` running and set
   `export KUBECONFIG="$HOME/.kube/kthw-aws.yaml"` in the shell you use for Flux.
   Suspend the existing release while the two repositories switch paths.

   ```bash
   flux suspend helmrelease house-price -n house-price
   ```

2. Merge the chart move into `main` in house-price-predictor. Flux reads
   that branch. Then apply this repository's updated Flux manifests from
   its root and fetch the new app revision before resuming the release.

   ```bash
   kubectl apply --server-side -k gitops/flux/apps
   flux reconcile source git house-price -n house-price
   flux resume helmrelease house-price -n house-price
   make flux-status
   ```

3. Check that the source shows the expected `main` revision and that both
   the chart and the release show `Ready=True`. Run `make house-price-tunnel`
   and submit a prediction at `http://localhost:8501`.

For a lab still running Argo CD, follow [the migration procedure](#migrate-from-argo-cd).
For a fresh Flux deployment, merge the chart move into the app's `main`
before following [the deployment procedure](#deploy-the-house-price-predictor).

## Releases and rollback

Flux tracks `main` and uses
`deployment/helm/house-price-model/values-kthw-lab.yaml` to override the
chart defaults. A new Git revision triggers reconciliation even when the
chart version stays the same. The MLOps workflow validates the promotion on a
temporary branch before updating `main`. Revert the promotion commit to
restore the previous API digest.

Use `make flux-status` to check the source revision, built chart, and release
health. To fetch a new revision immediately, run
`flux reconcile helmrelease house-price -n house-price --with-source`.
