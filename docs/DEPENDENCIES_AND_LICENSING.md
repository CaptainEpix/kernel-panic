# Dependency and licensing inventory

Inventory reviewed for the December 14, 2026 release candidate. Versions below were observed on the tested
Windows development host; machine-specific executable paths, account names,
private IP addresses, and VM locations are intentionally omitted.

| Dependency | Observed/tested state | Release handling |
|---|---|---|
| Windows host | Windows 10 22H2, build `19045`, AMD64 | Tested configuration; other Windows releases are unverified. |
| QNX SDP / `qcc` | QNX SDP 8.0.0; compiler target `gcc_ntox86_64`; toolchain GCC 12.2.0 | Installed and used for native QNX builds. The SDK and license are evaluator-provided and not bundled. |
| QNX target | QNX 8.0.0, x86-64; one vCPU and 1024 MiB guest memory | VMware Workstation, private host-only network, SSH/SCP. No image or VM disk is bundled. |
| QNX `mkqnximage` | SDP-installed utility; VMware/x86-64 options verified | Used to create the development target; not redistributed. |
| VMware Workstation Pro | 26.0.1, build 25688693 | Separately acquired; no installer or VM files are bundled. |
| Python | 3.12.10 | Host application and tests use the standard library only; Python 3.10+ is the documented target. |
| Git | 2.51.0.windows.1 | Optional for cloning and development. |
| OpenSSH client | Windows OpenSSH 9.5p2 / LibreSSL 3.8.2 | SSH/SCP are required only for native target transport and are not bundled. |
| Browser | Microsoft Edge 158.0.4370.61 used for review | Any supported modern browser should render the local UI; other browsers were not separately verified. |
| Node.js | JavaScript syntax and regression tests | Not required to install or play. |
| FFmpeg | Development-time review capture only | Not required at runtime and not bundled. The specific build's license was not relied on for game distribution. |
| QEMU | Not installed or used on this Windows host | Not a release dependency. QEMU/QSTI compatibility is unverified. |

The application has no JavaScript package manager, external web service, or
third-party Python runtime dependency. The system fonts are supplied by the
host. The source bundle contains original project files, schemas, a small allowlist of native results, and separately governed in-game audio. QNX runtime and SDK files are acquired separately.

## License scope

The MIT license covers the original software and documentation. The integrated music and effects are documented in [Asset licenses](../ASSET_LICENSES.md). QNX and VMware components
are separately acquired under their applicable terms. Keep target configuration
and keys in a private location, such as ignored `.local/` or an external path.
[MIT License](../LICENSE) Â· [Third-party notices](../THIRD_PARTY_NOTICES.md)
