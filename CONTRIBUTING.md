# Contributing

Thanks for helping improve TaskbarZones.

## Before opening a pull request

- Run the regression suite with `venv\Scripts\python.exe -m unittest discover -s tests` and the isolated UI checks with `venv\Scripts\python.exe tools\selftest.py`. Both use temporary settings.
- To test actual Windows minimisation on an interactive desktop, run `venv\Scripts\python.exe tools\check_minimize.py`. It only minimises its own fixture windows. Report display count and scaling along with results.
- Keep `.bat` files **pure ASCII with CRLF line endings**. `cmd.exe` decodes batch files with the OEM codepage and non-ASCII text breaks parsing.
- Never commit `config.json`, `config.json.bak` or `logs/`. They contain machine-specific paths, installed application names and window titles.
- Keep desktop captures, window titles and personal settings out of the repository and issues. Documentation images in `docs/screenshots/` must show isolated app widgets with the built-in layout. Review the pixels and PNG metadata before updating the approved hashes in `tools/release_audit.py`.
- Keep `README.md` and `README.zh-CN.md` in sync: same section order, same feature claims.

- For graphics work run the additional checks in [RELEASING.md](RELEASING.md). Use the composition and stability fixtures for graphics changes. Keep submitted frames, sampled frames and hardware scan-out measurements separate.
- Update the local checklist whenever a configurable effect is added, removed or renamed.

## Style

- Describe boundaries explicitly. Say what the tool cannot do rather than implying full taskbar replacement.
- Use synthetic application names in examples. Avoid real product names, usernames and local drive letters.
- Prefer small, focused changes. Win32 and AppBar behaviour is sensitive to screen layout and DPI.

## Reporting bugs

Report the Windows version, display count and scaling, steps to reproduce, and expected behavior. Use a synthetic example with placeholder paths. Keep personal configurations, logs and screenshots private. For security problems, follow [SECURITY.md](SECURITY.md) instead.
