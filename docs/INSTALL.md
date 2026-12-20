# Install Improve-ImgSLI

This document provides installation methods for end users and a minimal "run from source" setup.

For launcher command details, see [LAUNCHER.md](LAUNCHER.md).
For developer-oriented packaging/build instructions, see [CONTRIBUTING.md](../CONTRIBUTING.md).

## Quick install (recommended)

### Windows
- Download the latest installer from the Releases: https://github.com/Loganavter/BlinkTable/releases/latest
- Run the `.exe` and follow the steps.

### Linux (Flatpak)
```bash
flatpak install io.github.Loganavter.Improve-ImgSLI
flatpak run io.github.Loganavter.Improve-ImgSLI
```

### Linux (Arch AUR)
```bash
yay -S improve-imgsli
```

### macOS
Help wanted. If you can assist with a macOS build pipeline, please contribute: https://github.com/Loganavter/BlinkTable/pull/15

---

## Run from source (minimal)

This approach is for users who prefer not to install system-wide packages or want to try the app quickly from the repository.

Prerequisites:
- Python 3.10+ recommended
- Git

Steps:
```bash
git clone https://github.com/Loganavter/BlinkTable.git
cd Improve-ImgSLI
chmod +x launcher.sh
./launcher.sh run
```

The launcher:
- Creates/uses a virtual environment
- Installs dependencies
- Runs the application

Note: `requirements-gui.txt` installs the pinned `sli-ui-toolkit==2026.12.20`
from PyPI; no sibling toolkit checkout is required to run the app. For toolkit
development, switch that line to `-e ../sli-ui-toolkit` (see `AGENTS.md`).

Helpful commands:
```bash
./launcher.sh help
./launcher.sh recreate       # recreate venv
./launcher.sh delete         # delete venv
./launcher.sh --enable-logging # enable extended logging
```

Manual venv (optional):
```bash
python -m venv venv
source venv/bin/activate        # Linux/macOS
# .\venv\Scripts\activate      # Windows PowerShell
pip install -r requirements-gui.txt
python -m src
```

---

## Documentation

In-app Help (recommended):
- English: src/resources/help/en/
- Russian: src/resources/help/ru/

Entry topic (EN): src/resources/help/en/about.md

---

## Troubleshooting

- Blank window or crashes:
  - Ensure your GPU drivers are up-to-date.
  - Try running with logging enabled: `./launcher.sh --enable-logging && ./launcher.sh run`.
- Missing fonts/icons:
  - Verify that `src/resources/` assets are available and not removed.
- Slow performance with very large images:
  - Use display cache settings within the app to match your screen resolution.
- Packaging issues (Windows/Flatpak/AUR):
  - See developer packaging notes in [CONTRIBUTING.md](../CONTRIBUTING.md).

---

## License

Improve-ImgSLI is licensed under **GPL-3.0-or-later**. See:

- [LICENSE](../LICENSE)
- [THIRD_PARTY_LICENSES.md](../THIRD_PARTY_LICENSES.md) — PySide6/Qt (LGPL) and other runtime dependencies