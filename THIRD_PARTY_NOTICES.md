# Third-party notices and distribution boundaries

The KERNEL PANIC source bundle does not include third-party runtime packages,
QNX SDK files, VMware files, licenses, target images, or generated native
executables.

| Item | Use | Distribution and license note |
|---|---|---|
| Python standard library | Host automation, evaluator, local HTTP service, and tests | Included with the Python installation; no extra Python package is required. |
| QNX SDP 8.0 and QNX target | Cross-compilation and native gameplay | Must be acquired and licensed directly by the evaluator. This project does not grant QNX rights or redistribute QNX software. |
| VMware Workstation | Tested Windows virtual-machine target | Must be acquired separately under VMware's current terms; not bundled. |
| Windows OpenSSH / OpenSSH client | SSH/SCP target transport | Supplied by Windows or installed separately; no SSH client is bundled. |
| Browser | Local graphical workstation | Uses the evaluator's installed browser; no browser code or web service is bundled. |
| Node.js | Optional JavaScript regression tests | Installed separately for development. |
| FFmpeg | Optional development-time review-video encoding | Not required at runtime and not bundled. |

The MIT license covers KERNEL PANIC’s original source, assets and documentation.
QNX, VMware, Windows and other separately supplied products retain their own
terms. Obtain any proprietary software and applicable licenses from their providers.
[MIT License](LICENSE) · [QNX licensing guidance](https://qnx.software/en/developers/get-started/qnx-everywhere/licensing)
