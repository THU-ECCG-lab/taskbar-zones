# TaskbarZones 1.0 for Windows

[简体中文](README.zh-CN.md) · [Quick start](QUICKSTART.txt) · [Interaction checklist](docs/Interactions.html) · [Privacy](PRIVACY.md) · [Changes](CHANGELOG.md) · [Code signing policy](CODE_SIGNING.md)

Group apps by task, switch windows from a preview and drag a label to move a whole zone. Research, stocks, programming and everyday workspaces keep their own zones and shortcuts. Appearance and system preferences are shared. Choose `TaskbarZones-1.0-en-US-windows-x64.zip` for English or `TaskbarZones-1.0-zh-CN-windows-x64.zip` for Simplified Chinese. Both editions have the same features.

## Screenshots

<p align="center">
  <img src="docs/screenshots/en-US/bar.png" width="530" alt="Dark bar with Favorites, Tools and System and six built-in Windows apps">
</p>

The bar starts at the bottom of the primary display. Click a zone label to fold its icons into a pill, then click again to expand.

| Zones and apps | Full-window Genie |
| :---: | :---: |
| ![Zones and apps with File Explorer and Notepad in Favorites](docs/screenshots/en-US/zones.png) | ![Custom motion controls with a 320 ms Genie transition and GPU rendering preferred](docs/screenshots/en-US/motion.png) |

<details>
<summary>View workspaces, search and appearance settings</summary>

Press `Ctrl + Alt + Space` to search the active workspace.

| Workspaces and backups | App search |
| :---: | :---: |
| ![Default and four built-in workspace templates with export and restore controls](docs/screenshots/en-US/workspaces.png) | ![Search results for the six built-in apps in the default workspace](docs/screenshots/en-US/search.png) |

**Appearance and themes**

![Four themes, icon sizing, zone labels and handle styles in Appearance](docs/screenshots/en-US/appearance.png)

</details>

## Choose a language

Keep each edition in its own folder. Exit the other instance from the tray before starting a different edition. The language marker next to the executable, `language.txt`, contains `en-US` or `zh-CN`. The source package defaults to Chinese. Change the marker to `en-US` before the first run for English. Existing workspace, zone and shortcut names stay as saved. Native file pickers can use the Windows display language.

## Install and upgrade

The **Windows 10/11 x64 portable build** includes Python and Qt. Extract the complete folder into a writable location, keep `_internal` beside the executable and run `TaskbarZones.exe`. This build is unsigned. Compare the ZIP with the accompanying SHA-256 manifest before running it.

1. Exit the old instance using its tray menu. Keep separate copies of `config.json` and `config.json.bak`.
2. Copy the old `config.json` beside the new executable. On first launch the app migrates apps, order, display preference and timing. An unnamed legacy layout becomes My zones in English. Named workspaces retain their names. The last valid file is backed up as `config.json.bak`. Later saves rotate this backup.
3. To roll back, exit the new app and start the old one in its original directory using the pre-upgrade copy. Use the backup that matches that program’s configuration format.
4. A clean launch uses the Default workspace on the primary display, centered above the bottom edge. Favorites holds File Explorer and Notepad. Tools holds Calculator and Snipping Tool. System holds Settings and Task Manager. `config.example.json` is an importable copy of these defaults. In the source kit the English example is `config.example.en-US.json`. Start at sign-in is optional. Reconfigure it after moving the program.

**From source**, install a compatible Windows x64 Python 3.10 or later, run `setup_env.bat` to create a virtual environment and download PySide6-Essentials, then run `run.bat`. See [the build guide](RELEASING.en.md) for the exact build environment.

## Uninstall

Turn off **Start at sign-in** in the tray menu, exit TaskbarZones and check that the Windows taskbar has returned to its preferred state. Save a private copy of your configuration if needed. You can then remove the extracted folder. If the app is already gone, remove only its own `TaskbarZones.vbs` from the current user's Startup folder if present.

## Daily use

| Task | Action |
| --- | --- |
| Find the bar | Click its tray icon or choose Show or hide the bar. Exit full-screen mode if avoidance is active. |
| Pin an app | Drag a running icon or an exe, lnk, url, bat or cmd from the desktop or Explorer. The editor also accepts folders and Windows protocols. |
| Reorder | Drag an icon within or between zones, including across rows. A marker and moving neighbors show the insertion point. Drag the label to move a zone. Hold Shift to lock the layout temporarily. |
| Fold a zone | Click the label to collapse it into a pill. Click again to expand. The editor also provides a fold setting when labels are hidden. |
| Manage several windows | Hover over a group. Click a card to select that window or its upper-right button to request that it close. Scroll the icon or cards to cycle in either direction. Larger groups have pages. |
| Read status | A bright long line means foreground, a short colored line means background and a hollow ring means all minimized. An amber pulse marks a request for attention. |
| Use a collapsed bar | Enable auto-hide under System. Under Appearance choose colored zone dots, a pill or a thin handle. Click a dot to focus a single zone temporarily. A normal expansion restores the saved layout. |
| Search | Ctrl + Alt + Space by default. Filter the current workspace by name or path, move with the arrow keys, confirm with Enter and cancel with Esc. The tray menu remains available if the shortcut conflicts. |
| Change workspaces | Choose Workspaces from the bar or tray menu. Optionally enable Ctrl + Alt + 1–9 in System. Switching changes the layout and leaves other programs running. |

To add programs from the local taskbar, choose Import taskbar pins. Reset zones restores just the active workspace’s three built-in zones in the draft. Save to apply. In Appearance, turn on Show unpinned windows to show up to six unpinned app groups by executable name. This option is off on clean installs. Launchers and applications with different executable names may require pinning from the running section. Windows taskbar buttons generally cannot be dragged out as shortcuts.

## Five settings pages

- **Zones and apps** edits zones, shortcuts, arguments, custom icons, colors, glyphs, individual spacing and folded state. Custom icons are embedded as PNGs up to 256 pixels per side.
- **Appearance** offers Fluent Glass by default, stronger reflections in Liquid Glass, a quiet Minimal palette and OLED Dark. Set icon and zone spacing, magnification, transparency, corner radius, text, dots, glyphs, hover labels, tinted zone pills, color lines and rounded icon tiles. A translucent gradient substitutes for unavailable native blur.
- **Motion** provides a master switch and four presets. Minimal retains a few small responses, Smooth shortens motion with less bounce, Lively enables full effects and Custom exposes 29 individual switches with speed, spring and intensity controls. Custom values survive preset changes. Turning off animations keeps actions, sorting and previews available.
- **Workspaces and backups** creates, duplicates, renames, removes and selects workspaces. Each owns its zone order, apps, icons and folds. Export includes the current draft of all workspaces and shared preferences. Import and restore stage a draft for review before saving. Direct drag-and-drop and menu switches save immediately.
- **System** selects the primary display, one physical display or all displays, edge placement, full-screen avoidance, auto-hide, preview delay and global shortcuts. A missing display temporarily falls back to the primary. Avoidance applies per monitor and distinguishes ordinary maximization from a full-screen client.

## Motion and compatibility

With Genie enabled the whole window narrows into the matching icon, folded zone, bar center or collapsed handle. Selecting a minimized window from the bar plays the reverse transition. Windows' own animation setting remains unchanged. Clean installs use 320 ms. Existing preferences take priority. The base range is 120–600 ms. The settings page reports effective durations after speed adjustments.

Automatic rendering prefers a continuous Direct3D 11 warp with edge coverage and filtered texture minification. Compatibility mode distributes DWM preview strips along the curve. Sloped edges can show steps in this mode. Unavailable hardware, a late texture or concurrent requests can select the fallback. Protected or unavailable content uses an outline. Adaptive pacing responds to refresh rate, submission cost, timer delays and GPU queue pressure. The scheduling ceiling is 180 Hz. Actual presentation varies with workload, graphics support and remote environments.

A single rounded contour connects the bar to its handle. Outer icons move inward and fade before the handle appears. Other effects include launch bounce, alert pulses, staggered window cards, directional wheel feedback, drag insertion, zone reflow, moving highlights and theme transitions. The downloaded [local checklist](docs/Interactions.html) maps interaction scenarios to settings. Its selections stay separate from app preferences.

## Windows taskbar and recovery

AppBar reserves desktop work area. Docking suspends bar auto-hide and side docks occupy the display height. Quick docking from a menu also requests Windows taskbar auto-hide. To retain the normal Windows taskbar, set docking separately on the System page. Windows continues to provide Start, notifications, clock and system tray.

TaskbarZones tries to undo only the auto-hide change it made. While it owns that change, it creates `config.json.taskbar-owner` and starts a temporary recovery process. After a crash the helper checks the process identity, initial state and shell session before trying to restore the setting. Startup checks stale records too. It leaves previously enabled auto-hide, observed user overrides, changed sessions and invalid records alone. Recovery depends on permissions, a writable directory and the shell. If both processes stop, restart the app to check the record or adjust auto-hide in Windows settings.

## Local data

- `config.json`, `config.json.bak` and `config.json.invalid` hold the active settings, last good copy and preserved invalid data. The size limit is 32 MB. Import trusted files only. Review target paths, arguments and system settings before saving. Backups contain personal paths and embedded icons.
- Clean installs use only built-in Windows shortcuts. Upgrading a legacy layout without workspace templates may match existing items, taskbar pins, Start menu and desktop shortcuts and selected registered apps for the additional workspaces. The active layout stays intact. Window titles, process paths, state, geometry and display details are used locally. A display preference stores an identity digest.
- Live cards use DWM previews. The GPU path opens a graphics capture session on its own off-desktop relay window. No external source is attached when idle. The source is detached once the texture is received and the texture is released after the animation. The app records no desktop video and writes no window images to disk. Diagnostic probes sample synthetic fixtures.
- The app includes no telemetry, cloud sync or model calls. Installing dependencies, following links or launching other applications and network paths may use a network. Optional startup creates `TaskbarZones.vbs` in the current user's Startup folder. Startup failures can write an error type and application code locations to `logs/error.log`. Keep your used folder private. Share only an unopened release ZIP.

## Development and licensing

Run `venv\Scripts\python.exe -m unittest discover -s tests -v` and `venv\Scripts\python.exe tools\selftest.py`. The [release guide](RELEASING.en.md) describes Windows fixture tests, packaging and verification.

TaskbarZones uses the [MIT License](LICENSE). See [third-party notices](THIRD_PARTY_NOTICES.md). No affiliation with or endorsement by Microsoft, OpenAI or Tencent is implied.
