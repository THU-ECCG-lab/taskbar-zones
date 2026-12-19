# Third-party notices

TaskbarZones itself is released under the MIT License. Third-party components retain their own licenses.

## Python

Python 3.10+ is used as the runtime. Python is licensed under the PSF License Agreement. The source archive excludes the interpreter. The Windows portable build includes CPython 3.12.16 and its license in `licenses/Python.txt`. See the [Python source releases](https://www.python.org/downloads/source/).

## PySide6

The portable build uses PySide6-Essentials, Shiboken6 and Qt 6.12.0 under LGPL-3.0. Unmodified shared libraries reside in `_internal`. You may replace them with compatible builds and debug changes to these libraries, including by reverse engineering for that purpose. See `licenses/LGPL-3.0.txt` and `licenses/GPL-3.0.txt`.

- [Qt 6.12 source distributions](https://download.qt.io/official_releases/qt/6.12/) include Qt Base, Qt SVG and Qt Image Formats.
- [Qt for Python source distributions](https://download.qt.io/official_releases/QtForPython/) include PySide6 and Shiboken6. Use the matching 6.12.0 release.
- [Third-party components in Qt](https://doc.qt.io/qt-6/licenses-used-in-qt.html) lists notices for the image codecs, text and graphics libraries shipped with Qt.

## Packaging

The portable bundle uses the PyInstaller 6.22.3 bootloader under its distribution exception. See `licenses/PyInstaller.txt`. The Windows runtime and components of Python and Qt retain their upstream terms. Source users install PySide6-Essentials into a local virtual environment.

## Application icons

The application reads program icons at runtime using Windows APIs. Users may also supply custom icons in their local configuration. Documentation screenshots show the Windows system icons displayed by the default layout. The repository includes the project's application icon and check marks. Windows icons are supplied by the operating system at runtime. The optional interaction checklist links to DesignBookmark Motion examples in a browser. It contains no third-party animation code.

## Windows APIs

The tool uses Windows APIs including `SHAppBarMessage`, `EnumWindows`, `ShellExecute` and `RegisterHotKey`. `PrivateExtractIconsW` is undocumented but widely used for high-resolution icon extraction. Shell icons and locally drawn letter tiles provide fallbacks.

Windows supplies the DWM thumbnail APIs, Direct3D 11, DXGI, DirectComposition, the system HLSL compiler and Windows Graphics Capture. TaskbarZones uses a local shader and a temporary thumbnail in its own relay surface. The portable package does not redistribute the Windows SDK or graphics drivers.

## Attribution

TaskbarZones is an independent project. All referenced trademarks belong to their respective owners.
