# TaskbarZones 1.0 build and verification

[简体中文](RELEASING.md) · [Privacy](PRIVACY.md)

The reference build uses Windows x64, CPython 3.12.16, PySide6-Essentials 6.12.0 and PyInstaller 6.22.3. The product label is 1.0. Windows numeric resources are 1.0.0.0. The configuration schema is version 2.

## Run isolated checks

Use the source kit in its default language, zh-CN. Create a virtual environment with `setup_env.bat`. Run these commands in the source directory. The localization suite exercises the English interface in a separate process.

```bat
venv\Scripts\python.exe -m unittest discover -s tests -v
venv\Scripts\python.exe tools\selftest.py
venv\Scripts\python.exe tools\check_recovery.py
venv\Scripts\python.exe tools\check_motion.py --offscreen
```

The recovery test uses a separate process and temporary state to simulate shutdown, failure and manual intervention. It keeps the real taskbar settings intact. UI tests use synthetic windows and temporary settings. The interactive checks below require an available Windows desktop. Use a test session and leave the fixture windows open until each test finishes.

```bat
venv\Scripts\python.exe tools\check_motion.py
venv\Scripts\python.exe tools\check_motion.py --dark
venv\Scripts\python.exe tools\check_minimize.py --require-gpu
venv\Scripts\python.exe tools\check_minimize.py --dwm
venv\Scripts\python.exe tools\check_desktop.py --require-gpu
venv\Scripts\python.exe tools\check_settings.py 0
venv\Scripts\python.exe tools\check_curve.py
venv\Scripts\python.exe tools\check_relay.py
venv\Scripts\python.exe tools\check_composition.py
venv\Scripts\python.exe tools\check_stability.py --long
```

- Check each tab on its first frame and after resizing. Exercise save, cancel and restore. Check menus, search, tooltips and keyboard focus in both languages.
- GPU checks need local D3D11, DWM and graphics capture support. Compare submissions, composition samples and sampling intervals separately. Hardware display output requires separate measurement. The relay and composition tools sample synthetic test surfaces.
- Test display reconnection, mixed scaling, abrupt termination and recovery on suitable hardware. Process-level scaling overrides leave system DPI unchanged. Stability checks track window handles and graphical resources during repeated transitions.

## Package locally

Start with a reviewed, clean Git commit containing only the source kit. The ZIP omits Git history. If working from that ZIP, create a fresh local repository and commit the reviewed files before building. Keep the source marker at zh-CN. The build refuses to overwrite an existing release folder.

```bat
venv\Scripts\python.exe -m pip install PySide6-Essentials==6.12.0 PyInstaller==6.22.3
venv\Scripts\python.exe tools\build_release.py
```

Render documentation images from isolated app widgets using the built-in layout. Check every image and its PNG metadata before updating the approved SHA-256 values. The builder checks these hashes, the source allowlist, both examples, archive names, metadata, local paths, credential patterns, embedded Python modules and dependency bytes. It creates a shared source ZIP and English and Simplified Chinese portable ZIPs in `dist/1.0-public/`. The portable editions differ in `language.txt` and `config.example.json`. The builder normalizes ZIP metadata and preserves upstream notices and shared libraries.

Verify all three SHA-256 hashes, unpack separately and rerun the source tests. Check file versions, Qt plugins, translations and offline help. On a dedicated desktop test first launch, settings generation, a second launch, minimize and restore, clean exit, restart and migration. Check that fresh settings match the example in each edition. This build is unsigned. The local build process performs no online publication.

## Windows verification and signing

The source tree contains a manual GitHub Actions workflow in `.github/workflows/windows-release.yml`. Run **Windows release verification** on the public main branch with **Request signing** left off. It downloads a SHA-256 pinned CPython distribution and verifies the Windows wheels in `tools/requirements-windows.lock`. It runs the test suite and audits both portable archives plus the source ZIP. The summary records the executable hash. This mode stores no build artifact, uses no signing secret and makes no release.

To repeat the candidate checks with the same clean Windows x64 interpreter, run the following commands in a fresh checkout before changing any settings.

```bat
python -m pip install --only-binary=:all: --require-hashes -r tools/requirements-windows.lock
python -m unittest discover -s tests -v
python tools/build_release.py
python tools/prepare_signing.py
```

Review the [Code signing policy](CODE_SIGNING.md). Only after formal acceptance, enable multi-factor authentication for both services, restrict the SignPath GitHub App to this repository, and link the hosted GitHub build system to the approved project. In SignPath import `tools/signpath-artifact.xml`, require manual approval and restrict the submitter to submitting requests. The default ZIP sent by the upload action contains one file at the root.

Configure a protected GitHub environment named `signpath-release` for reviewed main-branch builds. Store the submission token as the environment secret `SIGNPATH_API_TOKEN`. Set the environment variables `SIGNPATH_ORGANIZATION_ID`, `SIGNPATH_PROJECT_SLUG`, `SIGNPATH_SIGNING_POLICY_SLUG` and `SIGNPATH_ARTIFACT_CONFIGURATION_SLUG` from the approved account. Keep the repository variable `SIGNPATH_FOUNDATION_ENABLED` unset until all checks are complete. With that variable set to `true`, the owner can start a run with the signing input selected. Check the exact commit, version and unsigned executable hash in the run and in SignPath before approval.

The signed output is a review artifact only. Verify the signed payload against the unsigned input, rebuild the two portable archives with that verified executable, update documentation and checksums, and rerun release checks before publishing under a fresh version. The workflow never updates GitHub Releases. See [SignPath GitHub integration](https://docs.signpath.io/trusted-build-systems/github) and [artifact configuration](https://docs.signpath.io/artifact-configuration/reference).
