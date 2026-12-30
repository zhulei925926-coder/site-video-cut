"""Portable tests for the registry, project isolation and transfer boundaries."""
from fractions import Fraction
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase, main
from zipfile import ZipFile
import json
import subprocess
import sys

SCRIPTS = Path(__file__).resolve().parents[1] / 'skills/site-video-cut/scripts'
sys.path.insert(0, str(SCRIPTS))
import studio
from studio_config import load, save, token, local_file
from studio_smoke import ffmpeg, transient
from PIL import Image
from pymediainfo import MediaInfo


class Studio(TestCase):
    def setUp(self):
        t = TemporaryDirectory(prefix="客户 自检 ")
        self.addCleanup(t.cleanup)
        self.base = Path(t.name).resolve()/'客户'

    def cli(self, *args):
        return studio.main(["--root", str(self.base), *map(str, args)])

    def prepare(self):
        source = self.base.parent/'口播 样本.mp4'
        ffmpeg('-f','lavfi','-i','color=red:s=1080x1920:r=30:d=0.8',
               '-f','lavfi','-i','anullsrc=r=48000:cl=stereo:d=0.8',
               '-c:v','libx264','-threads',2,'-preset','ultrafast','-c:a','aac',source)
        self.cli('init','first','讲师甲')
        self.cli('init','other','讲师乙')
        path = self.cli('new','first','demo',source)['project']
        plan = load(path)
        plan['keep'] = [[0,300],[500,800]]
        save(path,plan,True)
        return path, plan

    def test_thirty_profiles(self):
        for i in range(30):
            self.cli('init',f'c-{i}',f'客户 {i}')
        self.assertEqual(len(self.cli('list')),30)
        for i in reversed(range(30)):
            a = self.cli('show',f'客户 {i}')
            self.assertEqual(a['client']['id'],f'c-{i}')
            self.assertFalse(a['style']['sounds'])
            self.assertEqual(a['style']['music'],'')
        self.cli('init','twins','客户 1')
        with self.assertRaisesRegex(ValueError,'重名'):
            self.cli('show','客户 1')
        self.assertEqual(self.cli('show','@c-1')['client']['id'],'c-1')
        with self.assertRaisesRegex(ValueError,'找不到'):
            self.cli('show','没有这个人')
        with self.assertRaisesRegex(ValueError,'冲突'):
            self.cli('init','clash','Ｃ-１')
        self.cli('init','another','code')
        with self.assertRaisesRegex(ValueError,'冲突'):
            self.cli('init','code','讲师')
        p = self.base/'another/client.json'
        data = load(p)
        data['name'] = 'c-1'
        save(p, data, True)
        with self.assertRaisesRegex(ValueError,'重名'):
            self.cli('show','c-1')
        p.write_text('{',encoding='utf8')
        self.assertTrue(any('another/client.json' in a.get('error','') for a in self.cli('list')))
        self.assertEqual(self.cli('show','c-1')['client']['name'],'客户 1')
        self.assertEqual(self.cli('show','@c-1')['client']['name'],'客户 1')
        with self.assertRaisesRegex(ValueError,'client.json'):
            self.cli('show','another')

    def test_reject_paths(self):
        for s in ['../other','/tmp','.', 'A','con','aux','nul','lpt1','com1','f:x']:
            with self.assertRaises(ValueError):
                token(s)
        self.base.mkdir()
        for s in ['..','../other','/a','a//b','c:/file','aux.png','a\\b','a/a.']:
            with self.assertRaises(ValueError):
                local_file(self.base,s)
        target = self.base.parent/'private.txt'
        target.write_text('private')
        try:
            (self.base/'link.txt').symlink_to(target)
        except OSError:
            return
        with self.assertRaises(ValueError):
            local_file(self.base,'link.txt')

    def test_style_switch_new_only_and_archive(self):
        path,plan = self.prepare()
        self.cli('copy-style','first','second','--title','现场版')
        stylepath = self.base/'first/styles/second.json'
        style = load(stylepath)
        style['visual'].update(accent='#123456',show_name=False)
        style['music']='selected.wav'
        transient(self.base/'first/assets/selected.wav')
        transient(self.base/'first/assets/unused.wav')
        save(stylepath,style,True)
        self.cli('set-default','first','second')
        self.assertEqual(self.cli('show','first')['style_id'],'second')
        self.assertEqual(self.cli('show','other')['style_id'],'default-v1')
        self.assertEqual(len(self.cli('styles','first')),2)
        self.assertEqual(self.cli('check','first','demo')['style_id'],'default-v1')
        self.assertEqual(self.cli('new','first','demo2',path.parent/'media/speech.mp4')['style_id'],'second')
        with self.assertRaises(ValueError):
            self.cli('new','first','demo',path.parent/'media/speech.mp4')
        self.assertEqual(load(path),plan)
        with self.assertRaisesRegex(ValueError,'其他客户'):
            self.cli('new','other','demo',path.parent/'media/speech.mp4')
        archive = self.cli('export-styles','first')['private']
        with ZipFile(archive) as z:
            self.assertEqual(set(z.namelist()),{'first/client.json','first/styles/default-v1.json',
                        'first/styles/second.json','first/assets/selected.wav'})
            self.base = self.base.parent/'另一个 目录'
            z.extractall(self.base)
        self.assertEqual(self.cli('show','@first')['style'],style)
        self.assertEqual(self.cli('new','@first','new-project',self.base.parent/'口播 样本.mp4')['style_id'],'second')

    def test_scan_clean_and_identity(self):
        path,plan = self.prepare()
        raw = subprocess.check_output([sys.executable,'-B',str(SCRIPTS/'studio.py'),
                '--root', str(self.base),'scan','first','demo'])
        self.assertEqual(json.loads(raw)['duration'],800)
        self.assertEqual(load(path),plan)
        plan['client']='other'
        save(path,plan,True)
        with self.assertRaisesRegex(ValueError,'所属客户'):
            self.cli('preview','first','demo')
        self.assertFalse(list((self.base/'first/outputs').iterdir()))

    def test_restrictions(self):
        path,plan=self.prepare()
        Image.new('RGB',(540,960),'gray').save(path.parent/'media/pic.png')
        photo = {'id':'p','start':300,'end':600,'file':'pic.png','credit':'test'}
        plan['photos']=[photo]
        save(path,plan,True)
        with self.assertRaisesRegex(ValueError,'水印'):
            self.cli('preview','first','demo')
        photo['watermark_free']=True
        save(path,plan,True)
        self.assertEqual(self.cli('check','first','demo')['rights_pending'],['p'])
        with self.assertRaisesRegex(ValueError,'使用范围'):
            self.cli('render','first','demo')
        with self.assertRaisesRegex(ValueError,'未定义音效'):
            photo['sound']='unknown'
            save(path,plan,True)
            self.cli('check','first','demo')
        self.assertFalse(list((self.base/'first/outputs').iterdir()))

    def test_draft_text_scale(self):
        path, plan = self.prepare()
        long_line = '这是一句需要自动缩小的长字幕'
        plan['cues'] = [[0,300,'保留*重点*词'],[300,600,long_line]]
        save(path,plan,True)
        config = self.base/'first/styles/default-v1.json'
        style = load(config)
        visual = style['visual']
        visual.update(caption_size=78, emphasis='bold', show_name=False, show_bio=False)
        visual.pop('draft_text_scale',None)

        def captions():
            save(config,style,True)
            result = self.cli('render','first','demo')
            with ZipFile(result['output']/result['draft']['zip']) as z:
                doc = json.loads(z.read(result['draft']['draft_name']+'/draft_content.json'))
            return {s['text']:s['styles'] for s in
                    (json.loads(t['content']) for t in doc['materials']['texts'])}

        old = captions()
        self.assertAlmostEqual(old['保留重点词'][0]['size'],78/11.5)
        visual['draft_text_scale'] = 1.80
        new = captions()
        spans = new['保留重点词']
        self.assertEqual([s['range'] for s in spans if s['bold']],[[2,4]])
        for span in spans:
            self.assertAlmostEqual(span['size'],78*1.80/11.5)
        self.assertLess(new[long_line][0]['size'],spans[0]['size'])
        self.assertAlmostEqual(new[long_line][0]['size']*len(long_line)*6.4,884)
        for bad in (True,0.99,2.01):
            with self.subTest(scale=bad), self.assertRaises(ValueError):
                visual['draft_text_scale'] = bad
                save(config,style,True)
                self.cli('check','first','demo')

    def test_rerun_multicut(self):
        path, plan=self.prepare()
        plan.update(cues=[[0,300,'甲'],[300,600,'乙']],push=[[300,600]])
        save(path,plan,True)
        first = self.cli('render','first','demo')
        second = self.cli('render','first','demo')
        self.assertEqual(first['duration'],600)
        self.assertNotEqual(first['output'],second['output'])
        self.assertNotEqual(first['draft']['draft_name'],second['draft']['draft_name'])
        self.assertEqual(first['draft']['tracks']['口播'],2)
        self.assertTrue((first['output']/'mix.mp4').is_file())

    def test_native_media_per_client(self):
        # Two clients deliberately share a project name and coded dimensions.
        # Only the display matrix and cadence differ.
        for cid, rate, rotation, size in (
            ('vertical', '60/1', -90, (360,640)),
            ('wide', '30000/1001', 0, (640,360)),
        ):
            with self.subTest(client=cid):
                fps = Fraction(rate)
                raw = self.base.parent/(cid+'.mp4')
                source = raw.with_suffix('.MOV')
                ffmpeg('-f','lavfi','-i',f'color=red:s=640x360:r={rate}:d=1',
                       '-f','lavfi','-i','anullsrc=r=48000:cl=stereo:d=1',
                       '-vf','drawbox=320:0:320:360:blue:t=fill',
                       '-c:v','libx264','-threads',2,'-preset','ultrafast','-c:a','aac',raw)
                ffmpeg('-display_rotation:v:0',rotation,'-i',raw,'-c','copy',source)
                self.cli('init',cid,cid)
                path = self.cli('new',cid,'demo',source)['project']
                plan = load(path)
                media = path.parent/'media'
                self.assertEqual((media/plan['source']).read_bytes(),source.read_bytes())
                self.assertEqual(Fraction(plan['source_spec']['fps']),fps)
                Image.new('RGB',size,'lime').save(media/'pic.png')
                plan.update(keep=[[0,400],[600,1000]],push=[[400,800]],cover=['测试封面'],
                            cues=[[100,800,'同步字幕']],show_identity=False,
                            chapters=[dict(id='one',title='第一条',start=600,end=800)],
                            card=dict(id='summary',start=200,end=400),
                            photos=[dict(id='pic',start=400,end=600,file='pic.png',
                                         watermark_free=True,use_checked=True,credit='test')])
                save(path,plan,True)
                result = self.cli('render',cid,'demo')
                out, package = result['output'], result['draft']
                with Image.open(out/'cover.jpg') as im:
                    self.assertEqual(im.size,size)
                for file, ms in [('mix.mp4',800),('clips/pic.mp4',200),('clips/card.mp4',200)]:
                    v = MediaInfo.parse(str(out/file)).video_tracks[0]
                    self.assertEqual((v.width,v.height),size)
                    self.assertFalse(float(v.rotation or 0))
                    self.assertEqual(Fraction(int(v.framerate_num),int(v.framerate_den)),fps)
                    self.assertEqual(int(v.frame_count),round(ms*fps/1000))
                    self.assertEqual(int(v.bit_depth),8)
                # Top-right is red after the clockwise turn, blue otherwise.
                # Decoding the picture catches stretched or sideways output
                # whose metadata alone looks correct.
                for t, channel in [(.15,0 if rotation else 2),(.50,1)]:
                    rgb = ffmpeg('-ss',t,'-i',out/'mix.mp4','-frames:v',1,
                                 '-vf','crop=12:12:iw*.73:ih*.23,scale=1:1',
                                 '-pix_fmt','rgb24','-f','rawvideo','-')
                    self.assertGreater(rgb[channel],220)
                    self.assertLess(sum(rgb)-rgb[channel],40)
                with ZipFile(out/package['zip']) as z:
                    name = package['draft_name']
                    doc = json.loads(z.read(name+'/draft_content.json'))
                    self.assertEqual(z.read(f'media/{name}/speech.mov'),source.read_bytes())
                self.assertEqual(doc['fps'],float(fps))
                self.assertEqual(tuple(doc['canvas_config'][k] for k in ('width','height')),size)
                self.assertEqual({(v['width'],v['height']) for v in doc['materials']['videos']},{size})
                # Never package or render a project after a low-res proxy was
                # substituted for its source file.
                proxy = self.base.parent/(cid+'-proxy.mov')
                ffmpeg('-i',raw,'-vf','scale=320:180,fps=15','-c:v','libx264','-threads',2,proxy)
                (media/plan['source']).write_bytes(proxy.read_bytes())
                with self.assertRaisesRegex(ValueError,'原片|源片'):
                    self.cli('check',cid,'demo')


if __name__=='__main__':
    main()
