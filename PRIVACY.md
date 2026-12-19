# TaskbarZones 1.0 privacy guide

**Share only an original release ZIP.** A directory used to run the app can contain private paths, icons, display preferences and recovery data. Treat exported settings as personal backups.

## What comes in the archive

Both editions start with Favorites, Tools and System. The six shortcuts point to built-in Windows components. The optional workspace templates reuse those targets. Defaults use Windows variables and protocols, with no custom icon data, launch arguments or display identity. Portable editions include the program, dependencies, examples, guides and licenses. The shared source kit also contains code, build tools and tests. Release archives exclude developer settings, logs, personal shortcuts, revision history and repository data.

## What the app can create

| Location | Purpose and handling |
| --- | --- |
| `config.json` | Saves names, paths, launch arguments, icons, workspaces and preferences. Selecting a display stores an identity digest. Keep passwords and tokens out of launch arguments. |
| `config.json.bak` and `config.json.invalid` | Hold the previous valid settings or preserved unreadable data. Older content can remain after you edit the active file. |
| `config.json.taskbar-owner` | Holds recovery state when the app controls Windows taskbar auto-hide. Keep it private. The app normally removes it on exit. |
| `logs/error.log` | Startup failures can record an error category and application module, function and line. This version omits exception messages, local variables and full paths. Existing logs may contain older entries. |
| Windows Startup folder | Enabling Start at sign-in creates `TaskbarZones.vbs` with the installation path. Turn this option off in the tray before removing the app. |
| Browser local storage | The offline checklist remembers selected action IDs. Clear removes the selection. The checklist does not save search terms. Copy writes the selected text to the clipboard on request. |

## Windows and network access

Local window grouping and switching use titles, process paths, state, position and display information. Previews and Genie transitions use window content temporarily. Normal operation saves no desktop video or window images. Unavailable or protected content has a fallback.

A fresh installation starts only with the built-in defaults. Import taskbar pins reads your local pins. Migrating older settings that lack workspaces may match existing entries, taskbar pins, Start menu items, top-level desktop shortcuts and some registered apps for the extra workspaces. Review paths, launch arguments, icons and system options in the draft before saving an import.

The app includes no telemetry, cloud sync or model calls. Opening reference links, accessing network paths, launching other apps or installing source dependencies can involve network access. The app does not send reports, logs or configuration files automatically.

## Verification and support

Compare SHA-256 values with the release manifest. The build is unsigned. Obtain the ZIP and manifest from a trusted source. Use synthetic names and paths when reporting a problem. Keep real settings, raw screenshots and window titles private.

[Quick start](QUICKSTART.txt) · [简体中文](PRIVACY.zh-CN.md)
