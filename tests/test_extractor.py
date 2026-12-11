import contextlib
import io
import json
import struct
import sys
import tempfile
import unittest
from unittest.mock import patch
import zlib
from pathlib import Path

sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
import core
from inventory import Inventory


class ExtractionTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root=Path(self.temp.name)
        self.source=self.root/'client'
        self.source.mkdir()
        self.plan=self.root/'plan'
        self.output=self.root/'output'
        self.name='ui/test_known.txt'
        # Force the first compressed payload to an exact 16-byte boundary.
        self.payload=next(bytes(range(n)) for n in range(1,250) if len(zlib.compress(bytes(range(n))))%16==0)
        self.other=b'DDS '+b'unknown texture content'
        self.make_source([(self.name,self.payload,True),('ui/test_unknown.dds',self.other,True),('ui/test_old.txt',b'history',False)])
        self.dictionary=self.root/'names.json'
        core.dump(self.dictionary,{f'{core.nfs.path_key(self.name):016x}':{'dir':'ui','name':'test_known.txt'}})

    def make_source(self,resources):
        buckets={}
        entries=[]
        for name,payload,current in resources:
            key=core.nfs.path_key(name)
            group=f'{core.nfs.name_hash(name.rsplit("/",1)[-1][:4],32):08x}'
            container=buckets.setdefault(group,bytearray())
            offset=len(container)
            compressed=zlib.compress(payload)
            checksum=zlib.crc32(payload)
            low=key&0xffffffff
            container.extend(struct.pack('<QII',key,checksum,len(compressed)^low)+compressed)
            next_offset=(len(container)+16)&~15
            container.extend(b'\0'*(next_offset-len(container)))
            if current:entries.append(struct.pack('<QIIII',key,offset^low,len(payload)^low,checksum,123))
        for group,payload in buckets.items():
            path=self.source/'nfs'/group[0]/group
            path.parent.mkdir(parents=True,exist_ok=True)
            path.write_bytes(payload)
        (self.source/'packageindex').write_bytes(struct.pack('<I',0x20190503)+b''.join(entries))

    def build(self):
        return core.build_plan(self.source,self.plan,[self.dictionary])

    def test_client_only_recovers_aura_after_outline(self):
        self.source = self.root / 'texture-client'
        self.source.mkdir()
        outline = 'effect/texture/outlinered.dds'
        aura = 'effect/texture/aura_bloodlust.dds'
        header = b'DDS |\x00\x00\x00\x07\x10\n\x00\x80\x00\x00\x00\x80\x00\x00\x00'
        self.make_source([(outline, header + b'outline', True), (aura, header + b'aura', True)])

        summary = core.build_plan(self.source, self.plan, [], client_only=True)

        self.assertEqual(summary['confirmed_names'], 2)
        paths = (self.plan / 'confirmed-paths.txt').read_text(encoding='utf-8').splitlines()
        self.assertCountEqual(paths, [outline, aura])

    def test_scan_exact_alignment_and_historical_records(self):
        summary=self.build()
        self.assertEqual(summary['index_entries'],2)
        self.assertEqual(summary['physical_records'],3)
        self.assertEqual(summary['noncurrent_physical_records'],1)
        self.assertEqual(summary['confirmed_names'],1)
        core.extract(self.source,self.plan,self.output)
        self.assertEqual((self.output/'named'/self.name).read_bytes(),self.payload)
        self.assertEqual(core.verify(self.output)['checked_files'],2)

    def test_full_extraction_from_packageindex_path(self):
        index = self.source / 'packageindex'
        app = self.root / 'app'
        bundled = app / 'dictionaries' / 'builtin' / 'paths.txt'
        bundled.parent.mkdir(parents=True)
        bundled.write_text(self.name + '\n', encoding='utf-8')
        with patch.object(core, 'application_dir', return_value=app):
            self.assertEqual(core.main(['run', '--source', str(index), '--output', str(self.output)]), 0)
            self.assertEqual(core.main(['plan', '--source', str(index), '--plan', str(self.plan),
                                        '--names', str(self.dictionary)]), 0)
        default_plan = self.output.with_name(self.output.name + '_plan')
        self.assertEqual(core.read_json(default_plan / 'summary.json')['confirmed_names'], 0)
        self.assertEqual(core.read_json(self.plan / 'summary.json')['confirmed_names'], 1)
        self.assertFalse((app / 'dictionaries' / 'cache').exists())
        report = core.read_json(self.output / 'readback-verification.json')
        self.assertEqual(report['checked_files'], 2)
        self.assertTrue(report['success'])

    def test_tampering_detected_even_with_equal_size(self):
        self.build()
        core.extract(self.source,self.plan,self.output)
        (self.output/'named'/self.name).write_bytes(b'x'*len(self.payload))
        with self.assertRaisesRegex(ValueError,'校验失败'):
            core.verify(self.output)

    def test_changed_source_rejected_before_output(self):
        self.build()
        container=next((self.source/'nfs').glob('*/*'))
        container.write_bytes(container.read_bytes()+b'x')
        with self.assertRaisesRegex(ValueError,'已变化'):
            core.extract(self.source,self.plan,self.output)
        self.assertFalse(self.output.exists())

    def test_wrong_dictionary_hash_rejected(self):
        core.dump(self.dictionary,{'0000000000000001':{'dir':'ui','name':'test_known.txt'}})
        with self.assertRaisesRegex(ValueError,'字典哈希'):
            self.build()

    def test_no_overwrite_and_no_output_in_source(self):
        with self.assertRaises(ValueError):
            core.run(self.source,self.source/'output',[self.dictionary])
        self.output.mkdir()
        marker=self.output/'keep.txt'
        marker.write_text('preserve')
        with self.assertRaises(ValueError):core.run(self.source,self.output,[self.dictionary])
        self.assertEqual(marker.read_text(),'preserve')

    def test_localized_directory_recovery(self):
        name='ui/background/translate/jp_e00103.dds'
        key=core.nfs.path_key(name)
        group=f'{core.nfs.name_hash("jp_e",32):08x}'
        names=core.Names({key:(0,1,0,0)},{key:'nfs/'+group[0]+'/'+group})
        names.offer('ui/background/e00103.dds','test')
        names.expand()
        self.assertEqual(names.found[key][0],name)

    def test_dictionary_formats_and_unsafe_candidates(self):
        index,locations,_=core.scan(self.source)
        names=core.Names(index,locations)
        names.offer('../ui/test_known.txt','unsafe')
        names.offer('/ui/test_known.txt','unsafe')
        self.assertFalse(names.found)
        file=self.root/'GameDataFileList.txt'
        file.write_text('1\nui/test_known.txt:metadata\n',encoding='utf-8')
        self.assertEqual(list(core.candidates(file)),[(self.name,None)])

    def test_forged_output_path_cannot_escape(self):
        self.build()
        core.extract(self.source,self.plan,self.output)
        manifest=self.output/'manifest.jsonl'
        rows=[json.loads(line) for line in manifest.read_text().splitlines()]
        rows[0]['output']='../outside.txt'
        manifest.write_text('\n'.join(json.dumps(r) for r in rows)+'\n')
        with self.assertRaisesRegex(ValueError,'校验失败'):core.verify(self.output)

    def test_automatic_discovery_from_program_and_nfs(self):
        # No names are supplied: the client program names one resource, whose
        # payload names another. Both must be recovered before extraction.
        source=self.root/'auto-client'
        source.mkdir()
        self.source=source
        first='data/test_config.ini'
        second='ui/test_added.dds'
        third='ui/dungeon/test_texture.dds'
        fourth='ui/dungeon/poster_007_cn.dds'
        numbered='ui/dungeon/test_010.dds'
        sibling='ui/dungeon/test_011.dds'
        tile='map/model/s10502/dark/17darkmap.dds'
        area='map/model/s131/s131.area'
        map_part='map/sknodemap/s10502.pgp'
        translation_source='data/db/c_example.ini'
        translation='data/db/t_example_cn.ini'
        movie='cutscene/newmapdecoration00008.txt'
        base_material='ui/dungeon/merc01_nrm.dds'
        variant='ui/dungeon/merc01_normal.dds'
        panel='ui/panel/panel0000.dds'
        team_panel='ui/panel/panel0000-team.dds'
        data_table='data/db/c_raretable.ini'
        terrain_texture='map/texture/shore01.dds'
        terrain_alias='map/model/texture/shore01.dds'
        terrain_local='map/model/s131/dds/shore01.dds'
        compound_table='data/db/c_exampleenchant.ini'
        compound_translation='data/db/t_exampleenchant_cn.ini'
        font='uidata/fonts/f001-9.font'
        font_cache='uidata/temp/f001-9_576_576.cache'
        scene='cutscene/createcharacternew0_17.txt'
        scene_variant='cutscene/createcharacternew0_17_1.txt'
        extensionless_scene='cutscene/skillcutscene53501'
        animation='biology/animation/m042_idle.kf'
        animation_sequence='biology/animation/m042_mattack01.kf'
        reference=b'texture='+second.encode()+b'\0texture=test_texture.dds\0texture=test_010.dds\0texture=merc01_nrm.dds'
        self.make_source([(first,reference,True),(second,b'DDS auto resource',True),
                          (third,b'DDS directory evidence',True),(fourth,b'DDS format evidence',True),
                          (numbered,b'DDS numbered evidence',True),(sibling,b'DDS numbered sibling',True),
                          (tile,b'DDS terrain tile',True),(area,b'[globe_data],\r\nS131.fsm,0,0,V8,S10502.smp,',True),
                          (map_part,b'PathMapVer0001',True),(translation_source,b'table',True),
                          (translation,b'translated table',True),(movie,b'[CutScene]',True),
                          (base_material,b'DDS material source',True),(variant,b'DDS derived variant',True),
                          (panel,b'DDS panel source',True),(team_panel,b'DDS team panel',True),
                          (data_table,b'table',True),(terrain_texture,b'DDS shoreline',True),
                          (terrain_alias,b'DDS shoreline',True),(terrain_local,b'DDS shoreline',True),(compound_table,b'table',True),
                          (compound_translation,b't translated table',True),(font,b'font config',True),
                          (font_cache,b'FONT cached metrics',True),(scene,b'[CutScene]',True),
                          (scene_variant,b'[CutScene] variant',True),
                          (extensionless_scene,b'[CutScene] skill example',True),
                          (animation,b'Gamebryo File Format\0Idle',True),
                          (animation_sequence,b'Gamebryo File Format\0mattack01\0',True)])
        (source/'game.bin').write_bytes(b'program\0'+first.encode()+b'\0.\\ui\\dungeon\\\0')
        with (source/'game.bin').open('ab') as program:
            program.write(b'poster_%03hd_%s.dds\0.\\map\\model\\%s.ini\0')
            program.write(b'data/db/c_example.ini\0.\\cutscene\\\0NewMapDecoration%05d\0')
            program.write(b'ui/panel/panel0000.dds\0ClientRaretableConfig\0map/texture/shore01.dds\0uidata/fonts/f001-9.font\0cutscene/createcharacternew0_17.txt\0biology/animation/m042_idle.kf\0')
        (source/'GameDataTranslateFileList_cn.txt').write_text('0\n',encoding='utf-8')
        cache=self.root/'dictionaries'
        summary=core.build_plan(source,self.plan,[],True,cache,True)
        self.assertEqual(summary['confirmed_names'],29)
        self.assertEqual(set((cache/'cache/confirmed-paths.txt').read_text().splitlines()),{first,second,third,fourth,numbered,sibling,tile,area,map_part,translation_source,translation,movie,base_material,variant,panel,team_panel,data_table,terrain_texture,terrain_alias,terrain_local,compound_table,compound_translation,font,font_cache,scene,scene_variant,extensionless_scene,animation,animation_sequence})
        evidence = core.read_json(self.plan/'automatic-name-evidence.json')['confirmed_additions']
        recovered = {entry['path']: entry['source'] for entry in evidence.values()}
        self.assertEqual(recovered[font_cache], 'client-font-cache-dimensions')
        self.assertEqual(recovered[scene_variant], 'client-cutscene-number-variant')
        self.assertEqual(recovered[extensionless_scene], 'client-extensionless-cutscene')
        self.assertEqual(recovered[animation_sequence], 'client-model-sequence-name')

    def test_new_dictionary_is_detected_on_next_run(self):
        directory=self.root/'dictionaries'
        directory.mkdir()
        before=core.dictionary_inputs([],directory)
        fresh=directory/'new.txt'
        fresh.write_text(self.name,encoding='utf-8')
        after=core.dictionary_inputs([],directory)
        self.assertNotIn(fresh,before)
        self.assertIn(fresh,after)
        core.update_dictionary(directory,{'ui/old.dds'})
        core.update_dictionary(directory,{self.name})
        self.assertEqual(set((directory/'cache/confirmed-paths.txt').read_text().splitlines()),{'ui/old.dds',self.name})

    def test_selected_extraction_only_writes_selected_resource(self):
        self.build()
        key=f'{core.nfs.path_key(self.name):016x}'
        core.extract(self.source,self.plan,self.output,{key})
        self.assertEqual((self.output/'named'/self.name).read_bytes(),self.payload)
        self.assertFalse((self.output/'unknown').exists())
        self.assertEqual(core.verify(self.output)['checked_files'],1)
        summary=core.read_json(self.output/'summary.json')
        self.assertEqual(summary['source_index_entries'],2)
        self.assertEqual(summary['index_entries'],1)

    def test_invalid_selection_does_not_create_result_directory(self):
        self.build()
        for selection in (set(),{'ffffffffffffffff'}):
            with self.assertRaisesRegex(ValueError,'选择'):
                core.extract(self.source,self.plan,self.output,selection)
            self.assertFalse(self.output.exists())

    def test_directory_selection_includes_unexpanded_children_without_duplicates(self):
        self.build()
        inventory=Inventory(self.plan)
        key=f'{core.nfs.path_key(self.name):016x}'
        self.assertEqual(inventory.selected_keys(['d:named/ui','k:'+key]),{key})
        self.assertEqual(len(inventory.selected_keys(['d:','d:named','d:unknown'])),2)
        self.assertEqual(inventory.counts['d:'],2)


if __name__=='__main__':
    unittest.main()
