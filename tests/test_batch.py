import json
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
import batch

class BatchTests(unittest.TestCase):
    def test_previews_every_job_before_running_any_and_refuses_duplicate_outputs(self):
        with tempfile.TemporaryDirectory(prefix='local-batch-test-',dir=Path(__file__).parent) as name:
            d=Path(name); manifest=d/'jobs.json'
            jobs=[{'audio':str(d/'one.wav'),'output':str(d/'one')},{'audio':str(d/'two.wav'),'output':str(d/'two'),'seconds':30}]
            (d/'one.wav').write_bytes(b'one')
            (d/'two.wav').write_bytes(b'two')
            manifest.write_text(json.dumps(jobs),encoding='utf-8')
            calls=[]
            with patch.object(batch.t,'main',side_effect=lambda a, **kw:calls.append(a)):
                batch.main(['--manifest',str(manifest)])
                self.assertEqual(len(calls),2);self.assertTrue(all('--run' not in x for x in calls))
                calls.clear();batch.main(['--manifest',str(manifest),'--run'])
                self.assertEqual([('--run' in x) for x in calls],[False,False,True,True])
            jobs[1]['output']=jobs[0]['output'];manifest.write_text(json.dumps(jobs),encoding='utf-8')
            with self.assertRaisesRegex(ValueError,'own new output'):batch.load_list(str(manifest),1)

    def test_rejects_negative_start_and_nonpositive_seconds_at_preflight(self):
        with tempfile.TemporaryDirectory(dir=Path(__file__).parent) as name:
            root=Path(name)
            (root/'one.wav').write_bytes(b'audio')
            manifest=root/'jobs.json'
            for bad in ({'start':-5},{'seconds':0},{'seconds':-10}):
                jobs=[dict(audio=str(root/'one.wav'),output=str(root/'out'),**bad)]
                manifest.write_text(json.dumps(jobs),encoding='utf-8')
                with self.assertRaisesRegex(ValueError,'Invalid (start|seconds) in job 1'):
                    batch.load_list(str(manifest),1)

    def test_rejects_overlapping_identical_audio_with_different_names(self):
        with tempfile.TemporaryDirectory(dir=Path(__file__).parent) as name:
            root=Path(name)
            first, alias=root/'first.wav',root/'alias.wav'
            first.write_bytes(b'the same audio')
            alias.write_bytes(first.read_bytes())
            manifest=root/'jobs.json'
            jobs=[dict(audio=str(first),output=str(root/'out1'),start=0,seconds=20),
                  dict(audio=str(alias),output=str(root/'out2'),start=10,seconds=10)]
            manifest.write_text(json.dumps(jobs),encoding='utf-8')
            with self.assertRaisesRegex(ValueError,'overlapping intervals'):
                batch.load_list(str(manifest),1)
            jobs[1]['start']=20
            manifest.write_text(json.dumps(jobs),encoding='utf-8')
            self.assertEqual(len(batch.load_list(str(manifest),1)),2)


    def test_json_preflight_report_is_machine_readable(self):
        import json as _json
        with tempfile.TemporaryDirectory(dir=Path(__file__).parent) as name:
            d=Path(name); manifest=d/'jobs.json'
            jobs=[{'audio':str(d/'one.wav'),'output':str(d/'one')}]
            (d/'one.wav').write_bytes(b'one')
            manifest.write_text(_json.dumps(jobs),encoding='utf-8')
            def fake_preflight(args,**kwargs):
                print(_json.dumps({'mode':'preview','output':args[args.index('--output')+1],'api_calls':0}))
            with patch.object(batch.t,'main',side_effect=fake_preflight) as mocked, patch('sys.stdout',new_callable=__import__('io').StringIO) as out:
                batch.main(['--manifest',str(manifest),'--json'])
                report=_json.loads(out.getvalue())
                self.assertEqual(report['mode'],'preview')
                self.assertEqual(report['api_calls'],0)
                self.assertEqual(len(report['jobs']),1)
                self.assertEqual(report['jobs'][0]['output'],str(d/'one'))
                self.assertEqual(len(report['jobs'][0]['sha256']),64)
                self.assertEqual(report['jobs'][0]['preflight']['mode'],'preview')
                self.assertEqual(mocked.call_count,1)

    def test_json_run_summary_after_run(self):
        import io as _io, json as _json
        with tempfile.TemporaryDirectory(dir=Path(__file__).parent) as name:
            d=Path(name); manifest=d/'jobs.json'
            jobs=[{'audio':str(d/'one.wav'),'output':str(d/'one')}]
            (d/'one.wav').write_bytes(b'one')
            manifest.write_text(_json.dumps(jobs),encoding='utf-8')
            with patch.object(batch.t,'main',side_effect=lambda a,**kw:'new'):
                with patch('sys.stdout',new_callable=_io.StringIO) as out:
                    batch.main(['--manifest',str(manifest),'--run','--json'])
                    text=out.getvalue()
                    report=_json.loads(text[text.rindex("\n{")+1:])
                    self.assertEqual(report['mode'],'complete')
                    self.assertEqual(report['jobs'][0]['state'],'new')
                    self.assertEqual(report['jobs'][0]['sha256'].__len__(),64)

if __name__=='__main__':unittest.main()
