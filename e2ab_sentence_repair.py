#!/usr/bin/env python3
"""Selective ebook2audiobook sentence repair for a preserved XTTS session.

Dry-run requires only Python's standard library. --apply must be launched with
ebook2audiobook's own Python environment and an installed ffmpeg/ffprobe.

Original sentence/chapter FLACs, session JSON/DB, and finished audiobook are
never changed. Revised audio and a new audiobook are written separately.
"""
from __future__ import annotations
import argparse
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tempfile
import uuid
from collections import Counter, defaultdict
from html.parser import HTMLParser
import zipfile
import xml.etree.ElementTree as ET


def workspace_root() -> Path:
    configured = os.environ.get('E2AB_WORKSPACE')
    if configured:
        return Path(configured).expanduser().resolve()
    script_dir = Path(__file__).resolve().parent
    for parent in (script_dir, *script_dir.parents):
        if (parent / 'tmp').is_dir() and (parent / 'Lib').is_dir():
            return parent
    return script_dir


# Store full executable paths before changing to e2ab's required working directory.
FFMPEG_EXE = 'ffmpeg'
FFPROBE_EXE = 'ffprobe'

def e2ab_enabled(value) -> bool:
    """Session JSON can contain string booleans rather than JSON booleans."""
    if isinstance(value, str):
        return value.strip().casefold() in ('true', '1', 'yes', 'on')
    return bool(value)



def session_candidates(tmp_dir: Path) -> list[dict]:
    """Discover independent book folders, including multiple books per proc session."""
    if not tmp_dir.is_dir():
        raise FileNotFoundError(f'Temporary processing directory not found: {tmp_dir}')
    found = []
    # Each proc may contain multiple UUID book folders; avoid scanning millions of FLACs.
    for proc_dir in sorted(tmp_dir.glob('proc-*'), key=lambda p: p.name.casefold()):
        if not proc_dir.is_dir():
            continue
        candidates = [proc_dir] + sorted((p for p in proc_dir.iterdir() if p.is_dir()),
                                         key=lambda p: p.name.casefold())
        for book_dir in candidates:
            saved_files = sorted(book_dir.glob('__saved_*.json'))
            if len(saved_files) != 1 or not (book_dir / 'chapters' / 'sentences').is_dir():
                continue
            try:
                data = json.loads(saved_files[0].read_text(encoding='utf-8-sig'))
                if not isinstance(data.get('blocks'), list):
                    continue
                epub_files = [f for f in book_dir.glob('*.epub') if not f.name.startswith('__')]
                name = epub_files[0].stem if epub_files else saved_files[0].name[len('__saved_'):-len('.json')]
                count = sum(len(b.get('sentences', [])) for b in data['blocks'])
                actual = sum(1 for b in data['blocks'] for i in range(len(b.get('sentences', [])))
                             if (book_dir / 'chapters' / 'sentences' / b['id'] / f'{i}.flac').is_file())
                found.append({'path': book_dir, 'proc': proc_dir.name, 'title': name,
                              'saved': saved_files[0], 'sentences': count, 'audio': actual})
            except (ValueError, OSError, KeyError, TypeError) as exc:
                print(f'Skipping invalid session {book_dir}: {exc}')
    return found


def numbered_choice(items: list, label: str) -> int:
    if not items:
        raise RuntimeError(f'No {label} available')
    if len(items) == 1:
        print(f'Only one {label} found; selecting [1].')
        return 0
    while True:
        try:
            choice = input(f'Select {label} [1-{len(items)}] (q to quit): ').strip()
        except EOFError as exc:
            raise RuntimeError(f'Interactive selection requires a terminal; pass the explicit CLI arguments') from exc
        if choice.lower() in {'q', 'quit'}:
            raise SystemExit(0)
        if choice.isdecimal() and 1 <= int(choice) <= len(items):
            return int(choice) - 1
        print(f'Enter a number from 1 to {len(items)}, or q.')


def select_book(tmp_dir: Path) -> Path:
    books = session_candidates(tmp_dir)
    if not books:
        raise RuntimeError(f'No valid saved audiobook sessions found under {tmp_dir}')
    print(f'\nScanning book sessions: {tmp_dir}')
    last_proc = None
    for idx, book in enumerate(books, 1):
        if book['proc'] != last_proc:
            print(f'\n  Session: {book["proc"]}')
            last_proc = book['proc']
        print(f'  [{idx}] {book["title"]}')
        print(f'      Book folder: {book["path"].name}')
        print(f'      Audio files: {book["audio"]:,}/{book["sentences"]:,} sentence FLACs')
    chosen = books[numbered_choice(books, 'book')]
    print(f'\nBook selected: {chosen["title"]}')
    return chosen['path']


def select_dictionary(dictionary_dir: Path) -> Path:
    if not dictionary_dir.is_dir():
        raise FileNotFoundError(f'Pronunciation directory not found: {dictionary_dir}')
    choices = sorted((p for p in dictionary_dir.glob('*.json') if p.is_file()),
                     key=lambda p: p.name.casefold())
    if not choices:
        raise RuntimeError(f'No JSON dictionaries found in {dictionary_dir}')
    print(f'\nAvailable pronunciation dictionaries: {dictionary_dir}')
    for idx, file in enumerate(choices, 1):
        print(f'  [{idx}] {file.name}')
    selected = choices[numbered_choice(choices, 'pronunciation file')]
    print(f'Dictionary selected: {selected.name}\n')
    return selected


def book_title(plan: dict) -> str:
    # Prefer the original book's EPUB filename, without its _TTS processing suffix.
    book_dir = Path(plan['session_dir'])
    files = sorted(f for f in book_dir.glob('*.epub') if not f.name.startswith('__'))
    name = files[0].stem if files else Path(plan['original_snapshot']).name[len('__saved_'):-len('.json')]
    return re.sub(r'_TTS$', '', name, flags=re.IGNORECASE)


def safe_stem(name: str) -> str:
    return re.sub(r'[<>:"/\\|?*\x00-\x1f]', '_', name).rstrip(' .') or 'Audiobook'


class _EpubHTML(HTMLParser):
    """Extract readable text, separating HTML block elements."""
    BLOCK = {'p','div','br','h1','h2','h3','h4','h5','h6','li','blockquote','section','article','tr'}
    SKIP = {'style','script','nav'}
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.parts = []
        self.hidden = 0
    def handle_starttag(self, tag, attrs):
        if tag in self.SKIP: self.hidden += 1
        if tag in self.BLOCK: self.parts.append(' ')
    def handle_endtag(self, tag):
        if tag in self.SKIP: self.hidden = max(0, self.hidden - 1)
        if tag in self.BLOCK: self.parts.append(' ')
    def handle_data(self, data):
        if not self.hidden: self.parts.append(data)


def extract_epub_text(epub: Path) -> str:
    """Read the source EPUB, in OPF spine order where possible."""
    with zipfile.ZipFile(epub) as z:
        names = set(z.namelist())
        content = []
        try:
            container = ET.fromstring(z.read('META-INF/container.xml'))
            rootpath = next(el.attrib['full-path'] for el in container.iter() if el.tag.endswith('rootfile'))
            opf = ET.fromstring(z.read(rootpath))
            folder = rootpath.rsplit('/', 1)[0] + '/' if '/' in rootpath else ''
            manifest = {el.attrib['id']:el.attrib['href'] for el in opf.iter() if el.tag.endswith('item') and 'id' in el.attrib and 'href' in el.attrib}
            from urllib.parse import unquote
            from posixpath import normpath
            content = [normpath(folder + unquote(manifest[el.attrib['idref']])) for el in opf.iter()
                       if el.tag.endswith('itemref') and el.attrib.get('idref') in manifest]
        except (KeyError, ValueError, ET.ParseError, StopIteration):
            pass
        if not content:
            content = sorted(n for n in names if n.lower().endswith(('.xhtml','.html','.htm')))
        parts = []
        for name in content:
            if name not in names or not name.lower().endswith(('.xhtml','.html','.htm')): continue
            html = _EpubHTML()
            html.feed(z.read(name).decode('utf-8-sig', errors='replace'))
            parts.append(' '.join(html.parts))
        if not parts:
            raise ValueError(f'No readable HTML content found in {epub}')
        return ' '.join(parts)


def resolve_epub(session_dir: Path, saved_path: Path, epub: Path | None,
                 library: Path) -> Path:
    if epub is not None:
        if not epub.is_file(): raise FileNotFoundError(f'Specified source EPUB missing: {epub}')
        return epub
    stem = saved_path.name[len('__saved_'):-len('.json')]
    # Canonical prepared file wins over the archived session copy.
    candidates = list(library.rglob(stem + '.epub')) if library.is_dir() else []
    if len(candidates) == 1: return candidates[0]
    if len(candidates) > 1:
        raise RuntimeError(f'Multiple matching prepared EPUBs: {candidates}; supply --epub')
    in_session = session_dir / (stem + '.epub')
    if in_session.is_file(): return in_session
    raise FileNotFoundError(f'Could not find prepared EPUB for {stem}. Supply --epub FILE')


_WORDS = re.compile(r"[^\W_]+(?:['’][^\W_]+)*", re.UNICODE)
def words(text):
    return [(m.group().casefold(), m.start(), m.end()) for m in _WORDS.finditer(text)]


def _match_window(tokens, expected):
    """Find an exact contiguous token window; return its starting offsets."""
    n = len(expected)
    return [i for i in range(len(tokens)-n+1) if tokens[i:i+n] == expected] if n else []


# Session control markers must not be consumed or moved by EPUB alignment.
# Include [pause], [break], and any similarly formatted pipeline directives.
_CONTROL_MARKER = re.compile(r'\[[^\[\]\r\n]+\]')


def _control_markers(text: str) -> list[str]:
    return _CONTROL_MARKER.findall(text)


def epub_recoveries(snapshot: dict, epub: Path, dictionary_data: dict) -> tuple[dict, dict]:
    """Find pre-dictionary words by matching source EPUB context around session words.

    Safety: at least three exact source words must match on EACH side, within
    ONE existing sentence. Ambiguous matches are rejected rather than guessed.
    Never changes the saved JSON or sentence numbering.
    """
    source = extract_epub_text(epub)
    # Source EPUB lexical tokens, including punctuation separated into words.
    src_words = words(source)
    src_tokens = [x[0] for x in src_words]
    # Build source occurrences only for dictionary keys that could have been
    # rewritten. Match hyphens/spacing flexibly by comparing token sequences.
    keys = {}
    for k,v in dictionary_data.items():
        kt = tuple(x[0] for x in words(k))
        if kt and v.strip() and k.casefold() != v.casefold():
            keys.setdefault(kt, k)
    key_by_first = defaultdict(list)
    for toks, key in keys.items(): key_by_first[toks[0]].append((toks,key))
    # Prepare sentence token indexes once. Anchor on the three preceding words.
    entries = {}
    before_index = defaultdict(list)
    for bidx,b in enumerate(snapshot['blocks']):
        if not e2ab_enabled(b.get('keep', True)): continue
        for si, old in enumerate(b.get('sentences', [])):
            wt = words(old); ts = [t[0] for t in wt]
            entries[(bidx,si)] = (old,wt,ts)
            for pos in range(3, len(ts)+1):
                before_index[tuple(ts[pos-3:pos])].append((bidx,si,pos))
    proposed = defaultdict(list)
    stats = Counter()
    for pos, first in enumerate(src_tokens):
        for kt, key in key_by_first.get(first, []):
            n = len(kt)
            if tuple(src_tokens[pos:pos+n]) != kt: continue
            if pos < 3 or pos+n+3 > len(src_tokens):
                stats['insufficient_epub_context'] += 1
                continue
            left = tuple(src_tokens[pos-3:pos]); right = src_tokens[pos+n:pos+n+3]
            matches=[]
            for bidx,si,begin in before_index.get(left,[]):
                old, w, wt = entries[(bidx,si)]
                for end in _match_window(wt[begin:begin+12], right):
                    end += begin
                    gap = end-begin
                    if gap < 1 or gap > 8: continue
                    # The two anchors must enclose a changed phrase, not the
                    # already-correct source spelling.
                    from_text=old[w[begin][1]:w[end-1][2]]
                    # Source words may straddle an e2ab [break]/[pause] token.
                    # Such a recovery would erase control instructions: reject it.
                    if _CONTROL_MARKER.search(from_text):
                        stats['marker_crossing_rejected'] += 1
                        continue
                    if from_text.casefold() == key.casefold(): continue
                    matches.append((bidx,si,begin,end,from_text))
            if len(matches) != 1:
                stats['ambiguous_or_unmatched'] += 1
                continue
            bidx,si,begin,end,from_text=matches[0]
            old,w,_=entries[(bidx,si)]
            a=w[begin][1]; z=w[end-1][2]
            proposed[(bidx,si)].append((a,z,key,from_text))
            stats['source_matches'] += 1
    recovered={}
    for loc, spans in proposed.items():
        # The same lexical item can have duplicate mappings (e.g., capitalization).
        distinct={}
        for a,z,key,old in spans: distinct[(a,z)]=(a,z,key,old)
        spans=sorted(distinct.values())
        if any(x[1]>y[0] for x,y in zip(spans,spans[1:])):
            stats['overlap_rejected'] += 1
            continue
        recovered[loc]=spans
    return recovered, dict(stats)


def load_plan(session_dir: Path, dictionary: Path, output_dir: Path,
              epub: Path | None = None, epub_library: Path | None = None) -> dict:
    saved = sorted(session_dir.glob('__saved_*.json'))
    if len(saved) != 1:
        raise RuntimeError(f'Expected exactly one __saved_*.json in {session_dir}, found {len(saved)}')
    snapshot = json.loads(saved[0].read_text(encoding='utf-8-sig'))
    dictionary_data = json.loads(dictionary.read_text(encoding='utf-8-sig'))
    if not isinstance(dictionary_data, dict) or not all(isinstance(k,str) and isinstance(v,str) for k,v in dictionary_data.items()):
        raise ValueError('Dictionary must be a JSON object of string-to-string replacements')
    source_epub = resolve_epub(session_dir, saved[0], epub, epub_library if epub_library is not None else workspace_root() / 'Lib' / 'Books_TTS')
    recovered, source_stats = epub_recoveries(snapshot, source_epub, dictionary_data)
    # Preserve existing casefolded, longest-key-first behavior.
    keys=[k.strip() for k,v in dictionary_data.items() if k.strip() and v.strip()]
    folded={k.strip().casefold():v.strip() for k,v in dictionary_data.items() if k.strip() and v.strip()}
    pattern=(re.compile(r'(?<!\w)('+'|'.join(re.escape(k) for k in sorted(keys,key=len,reverse=True))+r')(?!\w)',re.I) if keys else None)
    blocks=[]; hits=Counter(); total_sentences=0; affected_blocks=0; recovered_count=0
    for bidx,block in enumerate(snapshot['blocks']):
        bid=block['id']; edits=[]; sentences=block.get('sentences',[])
        total_sentences+=len(sentences)
        if not e2ab_enabled(block.get('keep', True)) or not str(block.get('text','')).strip(): continue
        for si,old in enumerate(sentences):
            spans=recovered.get((bidx,si),[])
            # Restore the authoritative original word BEFORE applying the new
            # dictionary. Avoid altering any previously unmodified text.
            restored=old
            restore_changes=[]
            for a,z,key,was in reversed(spans):
                restored=restored[:a]+key+restored[z:]
                restore_changes.append({'from':was,'source_word':key})
            replacements=[]
            def substitute(m):
                src=m.group(0); dst=folded.get(src.casefold(),src)
                if dst != src: replacements.append({'from':src,'to':dst})
                return dst
            revised=pattern.sub(substitute, restored) if pattern else restored
            # An invariant, not a best-effort preference: the entire ordered
            # sequence of original session directives must remain unchanged.
            # Skip the edit if a source/dictionary change damages control tags.
            if _control_markers(revised) != _control_markers(old):
                source_stats['marker_invariant_rejected'] = source_stats.get('marker_invariant_rejected', 0) + 1
                continue
            if revised != old:
                target=session_dir/'chapters'/'sentences'/bid/f'{si}.flac'
                for r in replacements: hits[r['from']]+=1
                recovered_count+=len(restore_changes)
                edits.append({'sentence_index':si,'old_text':old,'revised_text':revised,
                              'replacements':replacements,'epub_recoveries':restore_changes,
                              'source_flac':str(target),'source_exists':target.is_file(),
                              'repaired_flac':str(output_dir/'sentences'/bid/f'{si}.flac')})
        if edits:
            affected_blocks+=1
            blocks.append({'block_index':bidx,'block_id':bid,
                           'voice':block.get('voice') or snapshot.get('voice'),'edits':edits})
    return {'session_dir':str(session_dir),'dictionary':str(dictionary),
            'source_epub':str(source_epub),'epub_alignment':source_stats,
            'epub_recovered_occurrences':recovered_count,
            'original_snapshot':str(saved[0]),'output_dir':str(output_dir),
            'total_blocks':len(snapshot['blocks']),'total_sentences':total_sentences,
            'affected_blocks':affected_blocks,
            'affected_sentences':sum(len(b['edits']) for b in blocks),
            'replacement_occurrences':sum(hits.values()),
            'replacements_by_word':dict(hits.most_common()),'blocks':blocks}


def ffmpeg_run(args: list[str]) -> None:
    print('RUN:', ' '.join(str(x) for x in args[:7]), '...')
    proc = subprocess.run([FFMPEG_EXE if args[0] == 'ffmpeg' else args[0], *args[1:]], stdout=subprocess.DEVNULL, stderr=subprocess.PIPE, text=True, errors='replace')
    if proc.returncode:
        raise RuntimeError(f'ffmpeg command failed: {proc.stderr[-2500:]}')


def duration(path: Path) -> float:
    result = subprocess.run([FFPROBE_EXE, '-v', 'error', '-show_entries', 'format=duration',
                             '-of', 'default=noprint_wrappers=1:nokey=1', str(path)],
                            capture_output=True, text=True, check=True)
    return float(result.stdout.strip())


def assemble_flac(files: list[Path], dest: Path, scratch: Path) -> None:
    if not files:
        raise RuntimeError('No audio files for assembly')
    missing = [str(p) for p in files if not p.is_file()]
    if missing:
        raise RuntimeError('Missing audio files:\n' + '\n'.join(missing[:20]))
    dest.parent.mkdir(parents=True, exist_ok=True)
    scratch.mkdir(parents=True, exist_ok=True)
    listfile = scratch / f'concat-{uuid.uuid4().hex}.txt'
    try:
        # FFmpeg demuxer accepts slash-normalized absolute paths.
        listfile.write_text(''.join("file '" + str(p.resolve()).replace('\\', '/').replace("'", "'\\''") + "'\n" for p in files), encoding='utf-8')
        ffmpeg_run(['ffmpeg', '-hide_banner', '-nostats', '-v', 'error', '-safe', '0', '-f', 'concat',
                    '-i', str(listfile), '-map', '0:a:0', '-c:a', 'flac', '-y', str(dest)])
    finally:
        listfile.unlink(missing_ok=True)


def escape_ffmeta(s: str) -> str:
    return str(s).replace('\\', '\\\\').replace('=', '\\=').replace(';', '\\;').replace('#', '\\#').replace('\n', ' ')


def create_metadata(snapshot: dict, chapter_paths: list[tuple[dict, Path]], dest: Path, title: str) -> None:
    lines = [';FFMETADATA1', f'title={escape_ffmeta(title + " - Repaired")}']
    # Preserves original block sequence and chapter segmentation (including heading-only blocks).
    t = 0
    for block, path in chapter_paths:
        d = round(duration(path) * 1000)
        if d <= 0:
            raise RuntimeError(f'Cannot determine chapter duration: {path}')
        label = (block.get('sentences') or [block.get('text', '')])[0]
        label = re.sub(r'\[(?:break|pause)\]', ' ', label, flags=re.IGNORECASE)
        label = ' '.join(label.split())[:140]
        lines.extend(['[CHAPTER]', 'TIMEBASE=1/1000', f'START={t}', f'END={t + d}',
                      f'title={escape_ffmeta(label)}'])
        t += d
    dest.write_text('\n'.join(lines) + '\n', encoding='utf-8')


def publish_output_hardlink(source: Path, output_dir: Path) -> Path:
    """Expose the finished audiobook in the production Output folder without duplicating bytes.

    Never overwrite an unrelated file; failure preserves the completed repair output.
    """
    source = source.resolve(strict=True)
    if not source.is_file() or source.stat().st_size == 0:
        raise RuntimeError(f'Cannot hardlink missing/empty repaired audiobook: {source}')
    output_dir.mkdir(parents=True, exist_ok=True)
    output_dir = output_dir.resolve(strict=True)
    target = output_dir / source.name

    if target == source or (target.exists() and os.path.samefile(source, target)):
        print(f'Output already linked: {target}')
        return target
    if target.exists() or target.is_symlink():
        raise FileExistsError(
            f'Cannot publish hardlink: an unrelated file already exists at {target}. '
            'Rename or move the existing file; it was not overwritten.'
        )
    try:
        os.link(source, target)
    except OSError as exc:
        raise RuntimeError(
            f'Completed audiobook is safe at {source}, but creating its hardlink '
            f'at {target} failed ({exc}). NTFS hardlinks require the same volume '
            'and a filesystem that supports hardlinks.'
        ) from exc

    if not os.path.samefile(source, target):
        raise RuntimeError(f'Hardlink verification failed: {target}')
    print(f'Production Output hardlink: {target}')
    return target


def apply(plan: dict, *, app_dir: Path, voice_override: Path | None,
          output_file: Path, bitrate: str, samplerate: int,
          output_link_dir: Path | None = None) -> None:
    global FFMPEG_EXE, FFPROBE_EXE
    ffmpeg_path = shutil.which('ffmpeg')
    ffprobe_path = shutil.which('ffprobe')
    if not ffmpeg_path or not ffprobe_path:
        raise RuntimeError('ffmpeg and ffprobe must be in PATH')
    # Resolve once, before os.chdir(app_root); relative PATH entries may change meaning.
    FFMPEG_EXE = str(Path(ffmpeg_path).resolve())
    FFPROBE_EXE = str(Path(ffprobe_path).resolve())
    if not plan['affected_sentences']:
        print('No matching text to repair. Nothing generated.')
        return
    missing = [e['source_flac'] for b in plan['blocks'] for e in b['edits'] if not e['source_exists']]
    if missing:
        raise RuntimeError(f'{len(missing)} original sentence FLAC(s) missing; aborting before synthesis')
    app_dir = app_dir.resolve()
    # --app-dir may point to the installation root or directly to its lib folder.
    app_root = app_dir.parent if app_dir.name.casefold() == 'lib' else app_dir
    core_file = app_root / 'lib' / 'core.py'
    if not core_file.is_file():
        raise RuntimeError(f'No lib/core.py in application directory: {app_root}')
    if not (app_root / 'VERSION.txt').is_file():
        raise RuntimeError(f'e2ab requires VERSION.txt in its installation root: {app_root}')
    # Import as lib.core so e2ab's local lib/gradio.py does not shadow the
    # installed Gradio package. Never insert the lib directory into sys.path.
    import importlib
    lib_path = (app_root / 'lib').resolve()
    sys.path[:] = [p for p in sys.path if Path(p or '.').resolve() != lib_path]
    sys.path.insert(0, str(app_root))
    # e2ab expects its installation root as the working directory.
    os.chdir(app_root)
    core = importlib.import_module("lib.core")
    if getattr(core, 'context', None) is None:
        core.context = core.SessionContext()
    repair_id = f'pronrepair-{uuid.uuid4()}'
    session = core.context.set_session(repair_id)
    session_dir = Path(plan['session_dir'])
    source_snapshot = json.loads(Path(plan['original_snapshot']).read_text(encoding='utf-8-sig'))
    if voice_override:
        voice_override = voice_override.resolve()
        if not voice_override.is_file():
            raise FileNotFoundError(f'Voice override is missing: {voice_override}')
    original_voice = source_snapshot.get('voice')
    def resolve_voice(stored_voice: str | None) -> str:
        if voice_override:
            return str(voice_override)
        candidate = Path(stored_voice or original_voice or '')
        if candidate.is_file():
            return str(candidate)
        # The voice copied into __sessions may have been removed after conversion.
        # Restore by filename from main application voices tree when possible.
        name = candidate.name
        matches = [p for p in (app_root / 'voices').rglob(name) if p.is_file()] if name else []
        matches = [p for p in matches if '__sessions' not in p.parts]
        if len(matches) == 1:
            return str(matches[0])
        raise FileNotFoundError(f'Cannot uniquely locate original voice {stored_voice!r}. Supply --voice PATH')
    session['language'] = 'eng'
    session['language_iso1'] = 'en'
    session['tts_engine'] = source_snapshot.get('tts_engine', 'xtts')
    session['fine_tuned'] = source_snapshot.get('fine_tuned', 'internal')
    session['device'] = getattr(core, 'default_device', 'cuda')
    session['voice'] = resolve_voice(original_voice)
    session['is_gui_process'] = False
    session['cancellation_requested'] = False
    session['process_dir'] = str(session_dir)
    session['chapters_dir'] = str(session_dir / 'chapters')
    session['sentences_dir'] = str(session_dir / 'chapters' / 'sentences')
    session['filename_noext'] = Path(plan['original_snapshot']).stem
    session['ebook'] = str(next(iter(session_dir.glob('*.epub')), ''))
    # e2ab's original run directory may be customized; use a private repair workspace.
    repair_run_dir = Path(plan['output_dir']) / 'run' / repair_id
    repair_run_dir.mkdir(parents=True, exist_ok=True)
    session['session_dir'] = str(repair_run_dir)
    session['voice_dir'] = str(app_root / 'voices')
    print('Initializing native TTS manager for selective repair...')
    manager = None
    try:
        manager = core.TTSManager(session)
        for block_plan in plan['blocks']:
            voice = resolve_voice(block_plan['voice'])
            for item in block_plan['edits']:
                dest = Path(item['repaired_flac'])
                if dest.is_file() and dest.stat().st_size > 0:
                    print(f'Already synthesized: {block_plan["block_index"]}:{item["sentence_index"]}')
                    continue
                dest.parent.mkdir(parents=True, exist_ok=True)
                tmp_dest = dest.with_name(dest.stem + '.partial.flac')
                tmp_dest.unlink(missing_ok=True)
                print(f'Synthesizing block {block_plan["block_index"]}, sentence {item["sentence_index"]}')
                ok, error = manager.convert_sentence2audio(str(tmp_dest), item['revised_text'].strip(), block_voice=voice)
                if not ok or not tmp_dest.is_file() or not tmp_dest.stat().st_size:
                    raise RuntimeError(f'TTS failed on block {block_plan["block_index"]}, sentence {item["sentence_index"]}: {error}')
                tmp_dest.replace(dest)
    finally:
        if manager is not None:
            try:
                core.unload_tts_manager(manager)
            except Exception as exc:
                print(f'Note: engine cleanup reported: {exc}')
    repair_dir = Path(plan['output_dir'])
    scratch = repair_dir / 'work'
    changed = {b['block_id']: b for b in plan['blocks']}
    chapter_paths = []
    for block in source_snapshot['blocks']:
        if not e2ab_enabled(block.get('keep', True)) or not str(block.get('text', '')).strip():
            continue
        bid = block['id']
        orig_chapter = session_dir / 'chapters' / f'{bid}.flac'
        if bid not in changed:
            if not orig_chapter.is_file():
                raise RuntimeError(f'Missing original chapter audio: {orig_chapter}')
            chapter_paths.append((block, orig_chapter))
            continue
        selected = {x['sentence_index']: Path(x['repaired_flac']) for x in changed[bid]['edits']}
        files = [selected.get(i, session_dir / 'chapters' / 'sentences' / bid / f'{i}.flac')
                 for i in range(len(block['sentences']))]
        chapter_dest = repair_dir / 'chapters' / f'{bid}.flac'
        print(f'Rebuilding changed block: {bid}')
        assemble_flac(files, chapter_dest, scratch)
        chapter_paths.append((block, chapter_dest))
    meta = repair_dir / 'repaired.ffmeta'
    create_metadata(source_snapshot, chapter_paths, meta, book_title(plan))
    concat_flac = repair_dir / f'{safe_stem(book_title(plan))}_repaired.flac'
    print('Assembling book FLAC...')
    assemble_flac([p for _, p in chapter_paths], concat_flac, scratch)
    output_file.parent.mkdir(parents=True, exist_ok=True)
    partial_output = output_file.with_name(output_file.stem + '.partial' + output_file.suffix)
    print(f'Encoding repaired audiobook: {output_file}')
    ffmpeg_run(['ffmpeg', '-hide_banner', '-nostats', '-v', 'error', '-i', str(concat_flac),
                '-f', 'ffmetadata', '-i', str(meta), '-map', '0:a:0', '-map_metadata', '1',
                '-map_chapters', '1', '-c:a', 'libopus', '-b:a', bitrate, '-ar', str(samplerate),
                '-ac', '1', '-y', str(partial_output)])
    if not partial_output.is_file() or partial_output.stat().st_size == 0:
        raise RuntimeError('Final encoding returned without a usable output file')
    partial_output.replace(output_file)
    print(f'REPAIR COMPLETE: {output_file}')
    if output_link_dir is not None:
        publish_output_hardlink(output_file, output_link_dir)
    print('Original session audio and original finished audiobook unchanged.')


def main() -> None:
    root = workspace_root()
    parser = argparse.ArgumentParser(description='Audit or selectively repair saved e2ab XTTS sentence FLACs')
    parser.add_argument('--session-dir', type=Path, help='Book directory containing __saved_*.json and chapters/; otherwise show book menu')
    parser.add_argument('--tmp-dir', type=Path, default=root / 'tmp', help='Root proc-* discovery directory')
    parser.add_argument('--dictionary', type=Path, help='Pronunciation JSON; otherwise show dictionary menu')
    parser.add_argument('--dictionary-dir', type=Path, default=root / 'Lib' / 'Pronunciations', help='Directory scanned for pronunciation JSONs')
    parser.add_argument('--repair-dir', type=Path, help='Destination for manifest and repaired audio; default: session sibling')
    parser.add_argument('--epub', type=Path, help='Authoritative prepared _TTS.epub (otherwise auto-discover)')
    parser.add_argument('--epub-library', type=Path, default=root / 'Lib' / 'Books_TTS', help='Canonical prepared EPUB library')
    parser.add_argument('--app-dir', type=Path, default=Path(os.environ.get('E2AB_APP_DIR') or root / 'ebook2audiobook'),
                        help='e2ab installation root (or its lib folder)')
    parser.add_argument('--voice', type=Path, help='Use explicit original voice WAV when the session copy no longer exists')
    parser.add_argument('--output', type=Path, help='Finished repaired .webm; default in repair-dir')
    parser.add_argument('--output-link-dir', type=Path, default=root / 'Output',
                        help='Hardlink destination (default: Output under E2AB_WORKSPACE)')
    parser.add_argument('--no-output-link', action='store_true', help='Do not create the production Output hardlink')
    parser.add_argument('--bitrate', default='40k')
    parser.add_argument('--samplerate', type=int, default=24000)
    parser.add_argument('--apply', action='store_true', help='Perform XTTS synthesis and rebuild; default is dry-run')
    args = parser.parse_args()
    session_dir = (args.session_dir or select_book(args.tmp_dir)).resolve()
    dictionary = (args.dictionary or select_dictionary(args.dictionary_dir)).resolve()
    repair_dir = (args.repair_dir or session_dir.parent / f'{session_dir.name}_PronRepair').resolve()
    plan = load_plan(session_dir, dictionary, repair_dir, epub=args.epub, epub_library=args.epub_library)
    repair_dir.mkdir(parents=True, exist_ok=True)
    manifest = repair_dir / 'repair_manifest.json'
    manifest.write_text(json.dumps(plan, ensure_ascii=False, indent=2), encoding='utf-8')
    print(f"Saved: {manifest}")
    print(f"Total segments: {plan['total_sentences']:,} | Affected: {plan['affected_sentences']:,} | "
          f"Blocks: {plan['affected_blocks']} | Occurrences: {plan['replacement_occurrences']}")
    print('Source EPUB:', plan['source_epub'])
    print('EPUB recovered:', plan['epub_recovered_occurrences'], '| Align:', plan['epub_alignment'])
    print('Changes:', json.dumps(plan['replacements_by_word'], ensure_ascii=False))
    if args.apply:
        output = (args.output or repair_dir / f'{safe_stem(book_title(plan))}_REPAIRED.webm').resolve()
        apply(plan, app_dir=args.app_dir.expanduser().resolve(), voice_override=args.voice,
              output_file=output, bitrate=args.bitrate, samplerate=args.samplerate,
              output_link_dir=None if args.no_output_link else args.output_link_dir.expanduser().resolve())
    else:
        print('DRY RUN only; no audio modified. Use --apply when ready.')


if __name__ == '__main__':
    main()
