"""Recover name candidates from local client evidence, never from hash guesses alone."""
import collections
import hashlib
import os
import re
from pathlib import Path

import nfs_unpack as nfs

TOKENS=re.compile(rb'[A-Za-z0-9_./\\-]{3,180}')
TEXT_EXTENSIONS={'.ini','.txt','.xml','.layout','.imageset','.csv','.json','.cfg','.lua','.cs'}
RESOURCE_EXTENSIONS=TEXT_EXTENSIONS|{'.dds','.png','.jpg','.jpeg','.tga','.bmp','.nif','.kf','.wav','.ogg','.mp3','.smp','.pgp','.ssmp','.csm','.pvr'}
REFERENCE_EXTENSIONS=TEXT_EXTENSIONS|{'.nif','.kf','.csm'}


def discover(source,index,locations,names):
    baseline=set(names.found)
    filenames=set()
    words=set()
    skipped=[]
    seen_payloads=set()
    remaining_groups={locations[k].split('/')[-1] for k in index.keys()-names.found.keys()}
    def relevant(name):
        return f'{nfs.name_hash(name[:4],32):08x}' in remaining_groups
    def consume(raw,origin):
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
                token=match.group().decode('ascii').replace('\\','/').lower()
                filename=token.rsplit('/',1)[-1]
                suffix=Path(filename).suffix
                if suffix in RESOURCE_EXTENSIONS:
                    names.offer(token,origin)
                    # Keep only filenames that could belong to an unresolved container.
                    for base in (filename,re.sub(r'^(?:11p|12p)_?','',filename)):
                        for prefix in ('','en_','jp_'):
                            if relevant(prefix+base):filenames.add(prefix+base)
                elif re.fullmatch('[a-z][a-z0-9_-]{2,100}',filename):
                    for base in (filename,re.sub(r'^(?:11p|12p)_?','',filename)):
                        for prefix in ('','en_','jp_'):
                            if relevant(prefix+base):words.add(prefix+base)
    loose_count=0
    for directory,subdirs,files in os.walk(source,followlinks=False):
        subdirs[:]=[d for d in subdirs if d.lower() not in ('nfs','.git','cache','logs','log','screenshots')]
        for filename in files:
            path=Path(directory)/filename
            ext=path.suffix.lower()
            is_program=path.parent==source and ext in ('.exe','.bin')
            if ext not in TEXT_EXTENSIONS and not is_program:continue
            if not path.resolve().is_relative_to(source):continue
            if path.stat().st_size > 64*1024*1024:
                skipped.append(dict(resource=path.relative_to(source).as_posix(),reason='over-64-MiB'))
                continue
            try:
                consume(path.read_bytes(),'client/'+path.relative_to(source).as_posix())
                loose_count+=1
            except OSError as error:
                skipped.append(dict(resource=path.relative_to(source).as_posix(),reason=type(error).__name__))
    print(f'自动搜名：读取 {loose_count} 个客户端散文件，继续扫描包内脚本和布局。',flush=True)
    groups=collections.defaultdict(list)
    for key,entry in index.items():
        known=names.found.get(key)
        if entry[1] > 24*1024*1024:continue
        if known is None or Path(known[0]).suffix.lower() in REFERENCE_EXTENSIONS:
            groups[locations[key]].append(key)
    resources=0
    for container,keys in groups.items():
        path=source/container
        with path.open('rb') as stream:
            size=path.stat().st_size
            for key in keys:
                offset,length,_,_=index[key]
                raw,_=nfs.read_resource(stream,offset,key,length,size)
                if raw.startswith((b'DDS ',b'\x89PNG',b'\xff\xd8',b'OggS')):continue
                consume(raw,'resource/'+f'{key:016x}')
                resources+=1
                if resources%2000==0:
                    print(f'自动搜名：扫描 {resources} 个文本候选资源，新确认 {len(names.found)-len(baseline)} 个名称。',flush=True)
    if names.prepare():
        for filename in sorted(filenames):
            names.filename(filename,'client-resource-reference')
        for word in sorted(words):
            for extension in ('.dds','.png','.tga','.jpg','.bmp','.txt','.cs'):
                names.filename(word+extension,'client-resource-token')
    added={f'{key:016x}':dict(path=value[0],source=value[1]) for key,value in names.found.items() if key not in baseline}
    result=dict(loose_files_scanned=loose_count,text_candidates_scanned=resources,
        filename_candidates=len(filenames),word_candidates=len(words),confirmed_additions=added,skipped=skipped)
    print(f'自动搜名完成：新增 {len(added)} 条哈希确认路径。',flush=True)
    return result
