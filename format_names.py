"""Recover names from format-specific evidence found in the current client."""
from collections import defaultdict
import itertools
import re
import zlib

import nfs_unpack as nfs


WINDOW_NAME = re.compile(rb'(?i)<Window\b[^>]{0,260}\bName\s*=\s*"([^"]{1,120})"')
NAME_PART = re.compile(rb'[a-zA-Z0-9_-]{3,}')
WINDOW_ENDING = re.compile(r'(wnd|dlg|ui|panel|frame|window|layout|item|list)$')
WINDOW_SUFFIXES = (
    '', 'wnd', 'dlg', 'ui', 'item', 'panel', 'frame', 'window', 'tip', 'view',
    'layout', 'list', 'itemwnd', 'itemdlg', 'new', 'v2', '_tw', '_new', '_v2',
)
WINDOW_PREFIXES = (
    '', 'family', 'old', 'new', 'elf', 'ui', 'itemmall', 'eudemon', 'character',
    'player', 'arena', 'activity', 'collection', 'option', 'messageboard', 'chan',
    'change', 'common', 'bag', 'skill', 'skillview', 'skillpreview', 'select',
    'selectcharacter', 'dialog', 'school', 'help', 'adventure', 'achievement',
    'lucky', 'personal', 'town', 'equipment', 'card', 'job',
)
WINDOW_ALIASES = {
    'creatconfirm': 'familygameconfirm',
    'skytowergroup': 'skytowerselect',
    'weddingfightwnd': 'weddingbattlefield',
    'achiviewwnd': 'achievementviewwnd',
    'fishingrecord': 'fishrecordwnd',
    'actitvieslable': 'activitiesitem',
    'familybattlrrank': 'familybattlerankwnd',
    'familybuildingsetwnd': 'familybuilding',
    'furnitureitemtip': 'housetip',
    'itemmalltopitem': 'itemmailltopitem',
    'msgboard': 'messageboardui',
    'notificationtipwnd': 'nitificationtipwnd',
    'nitificationtipitem': 'notificationtipitem',
    'recommendeventwnd': 'recommendeventswnd',
    'recommenteventitem': 'recommendeventitem',
    'texturetool': 'texturetoo1',
}
# Some archived layouts use feature names while their XML uses shared widget names.
LAYOUT_COMPONENT_ALIASES = (
    (('strengthenwnd', 'weaponneed', 'factorycombobox'), ('newtypestrengthenwnd',)),
    (('commondlg', 'coinnum'), ('arenaenterdlg',)),
    (('auctionitem', 'itemnameframe'), ('auctionbuyitem',)),
    (('auctionitem', 'infoframe'), ('auctionsellcompareitem',)),
    (('auctionsell', 'myauctionsitem'), ('auctionsellmyauctionsitem',)),
    (('balistuifwindow',), ('battlefieldlistui',)),
    (('arenalistitem',), ('bflistitem',)),
    (('commondlg', 'msgtext0', 'simage0'), ('changetypeconfirm',)),
    (('securitycard',), ('cnsecuritycard',)),
    (('fishcastingbarwnd',), ('collectcastingbarwnd',)),
    (('stallinfoitem',), ('collectionreportitem',)),
    (('commondlg', 'autobtn', 'manualbtn'), ('collecttypedlg',)),
    (('commondlg', 'simage1', 'msgtext4'), ('createcharacterconfirm',)),
    (('createcharwnd',), ('createcharacterwnd',)),
    (('arenaraidduelitem',), ('duelfieldjudgeitem',)),
    (('commondlg', 'alignbg', 'expbg', 'energybg'), ('familybattlefinishdlg',)),
    (('familybuildingsetwnd', 'buildingname0'), ('familybuilding_forest', 'familybuilding_mountain')),
    (('familybuildingcenter',), ('familycenter',)),
    (('commondlg', 'moneybg', 'editbox3'), ('familydonatedlg',)),
    (('commondlg', 'image6', 'editbox6'), ('familyjobnamedlg',)),
    (('townfinding',), ('familymemberfindingwnd',)),
    (('commondlg', 'contentpic', 'multedit'), ('familymessagedlg',)),
    (('commondlg', 'privilegebg'), ('familysetprivilegedlg',)),
    (('commondlg', 'minbtn', 'maxbtn'), ('familytaxdlg',)),
    (('commondlg', 'scoreboard', 'killednum'), ('fightzonescoredlg',)),
    (('loverwnd',), ('interpersonwnd',)),
    (('bag_helper',), ('inventoryhelperwnd',)),
    (('jewlrystudy',), ('jewelrystudy',)),
    (('messageboard', 'ownertext'), ('messageboardowner',)),
    (('messageboarddelete', 'posttime'), ('messageboardread',)),
    (('miniinfoexp',), ('miniinfoexperience',)),
    (('messsagewnd', 'editwnd'), ('personalintroeditwnd',)),
    (('commondlg', 'editbox', 'msgtext'), ('playernameinputwnd',)),
    (('radar', 'submenu', 'activities'), ('radaruisubmenu',)),
    (('upanisad',), ('skillsubherownd',)),
    (('slotterritory',), ('slotterritoryselect',)),
    (('arrow', 'body', 'head'), ('spellarrow',)),
    (('commondlg', 'alignbg', 'expbg', 'coinbg'), ('territoryrewarddlg',)),
    (('bagmanagement', 'subweaponcheck'), ('usbagmanagement2',)),
)

MAP_TEXTURE_DIR = re.compile(r'map/model/([a-z0-9_]+)/')


def recover_panel_variants(names):
    for path in sorted(names.paths):
        if path.startswith('ui/panel/') and path.endswith('.dds'):
            candidate = path[:-4] + '-team.dds'
            if nfs.path_key(candidate) in names.index:
                names.offer(candidate, 'client-team-panel')


def recover_map_layers(names):
    stems = {match.group(1) for path in names.paths if (match := MAP_TEXTURE_DIR.match(path))}
    missing = names.index.keys() - names.found.keys()
    for stem, layer, number in itertools.product(sorted(stems), ('alpha', 'dark'), range(128)):
        filename = f'{layer}map{number}.dds'
        for directory in (f'map/model/{stem}', f'map/model/{stem}/{layer}'):
            candidate = f'{directory}/{filename}'
            if nfs.path_key(candidate) in missing:
                names.offer(candidate, 'client-map-layer-order')


def recover_map_texture_aliases(names):
    for path in sorted(names.paths):
        if not path.startswith(('map/texture/', 'effect/texture/')):
            continue
        filename = path.rsplit('/', 1)[-1]
        for directory in ('map/model/texture', 'map/water_texture'):
            candidate = f'{directory}/{filename}'
            if nfs.path_key(candidate) in names.index:
                names.offer(candidate, 'client-map-texture-alias')


def recover_water_texture_variants(names, headers):
    if 'map/texture/water_env.dds' not in names.paths:
        return
    # Older maps store the water setup as a binary configuration alongside map models.
    water_config = 'map/model/s999/watervars.cfg'
    config_key = nfs.path_key(water_config)
    config_header = headers.get(config_key, b'')
    if (config_key not in names.found
            and config_header.startswith(b'\xf4\x902\x01')
            and b'water_env.ddsWaterAni_normal.ifl' in config_header):
        names.offer(water_config, 'client-water-config')

    numbered = (variant for number in range(1, 17)
                for variant in (f'water_env_{number}_', f'water{number}_env'))
    stems = ('water_mud', 'water-lake', *numbered)
    pending = names.index.keys() - names.found.keys()
    for directory, stem in itertools.product(('map/texture', 'map/water_texture'), stems):
        path = f'{directory}/{stem}.dds'
        key = nfs.path_key(path)
        if key in pending and headers[key].startswith(b'DDS '):
            names.offer(path, 'client-water-texture-variant')


def recover_map_filename_variants(names, headers):
    pending = names.index.keys() - names.found.keys()
    for path in sorted(names.paths):
        if not path.startswith(('map/model/', 'map/sknodemap/')):
            continue
        stem, separator, extension = path.rpartition('.')
        if separator and extension in ('area', 'fsm', 'ini', 'smp', 'wte'):
            candidate = f'{stem}..{extension}'
            if nfs.path_key(candidate) in pending:
                names.offer(candidate, 'client-map-double-extension-separator')
        if extension == 'nif':
            scene = stem.rsplit('/', 1)[-1]
            if not re.fullmatch(r's\d{3,6}', scene):
                continue
            candidate = f'map/model/object/{scene}_door.nif'
            key = nfs.path_key(candidate)
            if key in pending and headers[key].startswith(b'Gamebryo File Format'):
                names.offer(candidate, 'client-map-scene-door-model')


def recover_map_object_textures(names, headers):
    """Match numbered texture names derived from confirmed map object models."""
    pending = names.index.keys() - names.found.keys()
    buckets = {names.locations[key].rsplit('/', 1)[-1] for key in pending}
    suffixes = ('', *(f'{number:02d}' for number in range(32)))
    for path in sorted(names.paths):
        if not path.startswith('map/model/object/') or not path.endswith('.nif'):
            continue
        stem = path.rsplit('/', 1)[-1][:-4]
        if len(stem) < 4 or f'{nfs.name_hash(stem[:4], 32):08x}' not in buckets:
            continue
        for directory, suffix in itertools.product(('map/model/texture', 'map/texture'), suffixes):
            candidate = f'{directory}/{stem}{suffix}.dds'
            key = nfs.path_key(candidate)
            if key in pending and headers[key].startswith(b'DDS '):
                names.offer(candidate, 'client-map-object-texture')


def recover_map_local_textures(names):
    """Match textures in per-map DDS directories using current index evidence."""
    map_ids = {match.group(1) for path in names.paths if (match := MAP_TEXTURE_DIR.match(path))}
    if not map_ids:
        return
    pending = names.index.keys() - names.found.keys()
    candidates = defaultdict(set)
    for key, (path, _) in names.found.items():
        if not path.endswith('.dds'):
            continue
        _, size, checksum, _ = names.index[key]
        candidates[names.locations[key], size, checksum].add(path.rsplit('/', 1)[-1])
    directories = [f'map/model/{stem}/dds' for stem in sorted(map_ids)]
    for key in sorted(pending):
        _, size, checksum, _ = names.index[key]
        for filename in sorted(candidates[names.locations[key], size, checksum]):
            for directory in directories:
                candidate = f'{directory}/{filename}'
                if nfs.path_key(candidate) == key:
                    names.offer(candidate, 'client-map-local-texture')

    local = {path.rpartition('/')[0] for path in names.paths
             if path.startswith('map/model/') and '/dds/' in path}
    if local:
        names.match_filenames(
            (name for name in names.filenames if name.endswith('.dds')),
            'client-map-local-reference',
            directories=local,
        )


def layout_candidates(raw, bucket):
    words = {
        part.group().decode('ascii').lower()
        for window in WINDOW_NAME.finditer(raw)
        for part in NAME_PART.finditer(window.group(1))
    }
    words.update(WINDOW_ALIASES[word] for word in tuple(words) if word in WINDOW_ALIASES)
    candidates = {stem + '.layout' for components, stems in LAYOUT_COMPONENT_ALIASES
                  if words.issuperset(components) for stem in stems
                  if nfs.name_hash(stem[:4], 32) == bucket}
    if 'optionmenuwnd' in words and b'image:LoginRewardFrame' in raw:
        if nfs.name_hash('opti', 32) == bucket:
            candidates.add('optionmenuuidailybonus.layout')
    for word in words:
        shortened = WINDOW_ENDING.sub('', word)
        for base, prefix in itertools.product({word, shortened}, WINDOW_PREFIXES):
            combined = prefix + base
            if len(combined) >= 4 and nfs.name_hash(combined[:4], 32) != bucket:
                continue
            for suffix in WINDOW_SUFFIXES:
                candidates.add(combined + suffix + '.layout')
            if combined.endswith('info'):
                candidates.add(combined + 'r.layout')
    return sorted(candidates)


def recover_layouts(source, names, headers):
    for key in sorted(names.index.keys() - names.found.keys()):
        if not headers[key].removeprefix(b'\xef\xbb\xbf').startswith(b'<?xml'):
            continue
        offset, length, _, _ = names.index[key]
        if length > 400_000:
            continue
        relative = names.locations[key]
        path = source / relative
        bucket = int(relative.rsplit('/', 1)[-1], 16)
        with path.open('rb') as stream:
            raw, _ = nfs.read_resource(stream, offset, key, length, path.stat().st_size)
        for filename, directory in itertools.product(
                layout_candidates(raw, bucket), ('uidata/layouts', 'uidata/layouts/translate', 'ui')):
            candidate = f'{directory}/{filename}'
            if nfs.path_key(candidate) == key:
                names.offer(candidate, 'client-layout-window-name')


def recover_memory_textures(names, headers):
    if 'ui/memories' not in names.dirs:
        return
    pending = names.index.keys() - names.found.keys()
    for number in range(1000):
        path = f'ui/memories/memories{number:03d}.dds'
        key = nfs.path_key(path)
        if key in pending and headers[key].startswith(b'DDS '):
            names.offer(path, 'client-numbered-memory-texture')


def recover_short_asset_names(names, headers):
    """Find stems whose first four hash characters include the extension."""
    groups = defaultdict(set)
    formats = {b'DDS ': 'dds', b'Game': 'nif', b'NetI': 'nif'}
    for key in names.index.keys() - names.found.keys():
        header = headers[key]
        extension = formats.get(header[:4])
        if extension:
            bucket = int(names.locations[key].rsplit('/', 1)[-1], 16)
            groups[extension, bucket].add(key)
    alphabet = 'abcdefghijklmnopqrstuvwxyz0123456789_'
    for extension in sorted({extension for extension, _ in groups}):
        for length in range(1, 4):
            for chars in itertools.product(alphabet, repeat=length):
                filename = ''.join(chars) + '.' + extension
                keys = groups.get((extension, nfs.name_hash(filename[:4], 32)))
                if not keys:
                    continue
                for directory in sorted(names.dirs):
                    path = f'{directory}/{filename}'.lstrip('/')
                    if nfs.path_key(path) in keys:
                        names.offer(path, 'client-short-asset-name')


def recover_specialized_client_assets(names, headers):
    """Corroborate legacy names with current resource formats and feature layouts."""
    candidates = (
        ('data/db/c_hunter.ini', None, b'|V.4|22|'),
        ('data/db/c_fighter.ini', None, b'|V.4|22|'),
        ('data/db/c_nodescript.ini', None, b'|V.1|6|'),
        ('data/db/npcavatar.ini', None, b'[INFO]\r\nVersion=104\r\n[Table]'),
        ('data/db/c_recommendevents.ini', 'uidata/layouts/recommendeventswnd.layout', b'|V.'),
        ('effect/texture/color_corrector_table.dds', 'uidata/layouts/colorcorrection.layout', b'DDS '),
        *((f'ui/uiicon/gacha_{part}.dds', 'ui/uiicon/gacha_reward.dds', b'DDS ')
          for part in ('title', 'count', 'people', 'base')),
        ('ui/cardimage/divinationcard.dds', 'ui/cardimage/divinationback.dds', b'DDS '),
        *((f'uidata/imagesets/{stem}.dds', 'uidata/layouts/dragonwingwnd.layout', b'DDS ')
          for stem in ('dragonchar', 'dragonchar1', 'stickschar')),
        ('ui/searchtex.dds', 'uidata/layouts/searchitemwnd.layout', b'DDS '),
        *((f'ui/areatexdx{version}.dds', 'ui/searchtex.dds', b'DDS |\x00\x00\x00')
          for version in (9, 10)),
        ('ui/uiicon/growthfundbg01.dds', 'uidata/layouts/growthfundwnd.layout', b'DDS '),
        ('ui/repaircursor.dds', 'ui/systemcursors.dds', b'DDS |\x00\x00\x00\x07\x10\x08\x00\x80\x00\x00\x00\x00\x01\x00\x00'),
        ('map/texture/ef-02sand001.dds', 'map/texture/ef-02waterfall003.dds', b'DDS |\x00\x00\x00\x07\x10\n\x00\x00\x02\x00\x00\x00\x01\x00\x00'),
        ('effect/texture/aura_bloodlust.dds', 'effect/texture/outlinered.dds', b'DDS |\x00\x00\x00\x07\x10\n\x00\x80\x00\x00\x00\x80\x00\x00\x00'),
        *((f'ui/uiicon/healthtime{number:02d}.dds', None, b'DDS |\x00\x00\x00\x07\x10\x08\x00@\x00\x00\x00@\x00\x00\x00')
          for number in range(1, 10)),
        ('biology/texture/uv001+.dds', 'biology/texture/uv002.dds',
         b'DDS |\x00\x00\x00\x07\x10\n\x00\x00\x04\x00\x00\x00\x04\x00\x00'),
        ('map/texture/s_sunny02_side.dds', None,
         b'DDS |\x00\x00\x00\x07\x10\n\x00\x00\x01\x00\x00\x00\x02\x00\x00'),
        ('map/texture/shine-2.dds', None, b'DDS '),
        ('map/texture/uetest01.dds', None, b'DDS '),
        ('map/texture/pollution_01.dds', None, b'DDS |\x00\x00\x00\x07\x10\n\x00\x00\x01\x00\x00\x00\x01\x00\x00'),
        ('data/db/elfequip.ini', 'data/db/npcavatar.ini', b'[INFO]\r\nVersion=104\r\n[Table]'),
        ('effect/model/_number.nif', 'effect/model/number.nif', b'Gamebryo File Format'),
        ('effect/texture/grassx01.dds', 'effect/model/grass.nif', b'DDS '),
        ('data/db/lic.ini', None, '\u7b2c\u4e00\u7ae0 \u7e3d\u5247'.encode('cp950')),
    )
    pending = names.index.keys() - names.found.keys()
    for color in ('blue', 'red'):
        path = f'effect/texture/outline{color}.dds'
        key = nfs.path_key(path)
        if key in pending and headers[key].startswith(b'DDS |\x00\x00\x00\x07\x10\n\x00\x80\x00\x00\x00\x80\x00\x00\x00'):
            names.offer(path, 'client-outline-texture')

    for path, reference, signature in candidates:
        if reference is not None and reference not in names.paths:
            continue
        key = nfs.path_key(path)
        if key not in pending or not headers[key].startswith(signature):
            continue
        if path.startswith('ui/areatexdx') and headers[key][12:20] != b'\x30\x02\x00\x00\xa0\x00\x00\x00':
            continue
        if path.endswith('color_corrector_table.dds') and not (int.from_bytes(headers[key][112:116], 'little') & 0x200000):
            continue
        names.offer(path, 'client-resource-format-and-feature')

    picture = 'uidata/imagesets/dejavu.ufo'
    key = nfs.path_key(picture)
    if key in pending:
        header = headers[key]
        if header.startswith(b'\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1') and 'LtfHeader'.encode('utf-16le') in header:
            names.offer(picture, 'client-photoimpact-document')


def recover_database_tables(source, names):
    missing = names.index.keys() - names.found.keys()
    groups = {names.locations[key].rsplit('/', 1)[-1] for key in missing}
    prefixes = defaultdict(set)
    for first, second in itertools.product('abcdefghijklmnopqrstuvwxyz', repeat=2):
        pair = first + second
        for marker in ('c_', 's_', 't_'):
            if f'{nfs.name_hash(marker + pair, 32):08x}' in groups:
                prefixes[pair].add(marker)
    if not prefixes:
        return

    terms = set()
    for filename in ('game.bin', 'game.bin1'):
        path = source / filename
        if not path.is_file() or not path.resolve().is_relative_to(source):
            continue
        if path.stat().st_size > 64 * 1024 * 1024:
            continue
        tokens = set(re.findall(rb'[a-z][a-z0-9_]{2,63}', path.read_bytes().lower()))
        for token in tokens:
            word = token.decode('ascii')
            for i in range(len(word) - 2):
                if word[i:i+2] in prefixes:
                    terms.update(word[i:j] for j in range(i + 3, min(len(word), i + 40) + 1))

    languages = sorted(path.stem.rsplit('_', 1)[-1] for path in source.glob('GameDataTranslateFileList_*.txt'))
    for term in sorted(terms):
        for marker in sorted(prefixes[term[:2]]):
            variants = (f'_{language}' for language in languages) if marker == 't_' else ('',)
            for variant in variants:
                candidate = f'data/db/{marker}{term}{variant}.ini'
                if nfs.path_key(candidate) in missing:
                    names.offer(candidate, 'client-database-program-token')


def recover_compound_tables(source, names):
    """Verify table names assembled from the client's known table stems."""
    pending = names.index.keys() - names.found.keys()
    buckets = {names.locations[key].rsplit('/', 1)[-1] for key in pending}
    stems = {
        match.group(1)
        for path in names.paths
        if (match := re.fullmatch(r'data/db/(?:[cst]_)?([a-z][a-z0-9_]+)\.ini', path))
    }
    words = stems | {
        'base', 'classes', 'list', 'rewards', 'items', 'type', 'group', 'skill',
        'formula', 'rules', 'event', 'events', 'button', 'config', 'option',
        'options', 'mall', 'monster', 'dyeing', 'weapon', 'road', 'battle',
        'pet', 'object', 'zone', 'warrior', 'wizzard', 'rogue', 'races',
        'character', 'title', 'class', 'enchant', 'table', 'recipe', 'feature',
        'profile', 'map', 'mount',
    }
    languages = sorted(path.stem.rsplit('_', 1)[-1] for path in source.glob('GameDataTranslateFileList_*.txt'))
    for marker, word in itertools.product(('c_', 's_', 't_', ''), sorted(words)):
        prefix = marker + word
        if len(prefix) >= 4 and f'{nfs.name_hash(prefix[:4], 32):08x}' not in buckets:
            continue
        endings = [f'_{language}.ini' for language in languages] if marker == 't_' else ['.ini']
        variants = itertools.chain(
            (word, word + 's', word + 'es'),
            (word + separator + tail for separator, tail in itertools.product(('', '_'), words)),
        )
        for variant, ending in itertools.product(variants, endings):
            candidate = f'data/db/{marker}{variant}{ending}'
            if nfs.path_key(candidate) in pending:
                names.offer(candidate, 'client-compound-table-name')


def recover_font_faces(names, headers):
    """Use the font payload signature to select its archived file extension."""
    directories = {path.rpartition('/')[0] for path in names.paths if path.endswith('.font')}
    extensions = {b'ttcf': 'ttc', b'\x00\x01\x00\x00': 'ttf', b'OTTO': 'otf'}
    font_bucket = f'{nfs.name_hash("font", 32):08x}'
    pending = names.index.keys() - names.found.keys()
    for key in sorted(pending):
        extension = extensions.get(headers[key][:4])
        if not extension or names.locations[key].rsplit('/', 1)[-1] != font_bucket:
            continue
        for directory, number in itertools.product(sorted(directories), range(100)):
            candidate = f'{directory}/font{number:02d}.{extension}'.lstrip('/')
            if nfs.path_key(candidate) == key:
                names.offer(candidate, 'client-numbered-font-face')


def recover_font_caches(names, headers):
    """Recover the two decimal scale fields in the client's font-cache names."""
    pending = [key for key, head in headers.items()
               if key not in names.found and head.startswith(b'FONT')]
    if not pending:
        return
    fonts = defaultdict(set)
    for path in names.paths:
        if path.startswith('uidata/fonts/') and path.endswith('.font'):
            stem = path.rsplit('/', 1)[-1][:-5]
            fonts[f'{nfs.name_hash(stem[:4], 32):08x}'].add(stem)

    directory = 'uidata/temp'
    scale = 16777619
    mask = (1 << 64) - 1
    inverse = pow(scale, -1, 1 << 64)

    def unhash(value, suffix):
        for byte in reversed(suffix):
            value = ((value ^ byte) * inverse) & mask
        return value

    dimensions = [str(n).encode('ascii') for n in range(1, 16_385)]
    first_dimensions = {}
    for key in pending:
        bucket = names.locations[key].rsplit('/', 1)[-1]
        if bucket not in first_dimensions:
            first_dimensions[bucket] = {
                nfs.name_hash(f'{stem}_{width}_'): (stem, width)
                for stem in sorted(fonts[bucket])
                for width in range(1, 16_385)
            }
        left = first_dimensions[bucket]
        if not left:
            continue
        target = unhash(key, b'.cacheuidata/temp')
        for height in dimensions:
            state = unhash(target, height)
            if state in left:
                stem, width = left[state]
                name = f'{stem}_{width}_{height.decode("ascii")}.cache'
                names.offer(f'{directory}/{name}', 'client-font-cache-dimensions')


def recover_numbered_cutscenes(names):
    roots = set()
    pending = names.index.keys() - names.found.keys()

    def propose(stem):
        candidate = f'cutscene/{stem}.txt'
        if nfs.path_key(candidate) in pending:
            names.offer(candidate, 'client-cutscene-number-variant')

    for path in sorted(names.paths):
        if not path.startswith('cutscene/') or not path.endswith('.txt'):
            continue
        stem = path.rsplit('/', 1)[-1][:-4]
        for suffix in range(1, 5):
            propose(f'{stem}_{suffix}')
        match = re.fullmatch(r'([a-z][a-z_-]+?)[-_]?\d[\d_-]*', stem)
        if match:
            roots.add(match.group(1).rstrip('_-'))
    for root in sorted(roots):
        for suffix in ('-1', '-01', '_0', '_1'):
            propose(root + suffix)
        for number in range(1000, 10_000):
            propose(f'{root}{number}')
            propose(f'{root}_{number}')


MODEL_REFERENCE = re.compile(
    rb'(?i)[a-z0-9_#./\\-]{4,120}\.(?:dds|bmp|tga|ifl|png|txt|layout|nif|kf|ini|cache|font|fnt|xml|csm)'
)


def recover_large_model_references(source, names):
    """Read the reference region of models skipped by the regular size limit."""
    groups = defaultdict(list)
    for key, (offset, size, _, _) in names.index.items():
        if size > 24 * 1024 * 1024:
            groups[names.locations[key]].append((offset, key))
    pending = names.index.keys() - names.found.keys()
    candidates = set()
    for relative, records in groups.items():
        path = source / relative
        with path.open('rb') as stream:
            size = path.stat().st_size
            for offset, key in sorted(records):
                stream.seek(offset)
                length = nfs.resource_compressed_size(stream.read(16), key, size - offset - 16)
                header = zlib.decompressobj().decompress(stream.read(min(1024, length)), 128)
                if not header.startswith((b'Gamebryo', b'NetImmerse', b'FSM')):
                    continue
                stream.seek(offset + 16)
                payload = zlib.decompressobj().decompress(
                    stream.read(min(length, 4 * 1024 * 1024)), 1024 * 1024)
                for match in MODEL_REFERENCE.finditer(payload):
                    candidate = match.group().decode('ascii').replace(chr(92), '/').lower()
                    if nfs.path_key(candidate) in pending:
                        names.offer(candidate, 'client-large-model-reference')
                    candidates.add(candidate.rsplit('/', 1)[-1])
    names.match_filenames(candidates, 'client-large-model-basename')


def recover_extensionless_cutscenes(names):
    """The client also stores scene scripts under their extensionless resource names."""
    pending = names.index.keys() - names.found.keys()
    groups = {names.locations[key].rsplit('/', 1)[-1] for key in pending}
    roots = {'skillcutscene', 'mapdecoration'}

    def propose(stem):
        path = f'cutscene/{stem}'
        if nfs.path_key(path) in pending:
            names.offer(path, 'client-extensionless-cutscene')

    for path in sorted(names.paths):
        if not path.startswith('cutscene/'):
            continue
        filename = path.rsplit('/', 1)[-1]
        stem = filename.removesuffix('.txt')
        propose(stem)
        propose(re.sub(r'_(?=\d+$)', '', stem))
        if stem.startswith('createcharacternew'):
            propose('createcharacter' + stem.removeprefix('createcharacternew'))
        if part := re.fullmatch(r'(.+\d+)_\d+', stem):
            for variant in range(5):
                propose(f'{part[1]}_{variant}')
        if family := re.fullmatch(r'(createcharacternew|selectcharacteractor)[\d_-]*', stem):
            root = family[1]
            propose(root)
            if root == 'createcharacternew':
                propose(root + '.txt')
                propose(root.removesuffix('new'))
        if match := re.fullmatch(r'([a-z][a-z_-]+?)[-_]?\d[\d_-]*', stem):
            roots.add(match[1].rstrip('_-'))
    for root in sorted(roots):
        if len(root) >= 4 and f'{nfs.name_hash(root[:4], 32):08x}' not in groups:
            continue
        for number in range(100_000):
            for separator in ('', '_'):
                propose(f'{root}{separator}{number}')
                if number < 10_000:
                    propose(f'{root}{separator}{number:05d}')
                if number < 100:
                    propose(f'{root}{separator}{number:02d}')


def recover_skill_display_names(names, headers):
    """Verify character and elf skill preview families against their script headers."""
    families = (
        ('characterskilldisplay', '.txt', b'[CutScene]'),
        ('elfskilldisplay', '', b'SetElfAction'),
    )
    pending = names.index.keys() - names.found.keys()
    for stem, extension, signature in families:
        for skill, variant in itertools.product(range(1, 65), range(1, 5)):
            path = f'cutscene/{stem}{skill}_{variant}{extension}'
            key = nfs.path_key(path)
            if key in pending and headers[key].startswith(signature):
                names.offer(path, 'client-skill-display-script')


def recover_actor_setup_names(names, headers):
    """Check extensionless setup scripts against the commands in their payloads."""
    scripts = (
        *((f'createcharacterelf{actor:02d}', b'StandActor (Elf') for actor in range(1, 17)),
        ('selectcharacterstart', b'SetCharacterData (SelectCharac'),
        ('cutscene_test', b'ShowGameActorInCutScene ()'),
        ('newmapdecoration699.txt', b'[CutScene]'),
        *((f'zooncamerapos{angle:02d}', b'CharActionDefault (NewCreateChar') for angle in range(16)),
        ('createcharacterclass', b'CircleMove ('),
        ('createcharbackselectwppos', b'ShowAllCreateChar (0.0);'),
        *((f'newcharacterplayaction{stage:02d}',
           f'DefCharAction{mode}WithoutWeapon ({action},'.encode('ascii'))
          for stage, (mode, action) in enumerate((
              ('Only', 801), ('Only', 803), ('Only', 804),
              ('Loop', 811), ('Loop', 812), ('Loop', 813),
          ), 1)),
        ('createcharacterdefaction', b'CharActionDefault (CreateCharacter'),
        ('createcharacterdefactionnew', b'[CutScene]'),
        ('createcharacterdefactionnew.txt', b'[CutScene]'),
        ('createchardefactionnew.txt', b'[CutScene]'),
        ('fishingfinish', b'ShowGameActorInCutScene ()'),
        ('selectcharacterdefpos', b'StandShoot ('),
        ('setdefcharacterstart', b'SetCharacterData2 (DefEquip'),
    )
    pending = names.index.keys() - names.found.keys()
    for stem, command in scripts:
        path = f'cutscene/{stem}'
        key = nfs.path_key(path)
        if key in pending and command in headers[key]:
            names.offer(path, 'client-actor-setup-script')

    direction_keys = {key for key in pending if headers[key].startswith(b'Direction (')}
    if direction_keys:
        effect_ids = {match[1] for resource in names.paths
                      if (match := re.fullmatch(r'effect/model/s(\d{5})\d+\.nif', resource))}
        for identifier in sorted(effect_ids):
            path = f'cutscene/cutscene_{identifier}'
            if nfs.path_key(path) in direction_keys:
                names.offer(path, 'client-actor-setup-script')


MODEL_NAME = re.compile(rb'[A-Za-z][A-Za-z0-9 _.-]{2,45}')


def recover_model_sequences(source, names, headers):
    """Match Gamebryo sequence names and known model prefixes to archive keys."""
    buckets = defaultdict(set)
    directories = set()
    for path in names.paths:
        directory, _, filename = path.rpartition('/')
        if filename.endswith(('.kf', '.nif')):
            directories.add(directory)
        if filename.endswith(('.kf', '.nif', '.kfm')):
            prefix = filename[:4]
            buckets[nfs.name_hash(prefix, 32)].add(prefix)

    for key in sorted(names.index.keys() - names.found.keys()):
        header = headers[key]
        if not header.startswith((b'Gamebryo File', b'NetImmerse File')):
            continue
        offset, length, _, _ = names.index[key]
        if length > 2_000_000:
            continue
        relative = names.locations[key]
        bucket = int(relative.rsplit('/', 1)[-1], 16)
        path = source / relative
        with path.open('rb') as stream:
            raw, _ = nfs.read_resource(stream, offset, key, length, path.stat().st_size)
        words = set()
        for match in MODEL_NAME.finditer(raw[:12_000]):
            term = match.group().decode('ascii').lower()
            words.update((term, term.replace(' ', ''), term.replace(' ', '_'), term.replace('-', '_')))
        stems = set()
        for word in words:
            if word.startswith(('ni', 'bip', 'scene root', 'material')):
                continue
            stems.add(word)
            stems.update(prefix + sep + word
                         for prefix, sep in itertools.product(buckets[bucket], ('_', '-', '')))
        for stem in sorted(stems):
            if nfs.name_hash(stem[:4], 32) != bucket:
                continue
            for directory, extension in itertools.product(sorted(directories), ('.kf', '.nif', '.kfm', '')):
                candidate = f'{directory}/{stem}{extension}'.lstrip('/')
                if nfs.path_key(candidate) == key:
                    names.offer(candidate, 'client-model-sequence-name')
