# Bookword Pronunciation Repair

Repair selected sentences from a saved ebook2audiobook XTTS session. The default run writes a repair manifest. Add `--apply` to regenerate audio and rebuild the audiobook.

The repository includes the [full modified ebook2audiobook 26.10.1 files](compat/ebook2audiobook-26.10.1/README.md) for reproducing the pronunciation-aware conversion and repair workflow. Install the matching `core.py` and `conf.py` in ebook2audiobook before processing new books for this workflow.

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
