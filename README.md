# Bookword Pronunciation Repair

Repair selected sentences from a saved ebook2audiobook XTTS session. The default run writes a repair manifest. Add `--apply` to regenerate audio and rebuild the audiobook.

## Required ebook2audiobook Version

The pronunciation-aware conversion and repair workflow uses **ebook2audiobook 26.10.1** at [upstream commit `0a98ac313ec43a470ee1e5feb13dd881ffb3e969`](https://github.com/DrewThomasson/ebook2audiobook/commit/0a98ac313ec43a470ee1e5feb13dd881ffb3e969). Install the bundled [modified `lib/core.py` and matching `lib/conf.py`](compat/ebook2audiobook-26.10.1/README.md) together in that installation. They enable the global and series pronunciation dictionaries in ebook2audiobook and connect it to the workspace layout used by this repo.

### Before and After Updating ebook2audiobook

- Back up the installed `lib/core.py` and `lib/conf.py` before updating. An upstream update, reset, or reinstall can replace either file.
- Before running another conversion, compare both installed files with the bundled copies. From this repo, with `E2AB_APP_DIR` pointing to the ebook2audiobook installation root, run:

  ```powershell
  $compatLib = '.\compat\ebook2audiobook-26.10.1\lib'
  foreach ($name in 'core.py', 'conf.py') {
      $installed = Join-Path $env:E2AB_APP_DIR "lib\$name"
      $bundled = Join-Path $compatLib $name
      if ((Get-FileHash -LiteralPath $installed -ErrorAction Stop).Hash -ne
          (Get-FileHash -LiteralPath $bundled -ErrorAction Stop).Hash) {
          throw "$name differs from the bundled copy. Review the differences before converting."
      }
  }
  ```

- If the upstream revision changed, port and test the modifications against that revision before using it. The bundled replacements target the revision above.

## Run the Repair Tool

Set `E2AB_WORKSPACE` to the folder containing `tmp`, `Lib/Pronunciations`, `Lib/Books_TTS`, and `Output`. A script installed inside that layout can discover it automatically. Set `E2AB_APP_DIR` to the ebook2audiobook installation if it lives outside that folder.

```powershell
$env:E2AB_WORKSPACE = 'E:\Proc\e2ab'
$env:E2AB_APP_DIR = 'C:\Utilities\ebook2audiobook'
python .\e2ab_sentence_repair.py
```

For synthesis, use the Python environment from ebook2audiobook and ensure FFmpeg and FFprobe are on PATH.

```powershell
& (Join-Path $env:E2AB_APP_DIR 'python_env\Scripts\python.exe') .\e2ab_sentence_repair.py --apply
```

Use `--help` for individual path overrides. Use `--no-output-link` to keep the rebuilt audiobook in the repair folder only.

See [Pronunciation repair pipeline](Documents/repair-pipeline.md) for test inputs, manifest review, and audio validation.

The `Lib` folders are included as an empty layout. Supply your own files as needed.

- `Lib/Originals` holds original EPUBs for local processing.
- `Lib/Books_TTS` holds prepared `_TTS.epub` files for EPUB recovery.
- `Lib/Pronunciations` holds pronunciation dictionaries in JSON format.
- `Lib/Extra_Voices` holds optional voice files. Pass `--voice` if the saved session voice is unavailable.

Git ignores user-supplied files and nested folders in these four directories.
