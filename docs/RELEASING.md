# Releasing and maintaining PRIVIA

Everything here runs on free infrastructure: GitHub Actions standard runners are
free for public repositories, and GitHub Pages hosts the website for free. No
paid service is involved unless you add code-signing certificates.

## Versions

The version lives in five files. Keep them identical with:

```bash
python scripts/version.py show
python scripts/version.py set 1.0.1     # rewrites all five, plus package-lock.json
python scripts/version.py check --tag v1.0.1
```

Use semantic versioning. A tag with a suffix (`v1.1.0-beta.1`) becomes a
pre-release.

## Cutting a release

```bash
python scripts/version.py set 1.0.1
# write docs/releases/v1.0.1.md (copy docs/releases/TEMPLATE.md)
git commit -am "Release 2.0.0"
git tag v2.0.0
git push origin main v2.0.0
```

The **Release** workflow then:

1. checks the tag matches every version file,
2. on macOS (Apple Silicon and Intel), Windows and Linux: freezes the backend
   with PyInstaller, smoke-tests the frozen binary (start-up, token, migrations,
   Host check, clean exit), builds the Electron app and its installers with
   electron-builder (`apps/desktop/electron-builder.config.cjs`), and names them
   `PRIVIA-<version>-<platform>.<ext>`,
3. creates a **draft** GitHub Release with all installers and `SHA256SUMS.txt`.

Download the drafts, install at least one, then press **Publish release**. The
website's download buttons point at the newest *published* release only.

To rebuild an existing tag, run the workflow manually (Actions → Release → Run
workflow) and enter the tag. If a release for that tag already exists, the
workflow replaces its installers and leaves its text and state alone.

**Test-build first (dry run):** Actions → Release → Run workflow, tick
**Dry run**, leave the tag empty. It builds and tests all installers from the
chosen branch and publishes nothing; the installers are kept as workflow
artifacts for 14 days.

Every build starts the backend from inside the finished macOS app and checks
the app's signature (`codesign --verify --deep --strict`), so a packaging or
signing problem fails the build instead of reaching users.

**Without a terminal:** on GitHub, open **Releases → Draft a new release**, type
the new tag (for example `v2.0.0`), target `main`, tick **Set as a pre-release**
and publish. Creating the tag starts the Release workflow, which attaches the
installers to that release. When they are there, untick pre-release.

## Code signing (optional, paid)

Unsigned builds work, but macOS and Windows warn on first launch.

**macOS** (Apple Developer Program, about USD 99 a year). Add these repository
secrets and the workflow signs and notarizes automatically:

| Secret | Value |
|---|---|
| `APPLE_CERTIFICATE` | base64 of your "Developer ID Application" `.p12` |
| `APPLE_CERTIFICATE_PASSWORD` | the `.p12` password |
| `APPLE_SIGNING_IDENTITY` | e.g. `Developer ID Application: Your Name (TEAMID)` |
| `APPLE_ID`, `APPLE_PASSWORD`, `APPLE_TEAM_ID` | Apple ID, app-specific password, team id, for notarization |

The app and its backend are signed with the hardened runtime, which
notarization requires. `apps/desktop/packaging/entitlements.mac.plist` grants
the exceptions that are needed: JIT for Electron's JavaScript engine, the
microphone for voice, and disabled library validation for the backend
(PyInstaller unpacks Python's libraries at start, and library validation would
refuse them). Keep that file when you add signing secrets.

Without them, macOS builds are ad-hoc signed (required for Apple Silicon to run
them at all) and users approve the first launch in System Settings.

**Windows**: an OV or EV code-signing certificate from a commercial authority.
electron-builder signs with it when `CSC_LINK` and `CSC_KEY_PASSWORD` (or
`win.signtoolOptions`) are set; this is not wired up yet. Until then SmartScreen
shows a warning.

Never commit certificates, passwords or API keys. The CI secret scan (gitleaks)
and a tracked-file check fail the build if one appears.

## Website

`site/` is a static page deployed by the **Website** workflow on every push to
`main` that touches it. One-time setup: **Settings → Pages → Build and
deployment → Source: GitHub Actions**. The site is then at
`https://<owner>.github.io/<repo>/`.

Update the screenshots in `site/assets/` when the interface changes; they are
WebP files of about 30–50 KB.

## Continuous integration

**CI** runs on every push and pull request: ruff, black, mypy and the Python
suite on 3.10 to 3.13 (Linux) and 3.12 (macOS, plus Windows as non-blocking),
ESLint, tsc, Prettier, Vitest and a production build of the UI, a packaged
build of the Electron shell, bandit, pip-audit, npm audit and gitleaks, and a
clean-install test with no network.

Locally, `make check` runs the Python and UI parts.

## Runner and platform notes

- macOS Intel builds use `macos-15-intel`, GitHub's last Intel runner. GitHub
  plans to retire it in 2027; after that, ship Apple Silicon only or build a
  universal binary.
- Linux builds run on Ubuntu 22.04 so the result runs on older distributions
  (glibc 2.35+). The `.rpm` needs `rpmbuild` (`apt-get install rpm`).
- If a runner label stops working, check GitHub's runner images list and update
  `.github/workflows/release.yml`.

## Dependency updates

- Python: bump ranges in `pyproject.toml`, run `make check`.
- UI: `npm outdated`, update, run `npm test && npm run build`.
- Electron: update `electron` and `electron-builder` together, then run
  `npm run app` and a release dry run. Electron versions are supported for
  about 8 months; stay on a supported major.
