# Security and local data

## Reporting

Use a private channel provided by your distributor for sensitive reports. Include the application version, Windows build and reproduction steps with synthetic examples. Exclude personal paths, app arguments, real window titles, credentials and configuration files.

See [Privacy](PRIVACY.md) or [简体中文](PRIVACY.zh-CN.md) for the files created during use.

## Scope

- TaskbarZones runs in user space. It launches selected targets using Windows shell actions, which may include URLs, scripts or command-line arguments. Review imported settings and launch targets before saving. Never import an untrusted file.
- A backup in configuration format 2 includes workspace entries, arguments, custom icon data, preferences and a display identifier digest. Personal backups and failure logs stay outside the release archive. Protect the writable application directory as you would other executable content.
- GPU rendering obtains a temporary DWM preview on a window created by this process. Windows Graphics Capture is opened only on that application-owned surface. The renderer detaches the source and releases the animation texture. Preview cards use DWM thumbnails. A protected or unavailable window shows a fallback. No desktop recording or frame export is part of normal operation.
- Docking can change taskbar auto-hide. A temporary local helper uses a scoped ownership record when this instance makes that change. If both processes stop unexpectedly, restart the app in the same shell session or use Windows taskbar settings.
- Optional login startup writes a script in the current user's Startup folder. Installing source dependencies or launching network locations can involve third-party services. TaskbarZones includes no analytics or cloud sync.
- This build has no code-signing certificate. The SHA-256 manifest can detect changes relative to that file. Obtain both from a trusted source.
