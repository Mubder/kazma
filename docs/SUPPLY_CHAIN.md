# Supply chain — verifying a Kazma release

> This page is published at [kazma.ai/docs/security/supply-chain/](https://kazma.ai/docs/security/supply-chain/) ([Arabic](https://kazma.ai/ar/docs/security/supply-chain/)).

Kazma is self-hosted. You run it on your own box, often against your own
vault, and it is allowed to touch your files, your shell and your repo. A
release you cannot verify is a release you are taking on trust, and "trust me"
is the one thing this project is not willing to ask for.

So every release artifact is **signed**, carries **build provenance**, and
ships an **SBOM**. This page is how you check all three. None of it requires
an account, a vendor, or a paid service.

---

## What a release contains

| File | What it is |
|------|------------|
| `kazma-<version>-py3-none-any.whl` | The wheel |
| `kazma-<version>.tar.gz` | The source distribution |
| `kazma-<version>.cdx.json` | CycloneDX 1.6 SBOM of the locked dependency set |
| `kazma-<version>-windows-setup.exe` | The Windows installer (from the release after 0.21.2), built from the source archive above |
| `SHA256SUMS` | Checksums for the files above |
| `*.sigstore.json` | A Sigstore bundle per artifact — the signature |

Provenance attestations are not files in the release; GitHub stores them and
`gh attestation verify` fetches them for you.

---

## Kazma is not on PyPI

Kazma ships through the GitHub releases of `KazmaAI/kazma` and the repository
itself, nowhere else. On PyPI the project holds `kazma`, `kazma-core` and the
names around them with reservations: version 0.0.1 of each, with no code, only
a page that sends the reader to the GitHub releases. Installing one installs
nothing, and no one else can publish under the name. Never install `kazma` (or
`kazma[...]`) by name from PyPI to get Kazma. Install an extra from your Kazma
folder (`pip install -e ".[web]"`, or Settings → Packages) and upgrade with
`kazma update`.

On an install made from a release wheel, `kazma update` reads the newest
release from the GitHub API, downloads its wheel from that release, and
installs it only when the file's SHA-256 matches the release's `SHA256SUMS`
and, where GitHub reports one, GitHub's own digest of the asset, and (since
2026-11) the wheel's Sigstore bundle verifies: chained to Sigstore, recorded
in its transparency log, over the wheel's SHA-256, and naming
`.github/workflows/release.yml` of `KazmaAI/kazma` run from `main` or a `v*`
tag (`kazma_cli/release_signature.py`). The checksums live in the same release
as the wheel, so whoever could change its files could change them too; the
signature cannot be made without running the release workflow here. A release
from 0.21.2 on without a bundle is not installed. v0.21.1 and older are
checked by their SHA-256 alone, and the command says so; a bundle one of them
does carry is still verified, never ignored. Otherwise it stops and names the
release page. Sigstore's root of trust comes from its TUF repository, read at
each check; without the network the copy on the machine is used, and the
check is never skipped. The wheel also carries the versions the release was
tested with (`kazma_cli/locked_versions.txt`, `uv.lock` exported by the
release workflow before it builds), so the same signature covers them; the
update installs exactly those versions. The Settings update check reads the
same release.
Until 2026-09-30 both asked PyPI, and `kazma update` then had pip upgrade
`kazma` by name.

**The next release must be published through `.github/workflows/release.yml`**
(Actions → Release → Run workflow, from `main`). That workflow is what signs
the files and attaches the `.sigstore.json` bundles; a release built and
uploaded by hand has none, and from 0.21.2 on `kazma update` refuses it on
every wheel install. The workflow signed v0.11.0; v0.12.0 to v0.21.1 were
published by hand without bundles, which is why the requirement starts after
them (`release_signature.SIGNED_FROM`). v0.21.2 (2026-11-12) is the first
release published by the workflow since, and its wheel passes the checks below.

### How the names are held {#pypi-names}

The names are `kazma`, `kazma-cli`, `kazma-core`, `kazma-gateway`,
`kazma-memory` (retired), `kazma-skills`, `kazma-tui` and `kazma-ui`
(`scripts/pypi_reserve.py`, which builds the reservations). All eight were
published on 2026-10-01: version 0.0.1 of each, a wheel and a source archive.
The workflow `.github/workflows/pypi-reserve.yml` uploaded them through PyPI
Trusted Publishing, so no PyPI token exists anywhere. It runs only by hand
(Actions → Reserve PyPI names), and without its "publish" box it only builds
and checks the packages.

PyPI accepts the first upload of a name only from a publisher registered for
it, and the publisher then stays with the project. To hold another name, add
it to the script's list (the gate in `tests/test_no_pypi_kazma.py` keeps that
list equal to Kazma's package names), then, on pypi.org, under Account →
Publishing → Add a new pending publisher → GitHub, register it with:

| Field | Value |
|---|---|
| PyPI Project Name | the name (`kazma`, then `kazma-cli`, …) |
| Owner | `KazmaAI` |
| Repository name | `kazma` |
| Workflow name | `pypi-reserve.yml` |
| Environment name | `pypi-` and the name (`pypi-kazma`, then `pypi-kazma-cli`, …) |

Each name has its own environment because PyPI keeps one configuration
pending for only one new project at a time. With the same environment for
every name, it accepts the first and refuses the rest: "A pending trusted
publisher matching this configuration has already been registered for a
different project name".

Then run the workflow with "publish" ticked and the new name in its "names"
box. Each name is uploaded in its own job, under its own environment, so a
name whose publisher is missing or does not match fails alone
("invalid-publisher"), and the run can be repeated for just that name. An
account holds at most three pending publishers at a time, which is why the
first eight went up in four rounds.

---

## 1. Provenance — was this built from this repo?

Set `VERSION` to the release number without the leading v. These examples use the
current repository. For releases through v0.22.1, use `Mubder/kazma` in the
verification commands to match the original signer.

```bash
gh attestation verify kazma-${VERSION}-py3-none-any.whl --repo KazmaAI/kazma
```

A pass means GitHub's transparency log agrees the file was produced by the
`Release` workflow in `KazmaAI/kazma`, from a specific commit, in a run you can
go and read. A file someone rebuilt, patched, or swapped in fails here — it
cannot be re-attested without write access to this repository.

---

## 2. Signature — Sigstore, keyless

The signing is **keyless**: there is no private key held by the maintainer, so
there is no key to leak, rotate, or lose. The identity being certified is the
GitHub Actions workflow itself, and the certificate is recorded in Sigstore's
public transparency log.

```bash
pip install sigstore

python -m sigstore verify github \
  --repository KazmaAI/kazma \
  --bundle kazma-${VERSION}-py3-none-any.whl.sigstore.json \
  kazma-${VERSION}-py3-none-any.whl
```

The explicit form, if you want to pin the exact identity rather than let the
`github` subcommand build it:

```bash
python -m sigstore verify identity \
  --cert-identity "https://github.com/KazmaAI/kazma/.github/workflows/release.yml@refs/heads/main" \
  --cert-oidc-issuer "https://token.actions.githubusercontent.com" \
  --bundle kazma-${VERSION}-py3-none-any.whl.sigstore.json \
  kazma-${VERSION}-py3-none-any.whl
```

The `@refs/...` suffix is the git ref the workflow ran from. The release
workflow is started by hand from `main`, so its bundles say
`@refs/heads/main` (v0.21.2's do, as v0.11.0's did); a run from a tag would
say `@refs/tags/v...`. Check the run if you are unsure which one applies.

---

## 3. Checksums

```bash
sha256sum -c SHA256SUMS
```

Weakest of the three on its own — a checksum file can be replaced alongside
the artifacts. It is worth running because `SHA256SUMS` is *also* signed, so
verifying its Sigstore bundle first makes the checksums meaningful.

---

## 4. The SBOM — what is actually in it

`kazma-<version>.cdx.json` is CycloneDX 1.6, generated from `uv.lock` rather
than from the build machine's environment. That distinction matters: it
describes the exact pinned set that `uv sync` installs for you, not whatever
the CI runner happened to resolve on the day. The generator itself is one
release too (`cyclonedx-bom==8.0.1`), as is every tool a workflow or build
script runs through `uvx` or `npx`: with no version they run whatever the
registry serves that day.

Feed it to whatever your organisation already uses. For a quick look:

```bash
# Component count and licences
python - <<'PY'
import json
d = json.load(open("kazma-0.23.0.cdx.json", encoding="utf-8"))
comps = d.get("components") or []
print(f"{len(comps)} components, CycloneDX {d['specVersion']}")
PY

# Known vulnerabilities, via any CycloneDX-aware scanner
grype sbom:kazma-0.23.0.cdx.json
trivy sbom kazma-0.23.0.cdx.json
```

---

## Rebuilding what is vendored

Seven third-party assets are committed rather than fetched, because the UI must
render on a box with no route to the internet:

- **CodeMirror 5** (MIT) — `kazma-ui/kazma_ui/static/vendor/codemirror/`.
  Rebuild with `python scripts/vendor_codemirror.py`; the pinned version lives
  in that script and in the `VERSION` file beside the bundle, and the script
  writes `vendored.json` (npm's integrity for the tarball, the SHA-256 of each
  file).
- **LiveKit browser client** (`livekit-client` 2.23.0, Apache-2.0) —
  `kazma-ui/kazma_ui/static/vendor/livekit/`, for Live duplex voice. Rebuild
  with `python scripts/vendor_livekit.py`, which checks the tarball against
  the integrity npm published; the version, source, integrity and SHA-256 of
  each file are in `vendored.json` beside it. It was loaded from a CDN,
  unpinned, until 2026-11-11.
- **Cytoscape.js** (`cytoscape` 3.35.1, MIT) —
  `kazma-ui/kazma_ui/static/vendor/cytoscape/cytoscape.min.js`, the Memory
  page's map. Rebuild with `python scripts/vendor_cytoscape.py`, which checks
  the tarball against the integrity npm published; `vendored.json` beside it
  records the version, source, integrity and the SHA-256 of each file
  (`cytoscape.min.js`: `01f8eb13651e2ab576d59b3757006707a916e460828707de37a34b40b7a0ff06`),
  and `tests/test_vendor_cytoscape.py` holds the files to it.
- **Alpine.js** (`alpinejs` 3.14.8, MIT) and **Mermaid** (`mermaid` 10.9.8,
  MIT) — `kazma-ui/kazma_ui/static/js/alpine.min.js` (npm's `dist/cdn.min.js`)
  and `static/js/mermaid.min.js` (npm's `dist/mermaid.min.js`), byte for byte.
  They stay where the pages load them; their records are
  `static/vendor/alpine/vendored.json` and `static/vendor/mermaid/vendored.json`.
  Neither npm package ships a LICENSE file: the records cite their
  `package.json`, which declares MIT.
- **IBM Plex Sans Arabic** (OFL) — `kazma-ui/kazma_ui/static/fonts/`.
- **IBM Plex Mono** (OFL, the same licence text as `OFL-IBM-Plex.txt`) —
  `kazma-ui/kazma_ui/static/fonts/IBMPlexMono-{Regular,Bold}.woff2`, the web UI's
  code face, unchanged from IBM's repository (`github.com/IBM/plex`,
  `packages/plex-mono/fonts/complete/woff2`, taken 2026-12-11; git blob
  `8bdb4c4b3f8f` Regular, `6200c4928ec2` Bold). `tests/test_ui_font_stacks.py`
  fails the build if a face the stylesheets name is not shipped.

Settings -> Packages lists the browser libraries from these records
(`kazma_ui/browser_libraries.py`): name, version, licence and what each is
for. `tests/test_browser_libraries_recorded.py` fails the build if a page
loads a library with no record, or a record names a file that is missing or
not the bytes recorded (SHA-256 with LF line ends, so a Windows checkout reads
the same).

`tests/test_editor_assets_offline.py` fails the build if any template starts
loading remote script or stylesheets again, `tests/test_vendor_livekit.py` if
any page script does, and the pages' Content-Security-Policy refuses a script
from another host in the browser.

---

## The Windows installer's signature {#windows-signing}

The installer is built in the release workflow's `windows-installer` job from
the source archive the `build` job made (`scripts/windows_installer/build.py`
reads it with the updater's own rules), then checksummed, attested and
Sigstore-signed with the other files. Windows itself checks a different
signature (Authenticode). One shared step adds it,
`.github/actions/sign-windows-installer`, with the service the repository
variable `KAZMA_WINDOWS_SIGNING` names:

| `KAZMA_WINDOWS_SIGNING` | Service | Publisher Windows shows |
|---|---|---|
| (unset) | none: the installer is published unsigned and the run says so | none |
| `signpath` | SignPath Foundation (free for open-source projects) | SignPath Foundation |
| `ssl-com` | SSL.com eSigner (a paid IV or OV certificate) | the certificate's own name |
| `artifact-signing` | Microsoft Artifact Signing (not offered in Kuwait) | the validated name |

Any other value fails the job before anything is sent. With a service set,
the job fails unless Windows reads the signature as valid and timestamped.
**Moving from one service to another** is that one variable and the new
service's secrets and variables below; nothing in the workflow changes, and
the old service's secrets can stay. Kazma's updates do not depend on any of
it: `kazma update` checks each release by its Sigstore signature.

**SignPath** (`signpath`), once the SignPath Foundation has accepted the
project:

1. In SignPath: the project (its slug), a signing policy for releases, the
   artifact configuration that signs the one `.exe` the job uploads (or the
   project's default), and GitHub connected as the trusted build system for
   `KazmaAI/kazma`. A CI user with the *submitter* role and its API token.
2. In the repository's settings, **Secret**: `SIGNPATH_API_TOKEN`.
   **Variables**: `SIGNPATH_ORGANIZATION_ID`, `SIGNPATH_PROJECT_SLUG`,
   `SIGNPATH_SIGNING_POLICY_SLUG`, `SIGNPATH_ARTIFACT_CONFIGURATION_SLUG`
   (empty for the project's default), and `KAZMA_WINDOWS_SIGNING` =
   `signpath`.
3. Signed releases carry the line SignPath Foundation's terms ask for:
   "Free code signing provided by SignPath.io, certificate by SignPath
   Foundation".

**SSL.com** (`ssl-com`), once an IV or OV code signing certificate is
enrolled in eSigner:

1. In SSL.com: the certificate's eSigner credential ID, and the one-time-code
   (TOTP) secret shown when eSigner is set up for automated signing.
2. In the repository's settings, **Secrets**: `SSL_COM_USERNAME`,
   `SSL_COM_PASSWORD`, `SSL_COM_CREDENTIAL_ID`, `SSL_COM_TOTP_SECRET`.
   **Variable**: `KAZMA_WINDOWS_SIGNING` = `ssl-com`.

**Artifact Signing** (`artifact-signing`), once the account and its identity
validation are done:

1. In Azure: an **Artifact Signing account** and a **certificate profile**
   (Public Trust), and an **app registration** given the role *Artifact
   Signing Certificate Profile Signer* on that profile.
2. On the app registration, a **federated credential** for GitHub Actions:
   organization `KazmaAI`, repository `kazma`, entity *Branch*, branch `main`
   (the release workflow is dispatched from `main`). No client secret.
3. In the repository's settings, **Secrets**: `AZURE_SIGNING_CLIENT_ID`,
   `AZURE_SIGNING_TENANT_ID`, `AZURE_SIGNING_SUBSCRIPTION_ID`. **Variables**:
   `AZURE_SIGNING_ENDPOINT` (the account's region endpoint, for example
   `https://weu.codesigning.azure.net`), `AZURE_SIGNING_ACCOUNT`,
   `AZURE_SIGNING_PROFILE`, and `KAZMA_WINDOWS_SIGNING` = `artifact-signing`.

**Testing a service before switching it on.** The manual workflow
`windows-signing-test.yml` (Actions -> Windows signing test -> Run workflow)
signs a tiny program built in the run, never a release file, with the same
shared step in its test environment, and publishes nothing; the signed
program is kept for three days. A test signature chains to a test root
Windows does not trust, so the test checks that a signature and a timestamp
are there, not that Windows trusts them.

- SSL.com's eSigner sandbox: **Secrets** `SSL_COM_TEST_USERNAME`,
  `SSL_COM_TEST_PASSWORD`, `SSL_COM_TEST_CREDENTIAL_ID`,
  `SSL_COM_TEST_TOTP_SECRET`, from a sandbox account or SSL.com's published
  eSigner demo credentials (the EV code signing test certificate).
- SignPath's test-signing policy: the SignPath secret and variables above,
  with **Variables** `SIGNPATH_TEST_SIGNING_POLICY_SLUG` and
  `SIGNPATH_TEST_ARTIFACT_CONFIGURATION_SLUG` (empty for the default).

## What this does not prove

Worth saying plainly, because a supply-chain page that oversells is worse than
none at all.

- **Not reproducible builds.** Provenance proves *who* built the artifact and
  from which commit. It does not let you rebuild it independently and get a
  byte-identical result. That is a larger piece of work and is not claimed.
- **Provenance is not a code review.** It proves the artifact came from this
  repository. It says nothing about whether the code in that repository is
  good, safe, or free of bugs. Read it; that is why it is open.
- **The SBOM lists dependencies, not vulnerabilities.** It is an input to a
  scanner, not a clean bill of health.
- **Sigstore's log is public.** Verifying leaks nothing, but the fact that a
  release exists is public information by design.
