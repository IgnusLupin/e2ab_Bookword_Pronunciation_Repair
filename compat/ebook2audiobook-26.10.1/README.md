# ebook2audiobook 26.10.1 compatibility files

These are complete replacements for `lib/core.py` and `lib/conf.py` in ebook2audiobook 26.10.1. They are based on [upstream commit 0a98ac3](https://github.com/DrewThomasson/ebook2audiobook/commit/0a98ac313ec43a470ee1e5feb13dd881ffb3e969). Keep the two files together. The upstream license is included alongside them.

- `core.py` contains the global and series pronunciation loader, digit-by-digit reading for serial numbers, and the 40 kbps WebM/Opus setting.
- `conf.py` configures those dictionaries and the WebM default. Set `E2AB_WORKSPACE` (or the batch launcher's `E2AB_ROOT`) to the workspace root before starting ebook2audiobook. When set, ebook2audiobook uses the workspace's `tmp`, `run`, `Output`, and `Lib/Pronunciations` folders. With neither variable set, it resolves paths relative to its usual working directory.

## Use the included files

Start with an ebook2audiobook installation from the exact upstream revision above. Stop ebook2audiobook and keep a backup of the installed `lib/core.py` and `lib/conf.py` before replacing them. Copy both files from this folder's `lib` into the installation's `lib`, then launch ebook2audiobook with the same workspace variable as the repair tool. Review the differences before replacing an existing customized installation.

`global.json` supplies the base dictionary. Set `E2AB_PRONUNCIATION_SERIES` to a series filename or its stem to load a second dictionary whose entries override the global entries. Provide your own dictionaries, voice files, and saved conversion data in the workspace.

Copying or updating this repository does not install the files. Use the existing ebook2audiobook Python environment for synthesis.
