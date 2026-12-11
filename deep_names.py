"""Extra path candidates derived solely from the current client's verified resources."""
from collections import defaultdict
from pathlib import Path
import re
import string
import subprocess
import tempfile
import zlib

import nfs_unpack as nfs
from format_names import (recover_actor_setup_names, recover_compound_tables, recover_database_tables, recover_extensionless_cutscenes, recover_font_caches, recover_font_faces,
                          recover_large_model_references, recover_layouts,
                          recover_map_filename_variants, recover_map_layers, recover_map_local_textures, recover_map_object_textures,
                          recover_map_texture_aliases, recover_memory_textures, recover_model_sequences, recover_numbered_cutscenes,
                          recover_panel_variants, recover_short_asset_names, recover_skill_display_names, recover_specialized_client_assets, recover_water_texture_variants)


RESOURCE_SUFFIXES = frozenset(('dds', 'nif', 'kf', 'layout', 'txt', 'ini', 'imageset', 'xml', 'font', 'tga', 'png'))
TEXTURE_VARIANTS = (
    '', '_n', '_nrm', '_normal', '_b', '_d', '_s', '_h', '_mask', '_spec',
    '_001', '_02', '_03', '_0', '_00', '_cn', '_tw', '_en', '_jp', '_hd',
    '-hd', '_hd_us', 'a', 'b', 'c', 'd', 'n', '001', '01', '1', '01a', '01b',
    '02a', '02b', 'chead', '_01a', '_01b', 's01', 's01a',
)
TEXTURE_MODIFIERS = (
    '_glow', '_specular', '_emission', '_bc', '_diff', '_bl', '_normalmap',
    '_bump', '_des', '_diffuse', '_tex', '_color', '_rgb', '_alpha', '_a',
    '_ao', '_m', '_h', '_mt', '_old', '_en-us', '_kr', '_ru', '_ja', '_ko',
    '_id', '_vn', '_sg', '_zh', '_hk', '_us', '_hd_de', '_hd_es', '_hd_th',
    '_hd_pt', '_hd_zh', '_hd_fr', '_hd_en', '_hd_jp', '_hd_cn', '_hd_tw',
)
TEXTURE_REFERENCE = re.compile(rb'(?i)([a-z0-9_#/\\.-]{3,110})\.dds')
NUMERIC_PAIR = re.compile(r'(?=(\d{2}))')


def split_tail(tail):
    stem, _, ext = tail.rpartition('.')
    return stem, ext


def texture_variants(stem, suffixes):
    root = re.sub(r'(?:_[a-z]{1,5}|(?<=\d)[a-z])$', '', stem)
    return {f'{base}{suffix}.dds' for base in (stem, root) for suffix in suffixes}


def expand_tails(tails):
    variants = set()
    for tail in tails:
        stem, ext = split_tail(tail)
        if ext not in RESOURCE_SUFFIXES:
            continue
        if ext == 'dds':
            variants.update(texture_variants(stem, TEXTURE_VARIANTS))
        for i, char in enumerate(stem):
            if char.isdigit():
                replacements = string.digits
            elif i == len(stem) - 1 and char.isalpha():
                replacements = string.ascii_lowercase
            elif char in '_-':
                replacements = '-_' if char == '_' else '_-'
                variants.add(f'{stem[:i]}{stem[i+1:]}.{ext}')
            else:
                continue
            variants.update(f'{stem[:i]}{value}{stem[i+1:]}.{ext}' for value in replacements)
    return variants


def edit_tails(tails):
    variants = set(tails)
    for tail in tails:
        stem, ext = split_tail(tail)
        if ext not in RESOURCE_SUFFIXES:
            continue
        if ext == 'dds':
            variants.update(texture_variants(stem, TEXTURE_MODIFIERS))
        for i, char in enumerate(stem):
            alphabet = string.digits if char.isdigit() else string.ascii_lowercase if char.isalpha() else '_-'
            variants.add(f'{stem[:i]}{stem[i+1:]}.{ext}')
            variants.update(f'{stem[:i]}{other}{stem[i+1:]}.{ext}' for other in alphabet)
            if i and char != stem[i-1]:
                variants.add(f'{stem[:i-1]}{char}{stem[i-1]}{stem[i+1:]}.{ext}')
            if i and (char.isdigit() or stem[i-1].isdigit()):
                variants.update(f'{stem[:i]}{digit}{stem[i:]}.{ext}' for digit in string.digits)
        if stem and stem[-1].isdigit():
            variants.update(f'{stem}{digit}.{ext}' for digit in string.digits)
    return variants


def expand_numeric_pairs(tails):
    variants = set(tails)
    languages = ('de', 'en', 'es', 'fr', 'jp', 'kr', 'pt', 'ru', 'th', 'tw',
                 'us', 'cn', 'vn', 'id', 'sg', 'hk', 'ko', 'ja', 'zh')
    for tail in tails:
        stem, ext = split_tail(tail)
        if ext not in RESOURCE_SUFFIXES:
            continue
        for match in NUMERIC_PAIR.finditer(stem):
            pos = match.start()
            variants.update(f'{stem[:pos]}{value:02d}{stem[pos+2:]}.{ext}' for value in range(100))
            variants.update(f'{stem[:pos]}{sep}{stem[pos:]}.{ext}' for sep in ('_', '-'))
        if ext in ('dds', 'txt'):
            variants.update(f'{stem}_{language}.{ext}' for language in languages)
    return variants


def read_resource_headers(source, names):
    groups = defaultdict(list)
    for key in names.index.keys() - names.found.keys():
        groups[names.locations[key]].append(key)
    headers = {}
    for relative, keys in groups.items():
        path = source / relative
        with path.open('rb') as stream:
            size = path.stat().st_size
            for key in sorted(keys, key=lambda k: names.index[k][0]):
                offset = names.index[key][0]
                stream.seek(offset)
                length = nfs.resource_compressed_size(stream.read(16), key, size - offset - 16)
                headers[key] = zlib.decompressobj().decompress(stream.read(min(length, 1024)), 1500)
    return headers


def recover_related_extensions(names, headers):
    candidates = set()
    for path in names.paths:
        directory, _, filename = path.rpartition('/')
        stem, ext = split_tail(filename)
        if ext in ('dds', 'ifl', 'png', 'tga'):
            candidates.update(f'{stem}.{suffix}' for suffix in ('ifl', 'dds', 'png', 'tga', 'imageset', 'layout'))
        if directory == 'data/db' and re.fullmatch(r'[a-z]_[\w-]+', stem, re.ASCII):
            candidates.update(f'{prefix}{stem[1:]}.ini' for prefix in 'cst')
    for key, header in headers.items():
        if key in names.found or header.startswith(b'DDS '):
            continue
        for match in TEXTURE_REFERENCE.finditer(header):
            stem = match.group(1).decode('ascii').replace('\\', '/').lower().rsplit('/', 1)[-1]
            for trim in range(4):
                base = stem[:len(stem) - trim]
                if len(base) > 4:
                    candidates.update((base, base + '.dds', base + '.ifl'))
    names.match_filenames(candidates, 'client-related-extension')


def observed_tails(names):
    return {filename[4:] for path in names.paths
            for filename in (path.rsplit('/', 1)[-1],) if len(filename) >= 4}


def match_native(exe, names, tails, headers):
    """Run the numeric matcher in temporary files next to the application."""
    from core import application_dir
    working = application_dir() / '.local'
    working.mkdir(exist_ok=True)
    directories = {''}
    for path in names.paths:
        directory = path.rpartition('/')[0]
        if not directory.endswith(('/dark', '/alpha')):
            directories.add(directory)
    directories |= {f'{d}/translate' if d else 'translate' for d in directories}
    with tempfile.TemporaryDirectory(prefix='match-', dir=working) as temporary:
        root = Path(temporary)
        with (root / 'keys.tsv').open('w', encoding='ascii') as output:
            for key in names.index.keys() - names.found.keys():
                bucket = names.locations[key].rsplit('/', 1)[-1]
                kind = 'dds' if headers[key].startswith(b'DDS ') else '?'
                output.write(f'{bucket}\t{key:016x}\t{kind}\n')
        (root / 'directories.txt').write_text('\n'.join(sorted(directories)) + '\n', encoding='ascii')
        (root / 'tails.txt').write_text('\n'.join(sorted(tails)) + '\n', encoding='ascii')
        subprocess.run([str(exe), str(root)], check=True, creationflags=subprocess.CREATE_NO_WINDOW)
        for candidate in (root / 'matches.txt').read_text(encoding='utf-8').splitlines():
            names.offer(candidate, 'client-variant-tail')


def recover_texture_suffixes(names):
    suffixes = ('', '_nrm', '_normal', '_n', '_bump', '_01', '_02', '_hd', '_spec',
                '_d', '_s', 'a', 'b', 'c', 'n', '001', '01', '02', '03', '_0',
                '0', '_mask', '_diffuse', '_light', '_shadow')
    for path in sorted(names.paths):
        if not path.endswith('.dds'):
            continue
        directory, _, filename = path.rpartition('/')
        stem = re.sub(r'(?:_[a-z]{1,4}|[nsc])$', '', filename[:-4])
        for suffix in suffixes:
            candidate = f'{directory}/{stem}{suffix}.dds'.lstrip('/')
            if nfs.path_key(candidate) in names.index:
                names.offer(candidate, 'client-texture-suffix')


def recover_asset_suffixes(names):
    """Check sibling names in the same directory and container."""
    pending_keys = names.index.keys() - names.found.keys()
    pending_buckets = {names.locations[key].rsplit('/', 1)[-1] for key in pending_keys}
    layout_suffixes = ('new', '_new', 'old', '_old', 'v2', '_v2', 'newv2', '_newv2')
    layout_suffixes += tuple(f'_{players}p' for players in range(1, 9))
    variant_suffixes = ('_1', '_2', '_3', '_01', '_02', '_03', ' ')
    model_suffixes = tuple(f'{delimiter}{number:02d}'
                           for delimiter in ('', '_') for number in range(10))
    alpha_suffixes = ('r', 'g', 'b', 'a') + tuple(f'-{number}' for number in range(10))
    for path in sorted(names.paths):
        directory, separator, filename = path.rpartition('/')
        stem, extension = split_tail(filename)
        if len(stem) < 4 or extension not in ('dds', 'layout', 'kf', 'txt', 'nif', 'png'):
            continue
        if f'{nfs.name_hash(filename[:4], 32):08x}' not in pending_buckets:
            continue
        suffixes = layout_suffixes if extension == 'layout' else variant_suffixes
        if extension == 'dds':
            suffixes += ('_',)
        if extension == 'png':
            suffixes = ('_',)
        elif extension == 'nif':
            suffixes += model_suffixes + ('_nb', 'small')
        elif extension == 'dds' and stem.startswith('alphamap') and stem[-1].isdigit():
            suffixes += alpha_suffixes
        if extension in ('dds', 'layout') and stem[-1].isalpha():
            for number in range(2, 10):
                candidate = f'{directory}{separator}{stem}{number}.{extension}'
                if nfs.path_key(candidate) in pending_keys:
                    names.offer(candidate, 'client-asset-number-suffix')
        for suffix in suffixes:
            candidate = f'{directory}{separator}{stem}{suffix}.{extension}'
            if nfs.path_key(candidate) in pending_keys:
                names.offer(candidate, 'client-asset-sibling-suffix')


def recover_numbered_texture_spellings(names, headers):
    pending = names.index.keys() - names.found.keys()
    buckets = {names.locations[key].rsplit('/', 1)[-1] for key in pending
               if headers[key].startswith(b'DDS ')}
    icon_groups = set()
    candidates = set()
    for path in names.paths:
        directory, _, filename = path.rpartition('/')
        if not filename.endswith('.dds') or f'{nfs.name_hash(filename[:4], 32):08x}' not in buckets:
            continue
        stem = filename[:-4]
        if directory == 'ui/itemicon' and re.fullmatch(r'k\d{5}', stem):
            icon_groups.add(stem[:4])
        elif directory == 'char/texture' and re.fullmatch(r'b\d{3}s\d{2}[ab]', stem):
            candidates.add(f'{directory}/{stem[:4]}f{stem[4:]}.dds')
        elif directory == 'map/texture' and re.fullmatch(r'c\d{3}', stem):
            candidates.update(f'{directory}/{stem}-{number:03d}.dds' for number in range(1000))
        elif directory == 'map/texture' and re.fullmatch(r'ud\d{5}', stem):
            candidates.update(f'{directory}/{stem}{variant}{number}_b.dds'
                              for variant in ('a', 'b') for number in range(10))
    candidates.update(f'ui/itemicon/{group}{number:02d} .dds'
                      for group in icon_groups for number in range(100))
    for path in sorted(candidates):
        key = nfs.path_key(path)
        if key in pending and headers[key].startswith(b'DDS '):
            names.offer(path, 'client-texture-spelling-variant')


def recover_effect_texture_lists(names):
    pending = names.index.keys() - names.found.keys()
    buckets = {names.locations[key].rsplit('/', 1)[-1] for key in pending}
    for path in sorted(names.paths):
        if not path.startswith('effect/model/') or not path.endswith('.nif'):
            continue
        stem = path.rsplit('/', 1)[-1][:-4]
        if not re.fullmatch(r's\d{5,7}', stem):
            continue
        if f'{nfs.name_hash(stem[:4], 32):08x}' not in buckets:
            continue
        for frame in range(100):
            candidate = f'effect/texture/{stem}{frame:02d}.ifl'
            if nfs.path_key(candidate) in pending:
                names.offer(candidate, 'client-effect-model-texture-list')


def recover_deep_variants(source, names, progress=None):
    from core import application_dir
    from automatic_names import recover_filename_tails, expand_observed_names

    if names.index.keys() == names.found.keys():
        return
    executable = application_dir() / 'TailMatcher.exe'
    if not executable.is_file():
        executable = application_dir() / '.local' / 'build-temp' / 'TailMatcher.exe'
    headers = read_resource_headers(source, names)
    base = observed_tails(names)
    searched = set(base)
    for number, generator in enumerate((expand_tails, edit_tails, expand_numeric_pairs), 1):
        tails = generator(observed_tails(names)) - searched
        searched.update(tails)
        if progress:
            progress('核对文件名变体', number, 3)
        if tails:
            if executable.is_file() and hasattr(subprocess, 'CREATE_NO_WINDOW'):
                match_native(executable, names, tails, headers)
            else:
                recover_filename_tails(names, progress, tails=tails)
        if number == 1:
            for _ in range(3):
                expand_observed_names(names, ('cn', 'de', 'en', 'es', 'fr', 'jp', 'pt', 'th', 'tw', 'us'))
            recover_texture_suffixes(names)
    recover_related_extensions(names, headers)
    recover_panel_variants(names)
    recover_map_layers(names)
    recover_map_filename_variants(names, headers)
    recover_map_texture_aliases(names)
    recover_water_texture_variants(names, headers)
    recover_map_object_textures(names, headers)
    recover_map_local_textures(names)
    recover_layouts(source, names, headers)
    recover_font_caches(names, headers)
    recover_font_faces(names, headers)
    recover_memory_textures(names, headers)
    recover_short_asset_names(names, headers)
    recover_specialized_client_assets(names, headers)
    recover_database_tables(source, names)
    recover_compound_tables(source, names)
    recover_numbered_cutscenes(names)
    recover_skill_display_names(names, headers)
    recover_actor_setup_names(names, headers)
    recover_extensionless_cutscenes(names)
    recover_large_model_references(source, names)
    recover_model_sequences(source, names, headers)
    recover_asset_suffixes(names)
    recover_numbered_texture_spellings(names, headers)
    recover_effect_texture_lists(names)
