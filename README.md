# Kubernetes The Hard Way

This tutorial walks you through setting up Kubernetes the hard way. This guide is not for someone looking for a fully automated tool to bring up a Kubernetes cluster. Kubernetes The Hard Way is optimized for learning, which means taking the long route to ensure you understand each task required to bootstrap a Kubernetes cluster.

> The results of this tutorial should not be viewed as production ready, and may receive limited support from the community, but don't let that stop you from learning!

## Copyright

<a rel="license" href="http://creativecommons.org/licenses/by-nc-sa/4.0/"><img alt="Creative Commons License" style="border-width:0" src="https://i.creativecommons.org/l/by-nc-sa/4.0/88x31.png" /></a><br />This work is licensed under a <a rel="license" href="http://creativecommons.org/licenses/by-nc-sa/4.0/">Creative Commons Attribution-NonCommercial-ShareAlike 4.0 International License</a>.


## Target Audience

The target audience for this tutorial is someone who wants to understand the fundamentals of Kubernetes and how the core components fit together.

## Cluster Details

Kubernetes The Hard Way guides you through bootstrapping a basic Kubernetes cluster with all control plane components running on a single node, and two worker nodes, which is enough to learn the core concepts.

Component versions:

* [kubernetes](https://github.com/kubernetes/kubernetes) v1.32.x
* [containerd](https://github.com/containerd/containerd) v2.1.x
* [cni](https://github.com/containernetworking/cni) v1.6.x
* [etcd](https://github.com/etcd-io/etcd) v3.6.x

## AWS infrastructure add-on

Terraform provisions a public jumpbox and three private Kubernetes machines. Follow the [AWS setup guide](infrastructure/terraform/README.md) to configure the AWS profiles, Terraform backend, and SSH key. Run `make` from the repository root to list the available commands.

After bootstrapping Kubernetes, use the [Flux setup guide](gitops/flux/README.md) to deploy the house-price predictor or migrate an existing deployment from Argo CD.

| Command | What it does |
| --- | --- |
| `make aws-profiles` | Generates the [shared AWS role profiles](infrastructure/terraform/README.md#2-set-up-the-project-roles-and-state-bucket) after you have a member account. |
| `make up` | Provisions or updates the AWS lab and starts the instances. Continue with the manual Kubernetes installation below. |
| `make status` | Shows instance states, private IPs, and the current jumpbox public IP. |
| `make web-tunnel` | Forwards local HTTP and HTTPS to the jumpbox over SSM-backed SSH. Defaults to `80:80 443:443`. |
| `make kube-tunnel` | Sets up the workstation lab kubeconfig and opens the [Kubernetes API tunnel](docs/10-configuring-kubectl.md#aws-workstation-access). |
| `make stop` | Stops all four instances and preserves Kubernetes data on EBS. EBS storage still incurs charges. |
| `make start` | Restarts the stopped instances with the same private IPs and disks. |
| `make destroy` | Prompts before deleting the lab and its root disks. Retains the bootstrap account, state bucket, and IAM roles. |
| `make validate` | Runs local Terraform checks and mocked lifecycle tests after provider initialization. |
| `make validate-live` | Checks connectivity and ingress after manual installation and the smoke test. |
| `make validate-recovery` | Stops and restarts the lab to verify connectivity, persistent data, and Terraform state. |

See the [validation prerequisites](infrastructure/terraform/README.md#validation) before running the live checks.

See [SSH hops and agent forwarding](infrastructure/terraform/README.md#ssh-hops-and-agent-forwarding) for a diagram of how your workstation, jumpbox, and private nodes connect.

Set up the [SSM-backed `jumpbox` alias](infrastructure/terraform/README.md#set-up-ssh-aliases) before running `make web-tunnel`. Override the space-separated `LOCAL_PORT:JUMPBOX_PORT` pairs with `make web-tunnel TUNNEL_PORTS='8080:80 8443:443'` if your workstation restricts or already uses ports 80 and 443.

## Labs

This tutorial requires four (4) ARM64 or AMD64 based virtual or physical machines connected to the same network.

* [Prerequisites](docs/01-prerequisites.md)
* [Setting up the Jumpbox](docs/02-jumpbox.md)
* [Provisioning Compute Resources](docs/03-compute-resources.md)
* [Provisioning the CA and Generating TLS Certificates](docs/04-certificate-authority.md)
* [Generating Kubernetes Configuration Files for Authentication](docs/05-kubernetes-configuration-files.md)
* [Generating the Data Encryption Config and Key](docs/06-data-encryption-keys.md)
* [Bootstrapping the etcd Cluster](docs/07-bootstrapping-etcd.md)
* [Bootstrapping the Kubernetes Control Plane](docs/08-bootstrapping-kubernetes-controllers.md)
* [Bootstrapping the Kubernetes Worker Nodes](docs/09-bootstrapping-kubernetes-workers.md)
* [Configuring kubectl for Remote Access](docs/10-configuring-kubectl.md)
* [Provisioning Pod Network Routes](docs/11-pod-network-routes.md)
* [Smoke Test](docs/12-smoke-test.md)
* [Cleaning Up](docs/13-cleanup.md)
