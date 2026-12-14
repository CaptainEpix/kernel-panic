# Judge deployment assessment

## Recommendation

Submit the local application and the read-only recorded demo. The existing licensed Windows and VMware path provides genuine native gameplay and repeatable verification. A static recording preview is ready to export. Public native execution requires a separate service design, review, and licensing decision and is deferred.

## QEMU and the competition target requirement

The rules include Windows host tooling as an eligible project type and ask build instructions to specify the QNX version, target (hardware or QEMU), and toolchain. Our verified target is specifically QNX 8.0.0 x86-64 on a one-vCPU VMware Workstation guest, cross-compiled with QNX SDP 8.0.0 and `qcc -Vgcc_ntox86_64`. Do not treat VMware as fulfilling the hardware-or-QEMU wording without organizer clarification. The owner can seek clarification or demonstrate a supported QEMU/hardware configuration before advertising it. [Official competition rules](https://qnx.devpost.com/rules)

QNX publishes an x86-64 Quick Start Target Image for QEMU on Ubuntu 22.04 and 24.04. QNX Software Center identifies it as `com.qnx.qnx800.quickstart.qemu`. Its Ubuntu guide documents prerequisites, unpacking the image, and launch. QNX also documents generating x86-64 QEMU targets on Ubuntu with `mkqnximage`. Use a separately acquired licensed image, provision one guest CPU, keep networking private, verify `uname -p` and SSH host keys, and then follow the existing-target smoke test. Use the image's documented network configuration or private host-forwarding with an explicitly configured SSH port. The game transport is SSH/SCP and does not require VMware lifecycle management. Whether the image exposes the necessary privileges and services must be verified on that image. No executor change is planned. QEMU, its proposed single-CPU setup, and physical targets were untested in this phase. [QSTI for QEMU](https://qnx.com/developers/docs/qnxeverywhere/com.qnx.doc.target_images/topic/qsti_qemu/about.html) · [Get the QEMU image](https://qnx.com/developers/docs/qnxeverywhere/com.qnx.doc.target_images/topic/qsti_qemu/getting_started.html) · [Image generator support matrix](https://www.qnx.com/developers/docs/8.0/com.qnx.doc.neutrino.utilities/topic/m/mkqnximage.html)

## Hosted recorded preview

Build the static preview from the checkout root. The export contains the same viewer as **Launch-Demo.cmd**, with six recorded cases. It includes the recorded events and their verified provenance. It excludes designs, profiles, private configuration, generated game audio and gameplay API routes.

```powershell
python scripts/export_recorded_demo.py .local/preview/kernel-panic
python -m http.server --bind 127.0.0.1 --directory .local/preview 8000
```

Open [the local repository-subpath preview](http://127.0.0.1:8000/kernel-panic/). The viewer loads scripts, styles and recordings relative to that directory. The same export is suitable for the proposed [GitHub Pages preview](https://captainepix.github.io/kernel-panic/) after owner approval.

After publication approval, fast-forward the reviewed candidate to `main` without a release tag. In GitHub open **Settings → Pages**, and under **Build and deployment** select **GitHub Actions**. Then open **Actions → Deploy recorded judge preview → Run workflow**, select **main**, and confirm **Run workflow**. The [workflow](../.github/workflows/recorded-preview.yml) runs only by manual dispatch and publishes only the allowlisted export. Compare the deployment's commit to the approved SHA and test the URL without signing in before adding it to the submission. Pages is not enabled by preparing the workflow. [GitHub Pages publishing setup](https://docs.github.com/en/pages/getting-started-with-github-pages/configuring-a-publishing-source-for-your-github-pages-site)

## Native workstation exposure review

The local Python server binds to `127.0.0.1`. It checks Host and Origin, validates JSON with a 32 KiB maximum, checks campaign gates, and uses an in-process single native job manager with exact-ID cleanup. It has no authentication, session-based authorization, independent tenant profiles, or internet-oriented connection/rate controls. A reverse proxy that rewrites headers to loopback would not provide those missing controls. Keep this server's listener private. See [the actual route handlers](../scripts/frontend.py).

| Current routes | Hosted authorization needed |
| --- | --- |
| `GET /`, `/campaign`, `/construction`, `/completion`, allowlisted CSS and JS | Serve static assets separately. A protected completion route needs the requesting player's current authoritative completion. |
| `GET /api/audio`, `/audio/{file}` and `/api/health` | Keep audio within verified asset distribution rights. Public health responses should reveal only coarse liveness. Keep readiness and target details on a protected admin plane. |
| `GET /api/campaign`, `/api/assignments/{id}`, `/api/v2/assignment`, `/api/v2/assignments/{id}`, `/api/v2/progress`, `/api/solutions/{id}` | Bind assignment access, campaign state and saved designs to the authenticated principal, with server-side gates. |
| `GET /api/recordings`, `/api/recordings/{id}`, `/api/v2/results/latest`, `/api/v2/results/{id}`, `/api/v2/records/{id}/{metric}`, `/api/jobs/current`, `/api/jobs/status`, `/api/jobs/{id}` | Confirm ownership before data lookup or disclosure. Serve only the curated public subset anonymously. |
| `GET /api/target` | Replace external output with a coarse service-ready flag. Raw target identity and network details belong to administration. |
| `POST /api/solutions/{validate,save,reset}`, `/api/v2/{validate,save,reset}` | Require authenticated ownership and CSRF protection. Enforce storage quotas and bounded schemas. Scope destructive draft or progress operations to their owner. |
| `POST /api/run`, `/api/certify`, `/api/v2/run`, `/api/v2/certify`, `/api/cancel` | Require authenticated ownership and CSRF protection, job provenance and ownership, server-approved workloads, queue/rate quotas, and owner-only cancellation. Certify only from full valid native evidence and verified cleanup. |

There is no published HTTP VM-management endpoint. Keep VM lifecycle commands, compiler access, recovery commands, licensing and SSH keys on the internal worker side. The game uses declarative workloads. Preserve server-side payload and opcode validation and keep arbitrary code and shell access outside the interface.

A restricted HTTPS gateway plus a dedicated Windows executor and a separately licensed private guest is the lowest-risk prototype once authorized, because that is the verified host build path. UnRAID could run the gateway or a separately isolated guest later. A Linux-native UnRAID executor changes the compiler/host verification requirements. A Windows worker must be dedicated to the service and must never be the owner's workstation or use the owner profile.

Before any public pilot, design authenticated per-player persistence and artifact namespaces, a bounded queue with one job per target, per-user request and job quotas, and time-outs at the proxy and worker. Let the gateway reach only the intended application service. Let only the worker reach the guest SSH port over a private segment with restricted egress. Deny all other calls to the guest, hypervisor and home infrastructure. Keep job state and exact-ID cleanup ownership durable across restarts. After unverified cleanup, stop admitting jobs on that target and require exact-ID recovery. Test unrelated job cancellation, cross-account reads/writes, rate limits, timeout, cleanup failure and recovery before release.

Keep HTTPS termination, sanitized operational logs and retention controls, generic external errors, and private readiness checks separate from gameplay. The emergency procedure should be able to close admission at the gateway, then drain or cancel owned jobs, verify cleanup, and isolate the dedicated worker and guest without affecting household services. No production UnRAID, router, DNS, firewall, proxy, or tunnel changes were made.

## Licensing and submission

Historical playback and execution of new third-party workloads are different distribution arrangements. Public native service rights under the owner's individual QNX license have not been established. Obtain the owner's documented confirmation of the applicable arrangement and separate deployment authorization after an isolation/security review. No external party was contacted. Do not advertise a hosted deployment in the submission unless it exists and has been verified. Record the committed source and any approved deployment identity before submission, and check the competition rules before changing the submitted functionality during judging. [QNX licensing options](https://qnx.software/en/developers/get-started/qnx-everywhere/licensing) · [Official competition rules](https://qnx.devpost.com/rules)
