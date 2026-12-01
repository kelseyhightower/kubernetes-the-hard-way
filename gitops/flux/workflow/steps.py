"""Command implementations for the Flux lab Meshwork graph."""

import json
import math
import os
from pathlib import Path
import re
import shlex
import subprocess
import sys
import time


ROOT = Path(__file__).resolve().parents[3]
APP_NS = "-n", "house-price"
ARGO_NS = "-n", "argocd"
APPLICATION = "applications.argoproj.io"
APP_PROJECT = "appprojects.argoproj.io"
APP_SET = "applicationsets.argoproj.io"
REPOSITORY = "https://github.com/cakesmith/house-price-predictor.git"
FLUX_VERSION = "v2.7.5"
ARGO_FINALIZERS = {
    "resources-finalizer.argocd.argoproj.io",
    "resources-finalizer.argocd.argoproj.io/background",
}


class WorkflowError(Exception):
    pass


class Commands:
    def __init__(self, state):
        self.state = state

    def run(self, name, *argv, stdin=None, timeout=60):
        event = {"step": name, "argv": argv}
        if stdin is not None:
            event["stdin"] = stdin
        self.state["commands"].append(event)
        if self.state["mode"] == "test":
            response = self.state["responses"].get(name, {})
            if isinstance(response, list):
                if not response:
                    raise WorkflowError(f"No simulated response left for {name}")
                response = response.pop(0)
            code = response.get("code", 0)
            stdout = response.get("stdout", "")
            stderr = response.get("stderr", "")
        elif self.state["mode"] == "apply":
            print(f"[{name}] {shlex.join(argv)}", file=sys.stderr, flush=True)
            env = {**os.environ, "KUBECONFIG": self.state["kubeconfig"]}
            try:
                result = subprocess.run(
                    argv, cwd=ROOT, env=env, input=stdin, text=True,
                    capture_output=True, timeout=timeout, check=False,
                )
            except (OSError, subprocess.TimeoutExpired) as error:
                raise WorkflowError(f"{name}: {error}") from error
            code, stdout, stderr = result.returncode, result.stdout, result.stderr
        else:
            raise WorkflowError("Invalid workflow mode")

        if code:
            detail = (stderr.strip() or stdout.strip())[-1500:]
            raise WorkflowError(f"{name} exited {code}: {detail}")
        return stdout.strip()

    def kubectl(self, name, *argv, **options):
        return self.run(name, "kubectl", *argv, **options)

    def pause(self):
        if self.state["mode"] == "apply":
            time.sleep(3)


def read_application(cmd, step):
    output = cmd.kubectl(
        step, *ARGO_NS, "get", APPLICATION, "house-price",
        "--ignore-not-found", "-o", "json",
    )
    return json.loads(output) if output else None


def check_finalizers(application):
    finalizers = set(application["metadata"].get("finalizers", []))
    if finalizers - ARGO_FINALIZERS:
        raise WorkflowError("The Argo CD Application has unexpected finalizers")
    return finalizers


def check_argo_metadata(application):
    metadata = application["metadata"]
    check_finalizers(application)
    if metadata.get("deletionTimestamp"):
        raise WorkflowError("The Argo CD Application is already being deleted")
    if metadata.get("ownerReferences"):
        raise WorkflowError("The Argo CD Application has an owner. Update its managing resource before migrating")
    return metadata


def preflight(state, cmd):
    context = cmd.kubectl("context", "config", "current-context")
    if context != "kubernetes-the-hard-way":
        raise WorkflowError(f"Expected the lab kubeconfig context, found {context!r}")
    endpoint = cmd.kubectl(
        "endpoint", "config", "view", "--minify",
        "-o", "jsonpath={.clusters[0].cluster.server}",
    )
    if endpoint != "https://127.0.0.1:16443":
        raise WorkflowError("Expected the lab API on the local make kube-tunnel port 16443")
    cmd.kubectl("api-ready", "--request-timeout=10s", "get", "--raw=/readyz")
    cmd.kubectl(
        "workers-ready", "wait", "--for=condition=Ready", "node/node-0",
        "node/node-1", "--timeout=60s", timeout=75,
    )
    version = cmd.run("flux-version", "flux", "--version")
    if version != f"flux version {FLUX_VERSION.removeprefix('v')}":
        raise WorkflowError(f"Expected Flux CLI {FLUX_VERSION}, found {version!r}")

    crd = cmd.kubectl(
        "argo-crd", "get", "crd", APPLICATION, "--ignore-not-found", "-o", "name",
    )
    application = read_application(cmd, "argo-app") if crd else None
    expected_uid = state.get("expected_argo_uid")
    if expected_uid and (not application or application["metadata"]["uid"] != expected_uid):
        raise WorkflowError("The Argo CD Application no longer matches the retry UID. Review the current ownership")
    if application and not state["migrate"]:
        raise WorkflowError("Argo CD already manages house-price. Review the migration before using --migrate")
    if application:
        state["argo_uid"] = check_argo_metadata(application)["uid"]


def dns(state, cmd):
    if state["configure_dns"]:
        cmd.run("install-coredns", "gitops/flux/scripts/install-core-dns.sh", timeout=400)
        cmd.run("configure-worker-dns", "gitops/flux/scripts/configure-worker-dns.sh", timeout=400)

    for worker in ("node-0", "node-1"):
        # Unique names allow a rerun after an interrupted probe.
        name = f"flux-dns-{worker}-{state['run_id']}"
        overrides = json.dumps({"spec": {"nodeName": worker, "automountServiceAccountToken": False}})
        cmd.kubectl(
            f"dns-{worker}", "-n", "kube-system", "run", name,
            "--image=curlimages/curl:8.17.0", "--restart=Never",
            "--attach=true", "--rm=true", "--pod-running-timeout=90s",
            f"--overrides={overrides}", "--command", "--", "/bin/sh", "-ec",
            "nslookup kubernetes.default.svc.cluster.local && "
            "curl --fail --silent --show-error --max-time 15 --output /dev/null "
            f"'{REPOSITORY}/info/refs?service=git-upload-pack'",
            timeout=120,
        )


def install(state, cmd):
    cmd.run(
        "flux-install", "flux", "install", f"--version={FLUX_VERSION}",
        "--components=source-controller,helm-controller", "--timeout=5m", timeout=330,
    )
    for controller in ("source-controller", "helm-controller"):
        cmd.kubectl(
            f"rollout-{controller}", "-n", "flux-system", "rollout", "status",
            f"deployment/{controller}", "--timeout=5m", timeout=320,
        )


def same_application(state, application):
    if not application or application["metadata"]["uid"] != state["argo_uid"]:
        raise WorkflowError("The Argo CD Application changed during the workflow")
    check_argo_metadata(application)


def automation_enabled(application):
    automated = application["spec"].get("syncPolicy", {}).get("automated")
    return automated is not None and automated.get("enabled") is not False


def sync_in_progress(application):
    operation = application.get("status", {}).get("operationState", {})
    return bool(application.get("operation")) or operation.get("phase") in {"Running", "Terminating"}


def handoff(state, cmd):
    if "argo_uid" not in state:
        return

    application = read_application(cmd, "argo-before-pause")
    same_application(state, application)
    revision = application.get("status", {}).get("sync", {}).get("revision")
    remote = cmd.run("main-revision", "git", "ls-remote", REPOSITORY, "refs/heads/main")
    main_revision = remote.partition("\t")[0]
    if state.get("expected_argo_revision") and main_revision != state["expected_argo_revision"]:
        raise WorkflowError("Git main no longer matches the reviewed retry revision")
    if not re.fullmatch(r"[a-f0-9]{40}", main_revision) or revision != main_revision:
        raise WorkflowError("Argo CD and Git main differ. Reconcile or review the revision before retrying")
    state["migration_revision"] = revision
    images = cmd.kubectl(
        "running-images", *APP_NS, "get", "deployments",
        "-o", "custom-columns=NAME:.metadata.name,IMAGE:.spec.template.spec.containers[*].image",
    )
    # These status flags work with both Helm 3 and Helm 4.
    release = cmd.run(
        "existing-helm", "helm", "list", *APP_NS, "--filter", "^house-price$",
        "--deployed", "--failed", "--pending", "--superseded", "--uninstalled", "--uninstalling",
    )
    print(f"Argo CD revision {revision}\n{images}\n{release}", file=sys.stderr)

    if automation_enabled(application):
        policy = json.dumps({"metadata": {"resourceVersion": application["metadata"]["resourceVersion"]},
                             "spec": {"syncPolicy": {"automated": {"enabled": False}}}})
        cmd.kubectl("pause-argo", *ARGO_NS, "patch", APPLICATION, "house-price", "--type=merge", "-p", policy)

    for unused in range(20):
        current = read_application(cmd, "argo-idle")
        same_application(state, current)
        if automation_enabled(current):
            raise WorkflowError("Argo CD automated sync is still enabled")
        if not sync_in_progress(current):
            return
        cmd.pause()
    raise WorkflowError("Argo CD still has a sync operation in progress")


def deploy(state, cmd):
    cmd.kubectl("apply-apps", "apply", "--server-side", "-k", "gitops/flux/apps")
    cmd.kubectl(
        "git-ready", *APP_NS, "wait", "--for=condition=Ready", "gitrepository/house-price",
        "--timeout=3m", timeout=200,
    )
    release = json.loads(cmd.kubectl("helm-state", *APP_NS, "get", "helmrelease/house-price", "-o", "json"))
    if release["spec"].get("suspend"):
        cmd.run("resume-helm", "flux", "resume", "helmrelease", "house-price", *APP_NS,
                "--timeout=10m", timeout=630)
    cmd.run("reconcile-helm", "flux", "reconcile", "helmrelease", "house-price", *APP_NS,
            "--with-source", "--timeout=10m", timeout=630)
    cmd.kubectl(
        "helm-ready", *APP_NS, "wait", "--for=condition=Ready", "helmrelease/house-price",
        "--timeout=30s", timeout=45,
    )
    status = cmd.kubectl("flux-status", *APP_NS, "get", "gitrepositories,helmcharts,helmreleases")
    print(status, file=sys.stderr)
    if "migration_revision" in state:
        source_revision = cmd.kubectl(
            "source-revision", *APP_NS, "get", "gitrepository/house-price",
            "-o", "jsonpath={.status.artifact.revision}",
        )
        if source_revision != f"main@sha1:{state['migration_revision']}":
            raise WorkflowError("Git main changed during migration. Verify the new revision before removing Argo CD")


# Check Streamlit on loopback so the probe does not depend on hairpin NAT.
# Use its actual API_URL to verify a prediction without the UI's fallback.
PREDICTION = """import json, math, os
from urllib.request import Request, urlopen
with urlopen("http://127.0.0.1:8501/_stcore/health", timeout=10) as response:
    if response.read().strip() != b"ok":
        raise RuntimeError("Streamlit health check failed")
payload = {"sqft": 1500, "bedrooms": 3, "bathrooms": 2, "location": "suburban",
           "year_built": 2000, "condition": "Good"}
request = Request(os.environ["API_URL"].rstrip("/") + "/predict",
                  json.dumps(payload).encode(), {"Content-Type": "application/json"})
with urlopen(request, timeout=20) as response:
    price = json.load(response)["predicted_price"]
if type(price) not in (int, float) or not math.isfinite(price):
    raise RuntimeError("The API returned an invalid prediction")
print(json.dumps({"predicted_price": price}))
"""


def verify(state, cmd):
    for component in ("api", "streamlit"):
        cmd.kubectl(
            f"rollout-{component}", *APP_NS, "rollout", "status",
            f"deployment/house-price-{component}", "--timeout=3m", timeout=200,
        )
    prediction = cmd.kubectl(
        "prediction", *APP_NS, "exec", "deployment/house-price-streamlit",
        "--", "python", "-c", PREDICTION,
    )
    price = json.loads(prediction)["predicted_price"]
    if type(price) not in (int, float) or not math.isfinite(price):
        raise WorkflowError("The API returned an invalid prediction")
    print(f"Verified live prediction: {prediction}", file=sys.stderr)


def retire(state, cmd):
    if "argo_uid" not in state:
        return
    application = read_application(cmd, "argo-before-retire")
    same_application(state, application)
    if automation_enabled(application) or sync_in_progress(application):
        raise WorkflowError("Argo CD resumed during the handoff. Review its state before removing it")
    if check_finalizers(application):
        patch = json.dumps({"metadata": {"resourceVersion": application["metadata"]["resourceVersion"],
                                        "finalizers": []}})
        application = json.loads(cmd.kubectl(
            "strip-argo-finalizers", *ARGO_NS, "patch", APPLICATION, "house-price",
            "--type=merge", "-p", patch, "-o", "json",
        ))
        same_application(state, application)
        if automation_enabled(application) or sync_in_progress(application):
            raise WorkflowError("Argo CD resumed during the handoff. Review its state before removing it")
        if check_finalizers(application):
            raise WorkflowError("Argo CD finalizers are still present")
    delete_options = json.dumps({
        "apiVersion": "v1",
        "kind": "DeleteOptions",
        "propagationPolicy": "Orphan",
        "preconditions": {
            "uid": state["argo_uid"],
            "resourceVersion": application["metadata"]["resourceVersion"],
        },
    })
    cmd.kubectl(
        "orphan-argo-app", "--request-timeout=15s", "delete", "--raw",
        "/apis/argoproj.io/v1alpha1/namespaces/argocd/applications/house-price",
        "-f", "-", stdin=delete_options,
    )
    for unused in range(20):
        if not read_application(cmd, "argo-deleted"):
            state["argo_deleted"] = True
            break
        cmd.pause()
    else:
        raise WorkflowError("Argo CD Application deletion is still pending")
    # ApplicationSet templates can create more applications later. Leave the
    # project for manual review when any sets exist.
    apps = json.loads(cmd.kubectl("remaining-argo-apps", "get", APPLICATION, "-A", "-o", "json"))
    project_in_use = any(app["spec"].get("project") == "house-price" for app in apps["items"])
    if not project_in_use:
        sets = cmd.kubectl("app-set-crd", "get", "crd", APP_SET, "--ignore-not-found", "-o", "name")
        if sets:
            existing_sets = json.loads(cmd.kubectl("remaining-app-sets", "get", APP_SET, "-A", "-o", "json"))
            project_in_use = bool(existing_sets["items"])
    if project_in_use:
        print("Argo CD project retained for other applications or ApplicationSets.", file=sys.stderr)
    else:
        cmd.kubectl("remove-argo-project", *ARGO_NS, "delete", APP_PROJECT, "house-price", "--ignore-not-found")


STAGES = {
    "preflight": ("request", "checked", preflight),
    "dns": ("checked", "network_ready", dns),
    "install": ("network_ready", "controllers_ready", install),
    "handoff": ("controllers_ready", "handoff_ready", handoff),
    "deploy": ("handoff_ready", "release_ready", deploy),
    "verify": ("release_ready", "verified", verify),
    "retire": ("verified", "report", retire),
}


def transition(stage):
    state = json.loads(Path("input.json").read_text())
    _, _, function = STAGES[stage]
    if not state.get("error"):
        print(f"== {stage} ==", file=sys.stderr, flush=True)
        command_count = len(state["commands"])
        try:
            function(state, Commands(state))
        except (WorkflowError, json.JSONDecodeError, KeyError) as error:
            state["error"] = {"stage": stage, "reason": str(error)}
            if len(state["commands"]) > command_count:
                state["error"]["step"] = state["commands"][-1]["step"]
            print(f"{stage}: {error}", file=sys.stderr)
        else:
            state["completed"].append(stage)

    Path("output.json").write_text(json.dumps(state))


if __name__ == "__main__":
    transition(sys.argv[1])
