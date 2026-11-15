# Pronunciation repair pipeline

## Prepare a test

Copy one retained XTTS book session into the test workspace, keeping its
`tmp/proc-*/<book>/` layout and the saved session files and chapter audio
together. Supply the corresponding prepared `_TTS.epub` and pronunciation
JSON. Use `--epub` and `--dictionary` to select them explicitly, or use
the workspace's `Lib/Books_TTS` and `Lib/Pronunciations` directories.

Follow the root README to configure the workspace and Python environment.
For two independent audio comparisons, give each run a fresh `--repair-dir`
and use `--no-output-link` to keep the test output in that directory.

## Review the dry run

Run the script without `--apply`. Open `repair_manifest.json` and check
`source_epub`, `epub_alignment`, the affected sentence counts, and the
per-edit `epub_recoveries`. The repairer uses uniquely matched EPUB context
to recover original terms. It skips ambiguous matches and rejects edits
that cross or alter saved control markers such as `[pause]`.

For Dragon Wing with DGC-WM, the original and relocated scripts produced
byte-identical dry-run manifests. Both selected 334 of 7,595 segments and
recovered 259 occurrences from the EPUB. This comparison covered the plan
through sentence selection and replacement text.

## Rebuild and check the audio

Run again with `--apply` using ebook2audiobook's Python environment and
FFmpeg/FFprobe on PATH. The repairer synthesizes the selected sentences and
assembles a separate WebM using the retained audio. Review the resulting
WebM and listen to the repaired passages. Full synthesis and audio comparison
are still pending for the relocated checkout.

By default, the script also creates a hardlink in the workspace's
`Output` folder. The repaired file and link directory must be on the same
volume. If an unrelated file already has the requested link name, link
creation fails and the repaired WebM stays in the repair directory.
