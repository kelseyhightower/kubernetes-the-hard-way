"""Recovery instructions shared by the live runner and simulation checks."""

import shlex


KUBECTL = 'kubectl --kubeconfig="$HOME/.kube/kthw-aws.yaml"'
APP = f"{KUBECTL} -n argocd get applications.argoproj.io house-price -o yaml"
STATUS = "make flux-status"
GUIDANCE = {
    "preflight": "Correct the failed lab prerequisite before retrying. Check the lab context, API tunnel, worker readiness, or pinned Flux CLI as indicated by the error.",
    "dns": "Fix CoreDNS, worker SSH or kubelet DNS, or the failing DNS/HTTPS probe before retrying. DNS setup and both probes can be run again.",
    "install": "Inspect the source and Helm controller rollouts in flux-system. Correct the rollout or installation error before retrying.",
    "handoff": "Keep promotions paused and wait for Argo CD to be idle. Verify that its synced revision matches Git main and review the Application before retrying.",
    "deploy": "Check the GitRepository and HelmRelease conditions with make flux-status. Fix the source or release error before retrying.",
    "verify": "Inspect the house-price API and Streamlit rollout and logs. Fix the health or prediction error before retrying. Argo CD cleanup requires a passing prediction.",
    "retire": "Check the current Argo CD Application, its owner, finalizers, deletion timestamp, and sync state before taking further action.",
}


def retry_args(report):
    args = ["gitops/flux/flux-workflow", "apply"]
    if report["migrate"]:
        args.append("--migrate")
    if report["configure_dns"]:
        args.append("--configure-dns")
    uid = report.get("expected_argo_uid") or report.get("argo_uid")
    if uid:
        args += ["--expect-argo-uid", uid]
    revision = report.get("expected_argo_revision") or report.get("migration_revision")
    if revision:
        args += ["--expect-argo-revision", revision]
    return args


def failure_guidance(report):
    failure = report["error"]
    stage = failure["stage"]
    step = failure.get("step")
    lines = [GUIDANCE[stage]]
    if report.get("argo_deleted"):
        return [
            "The old Argo CD Application was already confirmed deleted. Flux verification passed before cleanup.",
            f"Check Flux health with {STATUS}. Review the remaining house-price AppProject separately.",
            f"List applications with: {KUBECTL} get applications.argoproj.io -A",
            f"List ApplicationSets, if the CRD exists, with: {KUBECTL} get applicationsets.argoproj.io -A",
            "Delete the project only after confirming no Applications reference it and no ApplicationSets exist.",
        ]

    if report["migrate"] and stage in {"handoff", "deploy", "verify", "retire"}:
        lines.append(f"Inspect Argo CD with: {APP}")
        lines.append("Keep Argo CD automated sync paused while Flux manages the release. To roll back, suspend Flux and wait for active Helm actions before re-enabling Argo CD.")
    if stage == "retire":
        lines.append("Retry only if the same Application still exists and is idle. If deletion is pending, wait and inspect it. If the Application is gone, verify Flux and review the AppProject separately.")
    if (stage, step) == ("handoff", "main-revision") and "reviewed retry revision" in failure["reason"]:
        lines.append("Review the new Git revision and the state of both controllers before starting a new migration. The original retry remains pinned to its reviewed commit.")
        return lines
    if stage == "preflight" and step == "api-ready":
        lines.append("Restore make kube-tunnel in a separate terminal and wait for the lab API to become ready.")
    if stage == "preflight" and step in {"argo-app", "argo-crd"}:
        lines.append(f"Review ownership with: {APP}")
        if not report["migrate"] and "using --migrate" in failure["reason"]:
            lines.append("Review the runbook prerequisites before choosing apply --migrate.")
            return lines
        if report.get("expected_argo_uid"):
            lines.append("Resolve the UID mismatch or missing Application before attempting a new migration. Keep the UID guard on retries of the original migration.")
            return lines

    lines.append("After resolving the issue, rerun from preflight. The workflow reads the current cluster state and repeats its checks.")
    lines.append(f"Retry: {shlex.join(retry_args(report))}")
    return lines
