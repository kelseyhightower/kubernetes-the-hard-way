"""Simulated command results and expected command order for each Meshwork run."""

import json


PREFLIGHT = ["context", "endpoint", "api-ready", "workers-ready", "flux-version", "argo-crd"]
DNS = ["dns-node-0", "dns-node-1"]
INSTALL = ["flux-install", "rollout-source-controller", "rollout-helm-controller"]
HANDOFF = ["argo-before-pause", "main-revision", "running-images", "existing-helm",
           "pause-argo", "argo-idle"]
DEPLOY = ["apply-apps", "git-ready", "helm-state", "reconcile-helm", "helm-ready", "flux-status"]
VERIFY = ["rollout-api", "rollout-streamlit", "prediction"]
RETIRE = ["argo-before-retire", "strip-argo-finalizers", "orphan-argo-app", "argo-deleted",
          "remaining-argo-apps", "app-set-crd", "remove-argo-project"]
REVISION = "a" * 40


def output(value):
    return {"stdout": value if isinstance(value, str) else json.dumps(value)}


def argo(*, enabled=True, phase="Succeeded", uid="argo-1", resource_version="123",
         finalizers=None, owner=False):
    if finalizers is None:
        finalizers = ["resources-finalizer.argocd.argoproj.io"]
    return output({
        "metadata": {
            "uid": uid, "resourceVersion": resource_version, "finalizers": finalizers,
            "ownerReferences": [{"kind": "ApplicationSet"}] if owner else [],
        },
        "spec": {"syncPolicy": {"automated": {"enabled": enabled}}},
        "status": {"sync": {"revision": REVISION}, "operationState": {"phase": phase}},
    })


def scenario(summary, passing, *, migrate=False, configure_dns=False, responses=None, order=None,
             error=None, at=None, after=None, expected_uid=None, delete_version="123",
             expected_revision=None, guidance=None):
    defaults = {
        "context": output("kubernetes-the-hard-way"),
        "endpoint": output("https://127.0.0.1:16443"),
        "flux-version": output("flux version 2.7.5"),
        "helm-state": output({"spec": {}}),
        "prediction": output({"predicted_price": 410000}),
    }
    start = PREFLIGHT
    if migrate:
        defaults.update({
            "argo-crd": output("customresourcedefinition.apiextensions.k8s.io/applications.argoproj.io"),
            "argo-app": argo(),
            "argo-before-pause": argo(),
            "main-revision": output(f"{REVISION}\trefs/heads/main"),
            "argo-idle": argo(enabled=False),
            "argo-before-retire": argo(enabled=False),
            "strip-argo-finalizers": argo(enabled=False, finalizers=[]),
            "remaining-argo-apps": output({"items": []}),
            "source-revision": output(f"main@sha1:{REVISION}"),
        })
        start = PREFLIGHT + ["argo-app"]

    network = ["install-coredns", "configure-worker-dns"] + DNS if configure_dns else DNS
    deployment = DEPLOY + (["source-revision"] if migrate else [])
    normal = start + network + INSTALL + (HANDOFF if migrate else []) + deployment + VERIFY
    if migrate:
        normal += RETIRE
    expected = order if order is not None else normal
    if at:
        expected = expected[:expected.index(at) + 1]

    return {
        "summary": summary,
        "passing": passing,
        "migrate": migrate,
        "configure_dns": configure_dns,
        "responses": defaults | (responses or {}),
        "expected": expected,
        "error": error,
        "after": after,
        "expected_uid": expected_uid,
        "expected_revision": expected_revision,
        "delete_version": delete_version,
        "guidance": guidance,
    }


def cases():
    migration_start = PREFLIGHT + ["argo-app"] + DNS + INSTALL
    migration_deploy = migration_start + HANDOFF + DEPLOY + ["source-revision"]
    paused_deploy = [step for step in migration_deploy if step != "pause-argo"]
    return {
        "fresh": scenario(
            "Install Flux and verify the app on a lab with working DNS.",
            "Probe both workers, install both controllers, reconcile the release, and verify a numeric prediction. "
            "Issue no DNS setup or Argo CD handoff commands.",
        ),
        "fresh-with-dns": scenario(
            "Install CoreDNS and configure worker DNS before deploying Flux.",
            "Install CoreDNS, configure worker DNS, and pass both worker probes before installing Flux. "
            "Finish the release and prediction checks.",
            configure_dns=True,
        ),
        "migration": scenario(
            "Move the existing house-price application from Argo CD to Flux.",
            "Confirm matching revisions, pause automated sync, wait for Argo CD to be idle, reconcile Flux, "
            "and verify a prediction before orphaning the old Application and removing its unused project.",
            migrate=True,
        ),
        "migration-waits-for-sync": scenario(
            "Wait for an active Argo CD sync to finish before deploying with Flux.",
            "Poll Argo CD twice, observing Running then Succeeded. Apply the Flux manifests only after the second poll, "
            "then finish verification and cleanup.",
            migrate=True,
            responses={"argo-idle": [argo(enabled=False, phase="Running"), argo(enabled=False)]},
            order=migration_start + HANDOFF + ["argo-idle"] + DEPLOY + ["source-revision"] + VERIFY + RETIRE,
        ),
        "migration-resume": scenario(
            "Resume a suspended HelmRelease during a migration retry.",
            "Skip the pause patch because Argo CD is already paused. Resume the suspended HelmRelease before reconciliation, "
            "then verify the app and finish cleanup.",
            migrate=True,
            responses={
                "argo-before-pause": argo(enabled=False),
                "helm-state": output({"spec": {"suspend": True}}),
            },
            order=migration_start + [name for name in HANDOFF if name != "pause-argo"]
            + DEPLOY[:3] + ["resume-helm"] + DEPLOY[3:] + ["source-revision"] + VERIFY + RETIRE,
        ),
        "tunnel-closed": scenario(
            "Stop when the lab API tunnel refuses the readiness check.",
            "Stop at the API readiness request after the context and endpoint checks. Skip worker checks and all writes.",
            responses={"api-ready": {"code": 1, "stderr": "connection refused"}},
            at="api-ready", error=("preflight", "connection refused"),
        ),
        "wrong-context": scenario(
            "Reject a kubeconfig context that points outside the lab.",
            "Stop after reading the unexpected context. Issue no endpoint check or Kubernetes API requests.",
            responses={"context": output("other-cluster")},
            at="context", error=("preflight", "Expected the lab kubeconfig context"),
        ),
        "wrong-flux-version": scenario(
            "Reject a Flux CLI version that differs from the lab pin.",
            "Stop after reading the CLI version. Skip Argo CD discovery and all installation and deployment commands.",
            responses={"flux-version": output("flux version 2.10.1")},
            at="flux-version", error=("preflight", "Expected Flux CLI"),
        ),
        "existing-argo-requires-migrate": scenario(
            "Require explicit migration mode when Argo CD manages house-price.",
            "Detect the existing Application and stop in preflight before DNS probes, controller installation, or app changes.",
            responses={"argo-crd": output("applications.argoproj.io"), "argo-app": argo()},
            order=PREFLIGHT + ["argo-app"], error=("preflight", "already manages"),
        ),
        "unknown-argo-finalizer": scenario(
            "Stop migration when the Argo CD Application has an unfamiliar finalizer.",
            "Reject the Application in preflight. Keep its finalizers intact and skip controller installation and handoff.",
            migrate=True, responses={"argo-app": argo(finalizers=["example.com/finalizer"])},
            at="argo-app", error=("preflight", "unexpected finalizers"),
        ),
        "managed-argo-application": scenario(
            "Stop migration for an Application owned by an ApplicationSet.",
            "Reject the Application in preflight when an owner reference is present. Skip changes to the Application and the lab.",
            migrate=True, responses={"argo-app": argo(owner=True)},
            at="argo-app", error=("preflight", "Application has an owner"),
        ),
        "coredns-install-fails": scenario(
            "Stop if CoreDNS installation fails.",
            "End the DNS stage at the CoreDNS failure. Skip worker configuration, both DNS probes, and Flux installation.",
            configure_dns=True, responses={"install-coredns": {"code": 1, "stderr": "CoreDNS failed"}},
            at="install-coredns", error=("dns", "CoreDNS failed"),
        ),
        "worker-dns-fails": scenario(
            "Stop if worker DNS configuration fails over SSH.",
            "Install CoreDNS first, then stop at the worker configuration error. Skip the probes and Flux installation.",
            configure_dns=True, responses={"configure-worker-dns": {"code": 1, "stderr": "SSH failed"}},
            at="configure-worker-dns", error=("dns", "SSH failed"),
        ),
        "second-worker-probe-fails": scenario(
            "Require a passing DNS and HTTPS probe on both workers.",
            "Run the node-0 probe, then the node-1 probe. Pin each probe to its intended worker and stop before Flux "
            "installation when node-1 fails.",
            responses={"dns-node-1": {"code": 1, "stderr": "DNS lookup failed"}},
            at="dns-node-1", error=("dns", "DNS lookup failed"),
        ),
        "controller-rollout-fails": scenario(
            "Stop if the Flux Helm controller rollout times out.",
            "Install Flux and check the source controller before checking the Helm controller. "
            "Skip workload deployment after the Helm controller times out.",
            responses={"rollout-helm-controller": {"code": 1, "stderr": "timed out"}},
            at="rollout-helm-controller", error=("install", "timed out"),
        ),
        "main-revision-mismatch": scenario(
            "Prevent handoff when Argo CD and Git main point to different commits.",
            "Stop before pausing Argo CD or applying Flux workload manifests when the two commit SHAs differ.",
            migrate=True, responses={"main-revision": output(f"{'b' * 40}\trefs/heads/main")},
            at="main-revision", error=("handoff", "Argo CD and Git main differ"),
        ),
        "argo-pause-conflict": scenario(
            "Stop if the Argo CD pause patch conflicts with another update.",
            "Stop on the rejected pause patch. Skip idle polling, Flux workload deployment, and Argo CD cleanup.",
            migrate=True, responses={"pause-argo": {"code": 1, "stderr": "object has been modified"}},
            at="pause-argo", error=("handoff", "object has been modified"),
        ),
        "argo-stays-busy": scenario(
            "Stop if Argo CD stays busy through the sync polling limit.",
            "Poll exactly 20 times and stop while the sync is still running. Never apply the Flux workload manifests.",
            migrate=True, responses={"argo-idle": argo(enabled=False, phase="Running")},
            order=migration_start + HANDOFF + ["argo-idle"] * 19,
            error=("handoff", "still has a sync operation"),
        ),
        "source-timeout": scenario(
            "Stop when the Flux GitRepository fails to become ready.",
            "Apply the workload manifests, then stop at the source readiness wait. Skip Helm reconciliation and prediction checks.",
            responses={"git-ready": {"code": 1, "stderr": "GitRepository timed out"}},
            at="git-ready", error=("deploy", "GitRepository timed out"),
        ),
        "helm-timeout": scenario(
            "Keep Argo CD in place if Helm reconciliation times out.",
            "Pause Argo CD, apply the Flux manifests, and stop at the Helm reconciliation timeout. "
            "Skip prediction checks and Argo CD cleanup.",
            migrate=True, responses={"reconcile-helm": {"code": 1, "stderr": "Helm reconciliation timed out"}},
            at="reconcile-helm", error=("deploy", "Helm reconciliation timed out"),
        ),
        "promotion-during-migration": scenario(
            "Keep Argo CD in place if Flux observes a different Git revision during handoff.",
            "Compare the Flux Git artifact revision with the revision recorded at handoff. "
            "Stop before prediction checks and cleanup if they differ.",
            migrate=True, responses={"source-revision": output("main@sha1:" + "b" * 40)},
            at="source-revision", error=("deploy", "Git main changed during migration"),
        ),
        "prediction-fails": scenario(
            "Keep Argo CD in place if the prediction API is unavailable.",
            "Reach the prediction command after Flux and both workload rollouts are ready. "
            "Stop on the API error without starting Argo CD cleanup.",
            migrate=True, responses={"prediction": {"code": 1, "stderr": "API unavailable"}},
            at="prediction", error=("verify", "API unavailable"),
        ),
        "invalid-prediction": scenario(
            "Reject a prediction response whose price is a string.",
            "Reject the successful command's response because predicted_price must be a finite JSON number. "
            "Skip Argo CD cleanup.",
            migrate=True, responses={"prediction": output({"predicted_price": "410000"})},
            at="prediction", error=("verify", "invalid prediction"),
        ),
        "argo-replaced": scenario(
            "Protect a replacement Argo CD Application with a different UID.",
            "After successful prediction verification, detect the changed UID and stop before altering finalizers or issuing a delete.",
            migrate=True, responses={"argo-before-retire": argo(enabled=False, uid="argo-2")},
            at="argo-before-retire", error=("retire", "Application changed"),
        ),
        "argo-resumed": scenario(
            "Stop cleanup if Argo CD automated sync was re-enabled.",
            "After successful prediction verification, detect that automated sync resumed. "
            "Stop before altering finalizers or issuing a delete.",
            migrate=True, responses={"argo-before-retire": argo()},
            at="argo-before-retire", error=("retire", "resumed during the handoff"),
        ),
        "argo-delete-conflict": scenario(
            "Stop cleanup if the Application delete precondition fails.",
            "Send a non-cascading delete with the reviewed UID and resource version. "
            "Stop on the conflict before checking or deleting the project.",
            migrate=True, responses={"orphan-argo-app": {"code": 1, "stderr": "resourceVersion precondition failed"}},
            at="orphan-argo-app", error=("retire", "resourceVersion precondition failed"),
        ),
        "project-in-use": scenario(
            "Keep the Argo CD project when another Application uses it.",
            "Orphan the migrated Application after verification, confirm deletion, and retain the project when another "
            "Application references it.",
            migrate=True, responses={"remaining-argo-apps": output({"items": [{"spec": {"project": "house-price"}}]})},
            at="remaining-argo-apps",
        ),
        "project-may-be-used-by-app-set": scenario(
            "Keep the Argo CD project when an ApplicationSet exists.",
            "Orphan the migrated Application after verification, confirm deletion, then retain the project when an "
            "ApplicationSet could still create an Application that uses it.",
            migrate=True, responses={
                "app-set-crd": output("applicationsets.argoproj.io"),
                "remaining-app-sets": output({"items": [{"metadata": {"name": "other"}}]}),
            },
            order=migration_deploy + VERIFY + RETIRE[:-1] + ["remaining-app-sets"],
        ),
        "project-cleanup-fails": scenario(
            "Report that Application deletion succeeded even though project cleanup failed.",
            "Verify the release, confirm deletion of the old Application, and stop on the project deletion error. "
            "Show project-only recovery guidance.",
            migrate=True, responses={"remove-argo-project": {"code": 1, "stderr": "forbidden"}},
            error=("retire", "forbidden"), guidance="already confirmed deleted",
        ),
        "resume-tunnel-closed": scenario(
            "Retry a fresh install after restoring the API tunnel.",
            "Observe the first run stop at API readiness. Repeat preflight with the restored tunnel and finish installation.",
            after="tunnel-closed",
        ),
        "resume-worker-dns": scenario(
            "Retry DNS setup after fixing a worker SSH failure.",
            "Observe the first run stop during worker DNS setup. Preserve the DNS setup flag, reapply CoreDNS, "
            "configure both workers, and pass both probes before installing Flux.",
            after="worker-dns-fails", configure_dns=True,
        ),
        "resume-helm-timeout": scenario(
            "Retry Helm reconciliation while the original Argo CD Application is paused.",
            "Stop the first run at Helm reconciliation. On retry, require the same Application UID, skip pausing again, "
            "reconcile Helm, and verify the prediction before cleanup.",
            after="helm-timeout", migrate=True, expected_uid="argo-1", expected_revision=REVISION,
            responses={"argo-before-pause": argo(enabled=False)},
            order=paused_deploy + VERIFY + RETIRE,
        ),
        "resume-prediction-failure": scenario(
            "Retry a migration after fixing the prediction API.",
            "Leave Argo CD in place on the first failed prediction. Revalidate the existing release on retry, "
            "verify a successful prediction, then remove the original Application.",
            after="prediction-fails", migrate=True, expected_uid="argo-1", expected_revision=REVISION,
            responses={"argo-before-pause": argo(enabled=False)},
            order=paused_deploy + VERIFY + RETIRE,
        ),
        "resume-delete-conflict": scenario(
            "Retry a non-cascading delete after an Argo CD resource-version conflict.",
            "Reverify Flux and the original Application UID, observe already-cleared finalizers, and send "
            "the reviewed current resource version in the orphaning delete.",
            after="argo-delete-conflict", migrate=True, expected_uid="argo-1", expected_revision=REVISION,
            delete_version="124",
            responses={
                "argo-app": argo(enabled=False, resource_version="124", finalizers=[]),
                "argo-before-pause": argo(enabled=False, resource_version="124", finalizers=[]),
                "argo-idle": argo(enabled=False, resource_version="124", finalizers=[]),
                "argo-before-retire": argo(enabled=False, resource_version="124", finalizers=[]),
            },
            order=paused_deploy + VERIFY + [step for step in RETIRE if step != "strip-argo-finalizers"],
        ),
        "resume-refuses-replacement": scenario(
            "Refuse a guarded retry when a different Application now holds the same name.",
            "After a failed prediction, use the original UID on retry. Refuse the replacement in preflight "
            "before attempting any writes.",
            after="prediction-fails", migrate=True, expected_uid="argo-1", expected_revision=REVISION,
            responses={"argo-app": argo(uid="argo-2")},
            at="argo-app", error=("preflight", "no longer matches the retry UID"),
            guidance="Keep the UID guard",
        ),
        "resume-refuses-missing-application": scenario(
            "Refuse a guarded retry when the original Application is already gone.",
            "After a delete conflict, use the original UID on retry. Stop in preflight if the Application "
            "is absent. Leave the AppProject for review.",
            after="argo-delete-conflict", migrate=True, expected_uid="argo-1", expected_revision=REVISION,
            responses={"argo-app": output("")},
            at="argo-app", error=("preflight", "no longer matches the retry UID"),
            guidance="Keep the UID guard",
        ),
        "resume-refuses-new-revision": scenario(
            "Refuse a migration retry when Git main has moved.",
            "After a failed prediction, pin the original reviewed commit on retry. "
            "Stop at the Git comparison before applying the Flux workload manifests.",
            after="prediction-fails", migrate=True, expected_uid="argo-1", expected_revision=REVISION,
            responses={"main-revision": output(f"{'b' * 40}\trefs/heads/main")},
            at="main-revision", error=("handoff", "no longer matches the reviewed retry revision"),
            guidance="original retry remains pinned",
        ),
    }
