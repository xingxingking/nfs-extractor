"""Recover name candidates from local client evidence, never from hash guesses alone."""
import collections
from functools import lru_cache
import hashlib
from itertools import product
from string import ascii_lowercase
import os
import re
from pathlib import Path

import nfs_unpack as nfs

TOKENS=re.compile(rb'[A-Za-z0-9_#./\\-]{3,180}')
PROGRAM_DIRECTORIES = re.compile(
    rb'(?:(?<=\x00)|\A)(?:\.[/\\]|[/\\])?'
    rb'(?:[A-Za-z][A-Za-z0-9_-]{1,35}[/\\]){1,5}(?=\x00|%|\*)'
)
TEXT_EXTENSIONS={'.ini','.txt','.xml','.layout','.imageset','.csv','.json','.cfg','.lua','.cs'}
RESOURCE_EXTENSIONS=TEXT_EXTENSIONS|{'.dds','.png','.jpg','.jpeg','.tga','.bmp','.nif','.kf','.wav','.ogg','.mp3','.smp','.pgp','.ssmp','.csm','.pvr'}
REFERENCE_EXTENSIONS=TEXT_EXTENSIONS|{'.nif','.kf','.kfm','.csm','.area','.imageset','.looknfeel','.scheme','.ifl','.fsm','.fsmp','.smp2','.wte'}
RESOURCE_EXTENSIONS |= REFERENCE_EXTENSIONS | {'.font', '.ttf'}


FORMAT_TOKEN = re.compile(rb'[A-Za-z0-9_./\\%#-]{4,130}\.[A-Za-z0-9]{2,8}')
BARE_FORMAT = re.compile(
    rb'(?:(?<=\x00)|\A)[A-Za-z][A-Za-z0-9_-]{0,28}%(?:0?\d{0,2})(?:h|l)?[du](?=\x00)'
)
FORMAT_SLOT = re.compile(r'%(0?\d?)(?:h|l)?([dusc])')
NUMBER_RUN = re.compile(r'\d{1,6}')
MAP_REFERENCE = re.compile(rb'(?i)([a-z0-9_]{3,24})\.(?:smp2?|ssmp|fsmp|fsm|nif)(?![a-z0-9])')
MODEL_REFERENCE = re.compile(rb'(?i)[/\\]model[/\\]([a-z0-9_-]{3,64})\.nif\b')

TEXTURE_ENDINGS = re.compile(r'(?<=\d)[a-z]$')


def program_filenames(templates, languages):
    for template in sorted(templates):
        filename = template.rsplit('/', 1)[-1]
        slots = list(FORMAT_SLOT.finditer(filename))
        if not slots or slots[0].group() == '%s' or filename.count('%') != len(slots):
            continue
        fragment_ends = [0, *(slot.end() for slot in slots)]
        fragments = [filename[start:slot.start()]
                     for start, slot in zip(fragment_ends, slots)]
        pools = []
        combinations = 1
        for slot in slots:
            width, kind = slot.groups()
            width = int(width or 0)
            if kind == 'c':
                values = ascii_lowercase
            elif kind == 's':
                values = languages
            else:
                max_count = 100_000 if filename.endswith('.txt') else 10_000
                limit = min(10 ** (width or 3), max_count)
                values = tuple(f'{number:0{width}d}' for number in range(limit))
            combinations *= len(values)
            pools.append(values)
        if combinations > 100_000:
            continue
        suffix = filename[slots[-1].end():]
        for arguments in product(*pools):
            yield ''.join(fragment + value for fragment, value in zip(fragments, arguments)) + suffix


def expand_observed_names(names, languages, progress=None):
    """Generate nearby names from paths already verified against this client's index."""
    pending = {names.locations[key].rsplit('/', 1)[-1]
               for key in names.index.keys() - names.found.keys()}

    @lru_cache(maxsize=50_000)
    def relevant(prefix):
        return f'{nfs.name_hash(prefix, 32):08x}' in pending

    def check(directory, filename, origin):
        if relevant(filename[:4]) and nfs.name_hash(filename + directory) in names.index:
            names.offer(f'{directory}/{filename}'.lstrip('/'), origin)

    families = collections.defaultdict(set)
    for path in sorted(names.paths):
        directory, _, filename = path.rpartition('/')
        for match in NUMBER_RUN.finditer(filename):
            family = (directory, filename[:match.start()], filename[match.end():], len(match[0]))
            families[family].add(int(match[0]))
        if filename.endswith('.dds') and relevant(filename[:4]):
            stem = filename[:-4]
            if TEXTURE_ENDINGS.search(stem):
                for layer in 'abcdef':
                    check(directory, stem[:-1] + layer + '.dds', 'observed-texture-layer')
            if stem.endswith('_') or directory.endswith(('loadingframe', '/translate')):
                base = stem.rstrip('_')
                for language in languages:
                    check(directory, f'{base}_{language}.dds', 'client-language-variant')

    if progress:
        progress('核对客户端编号规律', 0, len(families))
    for step, ((directory, prefix, suffix, width), observed) in enumerate(families.items(), 1):
        if len(prefix) >= 4 and not relevant(prefix[:4]):
            continue
        lowest, highest = min(observed), max(observed)
        if len(observed) >= 3 and highest - lowest <= 1500:
            numbers = range(max(0, lowest - 12), min(10 ** width, highest + 13))
        else:
            numbers = {value for number in observed
                       for value in range(max(0, number - 4), min(10 ** width, number + 5))}
        for number in numbers:
            if number not in observed:
                check(directory, f'{prefix}{number:0{width}d}{suffix}', 'observed-numbered-family')
        if progress and step % 1000 == 0:
            progress('核对客户端编号规律', step, len(families))


def recover_translation_tables(names, languages):
    stems = {
        filename[2:-4]
        for path in names.paths
        for directory, _, filename in [path.rpartition('/')]
        if directory == 'data/db' and filename.startswith(('c_', 's_')) and filename.endswith('.ini')
    }
    for stem in sorted(stems):
        for language in languages:
            path = f'data/db/t_{stem}_{language}.ini'
            if nfs.path_key(path) in names.index:
                names.offer(path, 'client-translation-table-variant')


def recover_terrain_maps(names, map_stems=()):
    """Check numeric tile names under the map model tree."""
    if 'map/model' not in names.dirs:
        return
    pending = collections.defaultdict(set)
    for key in names.index.keys() - names.found.keys():
        pending[names.locations[key].rsplit('/', 1)[-1]].add(key)
    def check(directory, filename):
        if nfs.path_key(f'{directory}/{filename}') in names.index:
            names.offer(f'{directory}/{filename}', 'client-map-number-pattern')

    stems = sorted(set(map_stems) | {f's{number:03d}' for number in range(1000)})
    for stem in stems:
        for extension in ('area', 'fsm', 'ini', 'wte', 'nif', 'smp2'):
            check(f'map/model/{stem}', f'{stem}.{extension}')
        for side in ('in', 'out'):
            check(f'map/model/{stem}', f'{stem}_camera_{side}.nif')
        for extension in ('fsmp', 'pgp', 'smp', 'ssmp', 'smp2'):
            check('map/sknodemap', f'{stem}.{extension}')
        for extension in ('ini', 'csm'):
            check('data/scene', f'{stem}.{extension}')
    for layer in ('dark', 'alpha'):
        tiles = []
        for number in range(1024):
            filename = f'{number}{layer}map.dds'
            bucket = f'{nfs.name_hash(filename[:4], 32):08x}'
            if bucket in pending:
                tiles.append((filename, nfs.name_hash(filename), pending[bucket]))
        for stem in stems:
            directory = f'map/model/{stem}/{layer}'
            suffix = directory.encode('ascii')
            for filename, initial_hash, keys in tiles:
                value = initial_hash
                for byte in suffix:
                    value = ((value * 16777619) ^ byte) & 0xffffffffffffffff
                if value in keys:
                    names.offer(f'{directory}/{filename}', 'client-terrain-tile-pattern')


def recover_scene_map_siblings(names):
    """Check map data beside scenes whose numeric IDs were confirmed by discovery."""
    scene_stems = {Path(path).stem for path in names.paths if path.startswith('data/scene/')}
    pending = names.index.keys() - names.found.keys()
    for stem in sorted(scene_stems):
        if not re.fullmatch(r's\d{3,6}', stem):
            continue
        filenames = [f'{stem}.{extension}' for extension in ('area', 'fsm', 'ini', 'wte', 'nif', 'smp2')]
        filenames.append(f'local-{stem[1:]}.ini')
        for filename in filenames:
            path = f'map/model/{stem}/{filename}'
            if nfs.path_key(path) in pending:
                names.offer(path, 'client-map-scene-sibling')


def recover_filename_tails(names, progress=None, *, tails=None):
    """Reuse observed filename endings with prefixes verified by the container hash."""
    scale = 16777619
    mask32, mask64 = (1 << 32) - 1, (1 << 64) - 1
    inverse32 = pow(scale, -1, 1 << 32)
    inverse64 = pow(scale, -1, 1 << 64)
    alphabet = (ascii_lowercase + "0123456789_#- !@%&()+,;=[]{}.'~^").encode('ascii')
    prefix_halves = {(a * scale ^ b) & mask32: bytes((a, b))
                     for a, b in product(alphabet, repeat=2)}
    groups = collections.defaultdict(list)
    for key in names.index.keys() - names.found.keys():
        bucket = int(names.locations[key].rsplit('/', 1)[-1], 16)
        groups[bucket].append(key)
    observed = set()
    known_dirs = {''}
    for path in names.paths:
        directory, _, filename = path.rpartition('/')
        if not directory.endswith(('/dark', '/alpha')):
            known_dirs.add(directory)
        if len(filename) >= 4:
            observed.add(filename[4:])
    known_dirs |= {f'{d}/translate' if d else 'translate' for d in known_dirs}
    directories = [(d, d.encode('ascii')[::-1]) for d in sorted(known_dirs)]
    encoded_tails = [(t, t.encode('ascii')) for t in sorted(observed if tails is None else tails)]
    if progress:
        progress('核对容器文件名前缀', 0, len(groups))
    for step, (bucket, keys) in enumerate(groups.items(), 1):
        prefixes = []
        for c, d in product(alphabet, repeat=2):
            left = ((((bucket ^ d) * inverse32 & mask32) ^ c) * inverse32) & mask32
            if left in prefix_halves:
                prefix = (prefix_halves[left] + bytes((c, d))).decode('ascii')
                prefixes.append((prefix, nfs.name_hash(prefix)))
        if prefixes:
            filename_hashes = collections.defaultdict(list)
            for key in keys:
                for directory, suffix in directories:
                    value = key
                    for byte in suffix:
                        value = ((value ^ byte) * inverse64) & mask64
                    filename_hashes[value].append(directory)
            for prefix, value in prefixes:
                for tail, encoded in encoded_tails:
                    key = value
                    for byte in encoded:
                        key = ((key * scale) ^ byte) & mask64
                    for directory in filename_hashes.get(key, ()):
                        names.offer(f'{directory}/{prefix}{tail}'.lstrip('/'), 'client-container-prefix-family')
        if progress and step % 25 == 0:
            progress('核对容器文件名前缀', step, len(groups))


def discover(source,index,locations,names,progress=None):
    baseline=set(names.found)
    filenames=set()
    words=set()
    skipped=[]
    seen_payloads=set()
    program_directories = set()
    program_templates = set()
    bare_templates = set()
    map_stems = set()
    animation_sets = set()
    languages = tuple(sorted({p.stem.rsplit('_', 1)[-1].lower() for p in source.glob('GameDataTranslateFileList_*.txt')}
                             | {'en', 'jp', 'tw', 'us'}))
    resource_subdirs = set()
    remaining_groups={locations[k].split('/')[-1] for k in index.keys()-names.found.keys()}
    @lru_cache(maxsize=4096)
    def relevant(prefix):
        return f'{nfs.name_hash(prefix,32):08x}' in remaining_groups

    @lru_cache(maxsize=65536)
    def expand_token(encoded):
        token = encoded.decode('ascii').replace('\x5c', '/').lower()
        filename = token.rsplit('/', 1)[-1]
        suffix = Path(filename).suffix
        if suffix in RESOURCE_EXTENSIONS:
            candidates = filenames
        elif re.fullmatch('[a-z0-9#][a-z0-9_#-]{2,100}', filename):
            candidates = words
        else:
            return None
        for base in (filename, re.sub(r'^(?:11p|12p)_?', '', filename)):
            for prefix in ('', 'en_', 'jp_'):
                candidate = prefix + base
                if relevant(candidate[:4]):
                    candidates.add(candidate)
        return token if candidates is filenames else None

    def consume_program_directories(raw):
        # Some loaders append their extension to the name stored in the executable.
        if re.search(rb'\x00_autosave\.txt\x00', raw, re.I):
            names.offer('cutscene/_autosave.txt.txt', 'client-program-scene-name')
        # The axis helper names are emitted as eight-byte x64 immediates.
        for match in re.finditer(rb'\x48\xb8(circles[xyz])', raw):
            stem = match[1].decode('ascii')
            names.offer(f'item/model/{stem}.nif', 'client-program-axis-model')
        bare_templates.update(match.group().decode('ascii').lower()
                              for match in BARE_FORMAT.finditer(raw))
        for match in FORMAT_TOKEN.finditer(raw):
            token = match.group()
            if b'%' in token:
                template = token.decode('ascii').replace(chr(92), '/').lower()
                if Path(template).suffix in RESOURCE_EXTENSIONS:
                    program_templates.add(template)
        for match in PROGRAM_DIRECTORIES.finditer(raw):
            path = match.group().decode('ascii').replace(chr(92), '/')
            program_directories.add(path.removeprefix('./').strip('/').lower())
        # Some asset loaders concatenate a root and a separate resource subdirectory.
        for part in ('animation', 'model', 'texture'):
            if re.search(rb'(?<![a-z])' + part.encode('ascii') + rb'(?=s?[/\\\x00])', raw, re.I):
                resource_subdirs.add(part)

    def consume(raw,origin):
        if raw.startswith((b'[globe_data]', b'\x06\x00SMP2.0')):
            map_stems.update(match.group(1).decode('ascii').lower()
                             for match in MAP_REFERENCE.finditer(raw[:512]))
        if raw.startswith(b';Gamebryo KFM'):
            match = MODEL_REFERENCE.search(raw, 0, 256)
            if match:
                animation_sets.add(match.group(1).decode('ascii').lower() + '.kfm')

        fingerprint=hashlib.sha256(raw).digest()
        if fingerprint in seen_payloads:return
        seen_payloads.add(fingerprint)
        # ASCII resource paths are also embedded in UTF-16 strings in some clients.
        buffers=[raw]
        if b'\x00' in raw[:4096]:
            for match in re.finditer(rb'(?:[\x20-\x7e]\x00){4,256}',raw):
                buffers.append(match.group()[::2])
        for buffer in buffers:
            for match in TOKENS.finditer(buffer):
                token = expand_token(match.group())
                if token is not None:
                    names.offer(token, origin)
    if progress:
        progress('扫描客户端散文件', 0, 0)
    loose_count=0
    for directory,subdirs,files in os.walk(source,followlinks=False):
        subdirs[:]=[d for d in subdirs if d.lower() not in ('nfs','.git','cache','logs','log','screenshots')]
        for filename in files:
            path=Path(directory)/filename
            ext=path.suffix.lower()
            is_program=path.parent==source and (ext in ('.exe','.bin') or path.name.lower() == 'game.bin1')
            if ext not in TEXT_EXTENSIONS and not is_program:continue
            if not path.resolve().is_relative_to(source):continue
            if path.stat().st_size > 64*1024*1024:
                skipped.append(dict(resource=path.relative_to(source).as_posix(),reason='over-64-MiB'))
                continue
            try:
                raw = path.read_bytes()
                if is_program:
                    consume_program_directories(raw)
                consume(raw,'client/'+path.relative_to(source).as_posix())
                loose_count+=1
            except OSError as error:
                skipped.append(dict(resource=path.relative_to(source).as_posix(),reason=type(error).__name__))
    names.dirs.update(program_directories)
    if 'map/model' in program_directories:
        names.dirs.update(('map/model/object', 'map/model/sky', 'map/sknodemap'))
    roots = {directory.split('/', 1)[0] for directory in program_directories if '/' in directory}
    roots.update(directory for directory in program_directories if len(directory) > 3 and '/' not in directory)
    names.dirs.update(roots)
    names.dirs.update(f'{root}/{part}' for root in roots for part in resource_subdirs)
    print(f'自动搜名：读取 {loose_count} 个客户端散文件，继续扫描包内脚本和布局。',flush=True)
    groups=collections.defaultdict(list)
    for key,entry in index.items():
        known=names.found.get(key)
        if entry[1] > 24*1024*1024:continue
        if known is None or Path(known[0]).suffix.lower() in REFERENCE_EXTENSIONS:
            groups[locations[key]].append(key)
    total = sum(map(len, groups.values()))
    processed = resources = 0
    if progress:
        progress('扫描包内候选资源', 0, total)
    for container,keys in groups.items():
        path=source/container
        with path.open('rb') as stream:
            size=path.stat().st_size
            for key in keys:
                offset,length,_,_=index[key]
                raw,_=nfs.read_resource(stream,offset,key,length,size)
                processed += 1
                if progress and (processed % 100 == 0 or processed == total):
                    progress('扫描包内候选资源', processed, total)
                if raw.startswith((b'DDS ',b'\x89PNG',b'\xff\xd8',b'OggS')):continue
                consume(raw,'resource/'+f'{key:016x}')
                resources+=1
                if resources%2000==0:
                    print(f'自动搜名：扫描 {resources} 个文本候选资源，新确认 {len(names.found)-len(baseline)} 个名称。',flush=True)
    if progress:
        progress('核对候选文件名', 0, 0)
    names.match_filenames(filenames, 'client-resource-reference')
    names.match_filenames(
        (word + extension for word in words
         for extension in ('.dds', '.png', '.tga', '.jpg', '.bmp', '.txt', '.cs',
                           '.nif', '.kf', '.kfm', '.smp', '.csm', '.xml', '.layout')),
        'client-resource-token',
    )
    names.match_filenames(program_filenames(program_templates, languages), 'client-program-template')
    if 'cutscene' in names.dirs:
        names.match_filenames(
            program_filenames((template + '.txt' for template in bare_templates), languages),
            'client-cutscene-template',
        )
    recover_translation_tables(names, languages)
    if progress:
        progress('核对地图瓦片路径', 0, 0)
    recover_terrain_maps(names, map_stems)
    names.match_filenames(animation_sets, 'client-model-animation-set')
    for _ in range(3):
        confirmed = len(names.found)
        expand_observed_names(names, languages, progress)
        if len(names.found) == confirmed:
            break
    names.expand()
    recover_filename_tails(names, progress)
    from deep_names import recover_deep_variants
    recover_deep_variants(source, names, progress)
    recover_scene_map_siblings(names)
    added={f'{key:016x}':dict(path=value[0],source=value[1]) for key,value in names.found.items() if key not in baseline}
    result=dict(loose_files_scanned=loose_count,text_candidates_scanned=resources,
        filename_candidates=len(filenames),word_candidates=len(words),
        program_directory_candidates=sorted(program_directories),
        program_filename_templates=sorted(program_templates),confirmed_additions=added,skipped=skipped)
    print(f'自动搜名完成：新增 {len(added)} 条哈希确认路径。',flush=True)
    return result
