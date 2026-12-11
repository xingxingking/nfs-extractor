"""Inventory and name recovery; decompression remains in the upstream modules."""
import argparse
import collections
import csv
import gzip
import hashlib
import json
import re
import struct
import sys
import shutil
import zlib
from uuid import uuid4
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent / 'vendor/tools'))
import nfs_unpack as nfs

VERSION = '2.41.0'
UPSTREAM = 'ceb6f9f386b9f0d0639a92b74ac7e21280341ae4'


def application_dir():
    return Path(sys.executable).parent if getattr(sys,'frozen',False) else Path(__file__).resolve().parent


def dictionary_inputs(manual, directory):
    """Re-enumerate on EVERY run, including files added since the GUI opened."""
    paths=list(manual)
    builtin=application_dir()/'dictionaries/builtin'
    roots=[builtin] if directory is not None else []
    if directory is not None:roots.append(directory)
    for root in roots:
        if root.is_dir():
            paths.extend(p for p in sorted(root.rglob('*')) if p.is_file() and (p.suffix.lower() in ('.txt','.json','.jsonl','.csv') or p.name.endswith('.txt.gz')))
    return list(dict.fromkeys(p.resolve(strict=True) for p in paths))


def update_dictionary(directory, confirmed):
    """Only merge paths verified against an index; preserve older verified names."""
    root=directory.resolve()
    cache=root/'cache/confirmed-paths.txt'
    cache.parent.mkdir(parents=True,exist_ok=True)
    if not cache.resolve().is_relative_to(root):
        raise ValueError('字典缓存路径指向目录外部。')
    paths=set(confirmed)
    previous=set()
    if cache.is_file():
        for candidate,_ in candidates(cache):
            try:previous.add(nfs.virtual_path(candidate).lower())
            except ValueError:continue
    paths.update(previous)
    if paths == previous:
        return
    temporary=cache.with_name('confirmed-paths.'+uuid4().hex+'.tmp')
    temporary.write_text('\n'.join(sorted(paths))+'\n',encoding='utf-8')
    temporary.replace(cache)
    print(f'已自动保存 {len(paths)} 条累计确认路径：{cache}',flush=True)


def dump(path, value):
    path.write_text(json.dumps(value, ensure_ascii=False, indent=2) + '\n', encoding='utf-8')


def read_json(path):
    return json.loads(path.read_text(encoding='utf-8-sig'))


def disjoint(source, target):
    if source == target or source.is_relative_to(target) or target.is_relative_to(source):
        raise ValueError('客户端与输出/计划目录必须互不包含。')


def client_directory(source):
    """Accept either the client directory or its packageindex file."""
    path = source.resolve(strict=True)
    if path.is_dir():
        return path
    if source.name.lower() == 'packageindex' and path == (source.parent.resolve() / 'packageindex').resolve():
        return source.parent.resolve()
    raise ValueError('请选择客户端目录或其中的 packageindex 文件。')


def scan(source, progress=None):
    """Locate current index records without depending on FileListPC.txt."""
    source = client_directory(source)
    index_hash = nfs.digest(source / 'packageindex')
    index = nfs.read_index(source / 'packageindex')
    if not index:
        raise ValueError('packageindex 没有资源。')
    containers = sorted(p for p in (source / 'nfs').glob('*/*') if p.is_file())
    locations, stamps, physical = {}, {}, 0
    if progress:
        progress('扫描 NFS 包', 0, len(containers))
    for number, path in enumerate(containers, 1):
        relative = path.relative_to(source).as_posix()
        if not nfs.CONTAINER.fullmatch(relative) or not path.resolve().is_relative_to(source):
            raise ValueError(f'非法 NFS 路径：{relative}')
        before = path.stat()
        stamps[relative] = [before.st_size, before.st_mtime_ns]
        with path.open('rb') as stream:
            offset = 0
            while offset < before.st_size:
                stream.seek(offset)
                header = stream.read(16)
                if len(header) != 16:
                    raise ValueError(f'NFS 记录头不完整：{relative}:{offset}')
                key, checksum, _ = struct.unpack('<QII', header)
                length = nfs.resource_compressed_size(header, key, before.st_size-offset-16)
                if not length:
                    raise ValueError(f'空压缩记录：{relative}:{offset}')
                physical += 1
                entry = index.get(key)
                if entry and entry[0] == offset and entry[2] == checksum:
                    if key in locations:
                        raise ValueError(f'资源位置冲突：{key:016x}')
                    locations[key] = relative
                # This format ALWAYS advances to the next 16-byte block.
                offset = (offset + 16 + length + 16) & ~15
        after = path.stat()
        if [after.st_size, after.st_mtime_ns] != stamps[relative]:
            raise ValueError(f'扫描期间文件变化：{relative}')
        if progress and (number % 25 == 0 or number == len(containers)):
            progress('扫描 NFS 包', number, len(containers))
        if number % 500 == 0:
            print(f'扫描 {number}/{len(containers)} 个包；定位 {len(locations)}/{len(index)} 个资源', flush=True)
    if locations.keys() != index.keys():
        raise ValueError(f'有 {len(index.keys()-locations.keys())} 个索引资源未定位。')
    if nfs.digest(source/'packageindex') != index_hash:
        raise ValueError('扫描期间 packageindex 发生变化。')
    return index, locations, dict(packageindex_sha256=index_hash, containers=len(containers),
        physical_records=physical, noncurrent_physical_records=physical-len(index), container_stamps=stamps)


def candidates(path):
    """Read data only: JSON dictionaries, manifests, lists and package CSVs."""
    if path.suffix.lower() == '.json':
        def walk(value):
            if isinstance(value, str):
                yield value, None
            elif isinstance(value, list):
                for item in value:
                    yield from walk(item)
            elif isinstance(value, dict):
                if isinstance(value.get('virtual_path'), str):
                    yield value['virtual_path'], value.get('hash')
                elif isinstance(value.get('name'), str) and isinstance(value.get('dir'), str):
                    yield (value['dir']+'/'+value['name']).lstrip('/'), None
                else:
                    for key, item in value.items():
                        if isinstance(item, dict) and isinstance(item.get('name'), str) and isinstance(item.get('dir'), str):
                            yield (item['dir']+'/'+item['name']).lstrip('/'), key if re.fullmatch('[0-9a-fA-F]{16}',key) else None
                        elif isinstance(item, (dict, list)):
                            yield from walk(item)
        yield from walk(read_json(path))
    elif path.suffix.lower() == '.jsonl':
        with path.open(encoding='utf-8-sig') as stream:
            for line in stream:
                row = json.loads(line)
                if row.get('virtual_path'):
                    yield row['virtual_path'], row.get('hash')
    else:
        opener=gzip.open(path,'rt',encoding='utf-8-sig',errors='replace') if path.name.endswith('.txt.gz') else path.open(encoding='utf-8-sig', errors='replace')
        with opener as stream:
            for line in stream:
                text = line.strip()
                if not text or text.startswith('#') or text.isdecimal():
                    continue
                if ',' in text:
                    fields = next(csv.reader([text]))
                    if len(fields) >= 2 and '.' in fields[0]:
                        yield (fields[1].strip('/\\')+'/'+fields[0]).lstrip('/'), None
                else:
                    yield text.split(':', 1)[0], None


class Names:
    def __init__(self, index, locations):
        self.index, self.locations = index, locations
        self.found, self.paths = {}, set()
        self.filenames, self.dirs = set(), {''}

    def offer(self, candidate, origin, expected=None):
        candidate = candidate.strip().replace('\\','/').lower()
        if candidate.startswith('./'):
            candidate = candidate[2:]
        try:
            candidate = nfs.virtual_path(candidate)
            key = nfs.path_key(candidate)
        except (ValueError, UnicodeError):
            return
        directory, _, filename = candidate.rpartition('/')
        self.filenames.add(filename)
        self.dirs.add(directory)
        if expected is not None and f'{key:016x}' != expected.lower():
            raise ValueError(f'字典哈希与名称不一致：{expected} / {candidate}')
        if key not in self.index:
            return
        if f'{nfs.name_hash(filename[:4],32):08x}' != self.locations[key].split('/')[-1]:
            raise ValueError(f'容器哈希与名称不一致：{candidate}')
        if key in self.found:
            if self.found[key][0] != candidate:
                raise ValueError(f'路径哈希冲突：{candidate}')
            return
        if candidate in self.paths:
            raise ValueError(f'重复输出路径：{candidate}')
        self.found[key] = (candidate, origin)
        self.paths.add(candidate)

    def match_filenames(self, candidates, origin, *, directories=None):
        """Match candidates only against unresolved keys in the same container."""
        pending = collections.defaultdict(list)
        for key in self.index.keys() - self.found.keys():
            pending[self.locations[key].rsplit('/', 1)[-1]].append(key)
        by_group = collections.defaultdict(dict)
        for name in candidates:
            if name.isascii():
                bucket = f'{nfs.name_hash(name[:4], 32):08x}'
                if bucket in pending:
                    by_group[bucket].setdefault(nfs.name_hash(name), set()).add(name)

        if directories is None:
            directories = self.dirs | {f'{d}/translate' if d else 'translate' for d in self.dirs}
        suffixes = [(directory, directory.encode('ascii')) for directory in sorted(directories)]
        inverse, mask = pow(16777619, -1, 1 << 64), (1 << 64) - 1
        for bucket, filenames in by_group.items():
            keys = pending[bucket]
            if len(keys) <= len(filenames):
                for key in keys:
                    for directory, suffix in suffixes:
                        value = key
                        for byte in reversed(suffix):
                            value = ((value ^ byte) * inverse) & mask
                        for name in filenames.get(value, ()):
                            self.offer(f'{directory}/{name}'.lstrip('/'), origin)
            else:
                targets = set(keys)
                for hashed_name, spellings in filenames.items():
                    for directory, suffix in suffixes:
                        value = hashed_name
                        for byte in suffix:
                            value = ((value * 16777619) & mask) ^ byte
                        if value in targets:
                            for name in spellings:
                                self.offer(f'{directory}/{name}'.lstrip('/'), origin)

    def expand(self):
        candidates = {
            language + base
            for name in self.filenames
            for base in (name, re.sub(r'^(?:11p|12p)_?', '', name))
            for language in ('', 'en_', 'jp_')
        }
        self.match_filenames(candidates, 'filename-family')
        # ASTA localized E screenshots include five-digit indices.
        self.match_filenames(
            (f'{language}e{number:0{width}d}.dds'
             for number in range(1001)
             for language in ('en_', 'jp_')
             for width in (0, 2, 3, 4, 5)),
            'localized-e-family',
        )


def build_plan(source, plan, dictionaries, recover=False, dictionary_dir=None, auto_mine=False, *, progress=None, client_only=False):
    source, plan = client_directory(source), plan.resolve()
    disjoint(source, plan)
    if dictionary_dir is not None and not client_only:
        disjoint(source,dictionary_dir.resolve())
        disjoint(plan,dictionary_dir.resolve())
    if plan.exists():
        raise ValueError('计划目录已存在，请选择新目录。')
    index, locations, metadata = scan(source, progress)
    names = Names(index, locations)
    inputs = dictionary_inputs(dictionaries, None if client_only else dictionary_dir)
    if client_only:
        recover = auto_mine = True
        print('名称来源：当前游戏客户端，每次重新扫描。', flush=True)
    inputs += [p for p in sorted(source.glob('*FileList*.txt')) if p not in inputs]
    fingerprints = []
    if progress:
        progress('加载名称字典', 0, len(inputs))
    for number, dictionary in enumerate(inputs, 1):
        dictionary = dictionary.resolve(strict=True)
        for candidate, expected in candidates(dictionary):
            names.offer(candidate, dictionary.name, expected)
        fingerprints.append(dict(file=dictionary.name, sha256=nfs.digest(dictionary)))
        if progress:
            progress('加载名称字典', number, len(inputs))
        print(f'读取 {dictionary.name}；已确认 {len(names.found)}/{len(index)} 个名称', flush=True)
    if recover:
        if progress:
            progress('检查跨目录名称候选', 0, 0)
        names.expand()
    mining=None
    if auto_mine:
        from automatic_names import discover
        mining=discover(source,index,locations,names,progress)
    if progress:
        progress('生成资源目录', 0, 0)
    check_hash=nfs.digest(source/'packageindex')
    if check_hash != metadata['packageindex_sha256']:
        raise ValueError('名称扫描期间 packageindex 发生变化。')
    rows = []
    for key, (offset, size, checksum, stamp) in index.items():
        name, origin = names.found.get(key,(None,None))
        rows.append(dict(hash=f'{key:016x}', virtual_path=name, name_source=origin,
            container=locations[key], offset=offset, bytes=size,
            index_checksum_raw=f'{checksum:08x}', index_stamp_raw=f'{stamp:08x}'))
    metadata.update(version=VERSION, upstream_commit=UPSTREAM, index_entries=len(index),
        name_source_mode=("client-and-manual-dictionaries" if dictionaries else "client-only")
        if client_only else "dictionaries-and-client",
        confirmed_names=len(names.found), unresolved_names=len(index)-len(names.found),
        uncompressed_bytes=sum(r[1] for r in index.values()), dictionaries=fingerprints)
    metadata['automatic_name_discovery']=mining
    plan.mkdir(parents=True)
    with (plan/'manifest.jsonl').open('x',encoding='utf-8') as stream:
        for row in rows:
            nfs.write_json_line(stream,row)
    dump(plan/'summary.json',metadata)
    (plan/'confirmed-paths.txt').write_text('\n'.join(sorted(names.paths))+'\n',encoding='utf-8')
    dump(plan/'unresolved-names.json',[row for row in rows if row['virtual_path'] is None])
    if mining is not None:
        dump(plan/'automatic-name-evidence.json',mining)
    if dictionary_dir is not None and not client_only:
        disjoint(source,dictionary_dir.resolve())
        update_dictionary(dictionary_dir,names.paths)
    print(f'计划完成：{len(index)} 个资源，{len(names.found)} 个名称已确认，{len(index)-len(names.found)} 个未确认。',flush=True)
    return metadata


def check_source(source, plan):
    metadata = read_json(plan/'summary.json')
    if nfs.digest(source/'packageindex') != metadata['packageindex_sha256']:
        raise ValueError('packageindex 与计划不一致。')
    for relative, expected in metadata['container_stamps'].items():
        path = (source/relative).resolve(strict=True)
        if not nfs.CONTAINER.fullmatch(relative) or not path.is_relative_to(source):
            raise ValueError('计划中的 NFS 路径非法。')
        stamp = path.stat()
        if [stamp.st_size, stamp.st_mtime_ns] != expected:
            raise ValueError(f'源 NFS 已变化：{relative}')


def extract_selected(source,plan,output,selected):
    """Use the same upstream reader/writer for a hash-selected subset."""
    index=nfs.read_index(source/'packageindex')
    fingerprint=nfs.digest(source/'packageindex')
    rows=list(nfs.open_plan(plan,index,fingerprint))
    wanted={str(value).lower() for value in selected}
    if not wanted or not wanted.issubset({row['hash'] for row in rows}):
        raise ValueError('请选择有效的资源；选择列表不能为空。')
    rows=[row for row in rows if row['hash'] in wanted]
    if sum(row['bytes'] for row in rows)>shutil.disk_usage(output.parent).free:
        raise ValueError('输出磁盘剩余空间不足。')
    output.mkdir()
    groups=collections.defaultdict(list)
    for row in rows:groups[row['container']].append(row)
    completed=[]
    directories=set()
    with (output/'manifest.jsonl').open('x',encoding='utf-8') as log:
        for container,entries in groups.items():
            path=(source/container).resolve(strict=True)
            if not path.is_relative_to(source):raise ValueError('资源容器越界。')
            with path.open('rb') as stream:
                size=path.stat().st_size
                for original in sorted(entries,key=lambda row:row['offset']):
                    row=dict(original)
                    try:
                        payload,compressed=nfs.read_resource(stream,row['offset'],int(row['hash'],16),row['bytes'],size)
                        relative='named/'+row['virtual_path'] if row['virtual_path'] else 'unknown/'+row['hash'][:2]+'/'+row['hash']+nfs.known_extension(payload)
                        nfs.save_payload(output/relative,payload,directories)
                        row.update(status='extracted',compressed_bytes=compressed,output=relative,sha256=hashlib.sha256(payload).hexdigest())
                    except (OSError,ValueError,zlib.error) as error:
                        row.update(status='error',error=str(error))
                    nfs.write_json_line(log,row)
                    completed.append(row)
                    if len(completed)%1000==0:print(f'选中项提取 {len(completed)}/{len(rows)}',flush=True)
    counts=collections.Counter(row['status'] for row in completed)
    counts.update(processed=len(rows),confirmed_names=sum(bool(row['virtual_path']) for row in rows),
        unresolved_names=sum(not row['virtual_path'] for row in rows),
        extracted_bytes=sum(row['bytes'] for row in completed if row['status']=='extracted'))
    dump(output/'summary.json',dict(packageindex_sha256=fingerprint,index_entries=len(rows),
        source_index_entries=len(index),selection='partial',uncompressed_bytes=sum(row['bytes'] for row in rows),counts=dict(counts)))
    if counts['error']:raise ValueError('部分选中资源提取失败，请查看清单。')
    print(f'已提取 {len(rows)} 个选中资源。',flush=True)


def extract(source, plan, output, selected=None):
    source, plan, output = client_directory(source), plan.resolve(strict=True), output.resolve()
    disjoint(source,output)
    disjoint(plan,output)
    if output.exists():
        raise ValueError('输出目录已存在；本工具不覆盖或删除已有结果。')
    check_source(source,plan)
    output.parent.mkdir(parents=True,exist_ok=True)
    if selected is None:
        code = nfs.unpack(source,output,None,[],False,inventory=plan)
    else:
        extract_selected(source,plan,output,selected)
        code=0
    check_source(source,plan)
    if code:
        raise ValueError('部分资源提取失败，请查看 manifest.jsonl。')


def verify(output, workers=8):
    output = output.resolve(strict=True)
    summary = read_json(output/'summary.json')
    with (output/'manifest.jsonl').open(encoding='utf-8') as stream:
        rows = [json.loads(line) for line in stream]
    if len(rows) != summary['index_entries'] or len({r['hash'] for r in rows}) != len(rows):
        raise ValueError('清单数量或唯一性错误。')
    def one(row):
        try:
            if row['status'] != 'extracted':
                raise ValueError(row.get('error','未提取'))
            relative = row['output']
            path = output/relative
            name = row.get('virtual_path')
            expected = 'named/'+nfs.virtual_path(name) if name else None
            if expected and (relative != expected or f'{nfs.path_key(name):016x}' != row['hash']):
                raise ValueError('名称/输出路径哈希不一致')
            if not expected and not re.fullmatch(r'unknown/[0-9a-f]{2}/'+re.escape(row['hash'])+r'\.[a-z0-9]+',relative):
                raise ValueError('未知资源输出路径非法')
            if path.is_symlink() or not path.resolve(strict=True).is_relative_to(output):
                raise ValueError('输出文件指向目录外部或为链接')
            if path.stat().st_size != row['bytes'] or nfs.digest(path) != row['sha256']:
                raise ValueError('文件大小或 SHA-256 不一致')
            return row['bytes'],None
        except (OSError,ValueError,KeyError) as error:
            return 0,dict(hash=row.get('hash'),error=str(error))
    checked, total, errors = 0,0,[]
    with ThreadPoolExecutor(max_workers=workers) as pool:
        for size,error in pool.map(one,rows):
            if error:
                errors.append(error)
            else:
                checked += 1
                total += size
            if (checked+len(errors))%10000 == 0:
                print(f'校验 {checked+len(errors)}/{len(rows)}，错误 {len(errors)}',flush=True)
    result = dict(success=not errors, checked_files=checked, checked_bytes=total, errors=errors)
    dump(output/'readback-verification.json',result)
    print(f'校验结束：{checked} 个通过，{len(errors)} 个错误。',flush=True)
    if errors:
        raise ValueError('校验失败，请查看 readback-verification.json。')
    return result


def run(source,output,dictionaries,recover=True,dictionary_dir=None,auto_mine=True, *, client_only=False):
    source,output = client_directory(source),output.resolve()
    disjoint(source,output)
    plan = output.with_name(output.name+'_plan')
    if output.exists() or plan.exists():
        raise ValueError('输出或计划目录已存在；请选择新目录。')
    build_plan(source,plan,dictionaries,recover,dictionary_dir,auto_mine,client_only=client_only)
    extract(source,plan,output)
    verify(output)
    check_source(source,plan)
    print(f'完成。提取目录：{output}',flush=True)


def main(argv=None):
    parser = argparse.ArgumentParser(description='NFS 提取工具：原版仓库解包内核 + 哈希验证的名称恢复')
    parser.add_argument('--version',action='version',version=VERSION)
    commands=parser.add_subparsers(dest='command',required=True)
    for command in ('plan','extract','run','verify'):
        sub=commands.add_parser(command)
        if command != 'verify':
            sub.add_argument('--source',type=Path,required=True,help='客户端目录或其中的 packageindex 文件')
        if command in ('plan','extract'):
            sub.add_argument('--plan',type=Path,required=True)
        if command=='extract':
            sub.add_argument('--select',action='append',help='仅提取指定的16位资源哈希，可重复；不指定则全量')
        if command != 'plan':
            sub.add_argument('--output',type=Path,required=True)
        if command in ('plan','run'):
            sub.add_argument('--names', type=Path, action='append', default=[], help='附加路径字典，可重复指定')
    args=parser.parse_args(argv)
    try:
        if args.command=='plan':build_plan(args.source,args.plan,args.names,client_only=True)
        elif args.command=='extract':extract(args.source,args.plan,args.output,args.select)
        elif args.command=='verify':verify(args.output)
        else:run(args.source,args.output,args.names,client_only=True)
        return 0
    except (OSError,ValueError,KeyError,TypeError) as error:
        print(f'失败：{error}',file=sys.stderr,flush=True)
        return 1
