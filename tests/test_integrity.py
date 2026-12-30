import contextlib
import io
import json
import sys
import tempfile
import types
import unittest
from pathlib import Path
from unittest.mock import patch
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
import batch
import transcriber as t
import draft_checks as dc


class Integrity(unittest.TestCase):
    def setUp(self):
        stack=contextlib.ExitStack()
        self.addCleanup(stack.close)
        self.root=Path(stack.enter_context(tempfile.TemporaryDirectory(dir=Path(__file__).parent)))
        self.audio=self.root/'one.wav'
        self.audio.write_bytes(b'1')
        self.out=self.root/'draft'
        self.args=['--audio',str(self.audio),'--output',str(self.out),'--threads','1']
        for n in ('model.bin','config.json','tokenizer.json','vocabulary.txt'):
            (self.root/n).write_bytes(b'test')
        self.calls=[]
        calls=self.calls
        class Engine:
            def __init__(self,*a,**kw): pass
            def transcribe(self,signal,**kw):
                calls.append(kw)
                s=types.SimpleNamespace(start=1.5,end=2.,text='test sentence',avg_logprob=-1,no_speech_prob=.02)
                return iter([s]),None
        stack.enter_context(patch.object(t,'MODEL',self.root))
        stack.enter_context(patch.object(t,'probe',return_value=241.5))
        stack.enter_context(patch.object(t,'read_audio',return_value=[]))
        stack.enter_context(patch.dict(sys.modules,{'faster_whisper':types.SimpleNamespace(WhisperModel=Engine)}))
        stack.enter_context(contextlib.redirect_stdout(io.StringIO()))

    def test_recording_lock_across_output_folders(self):
        with t.recording_lock(t.sha256(self.audio)):
            with self.assertRaisesRegex(ValueError,'recording open'):
                t.main(self.args+['--run'])
            self.assertFalse(self.out.exists())
        t.main(self.args+['--run'])

    def test_changed_content_or_settings_are_blocked(self):
        t.main(self.args+['--vad','--run'])
        self.assertTrue(all(c['vad_filter'] for c in self.calls))
        with self.assertRaisesRegex(ValueError,'settings'):
            t.main(self.args+['--check'])
        part=self.out/'section-00002.json'
        part.write_text(part.read_text().replace('test sentence','altered'))
        with self.assertRaisesRegex(ValueError,'checksum'):
            t.main(self.args+['--vad','--check'])
        self.assertEqual(len(self.calls),3)

    def test_batch_fingerprint_refuses_bytes_changed_after_preview(self):
        jobs=self.root/'batch.json'
        jobs.write_text(json.dumps([dict(audio=str(self.audio),output=str(self.out))]))
        run=t.main

        def mutate_after_preview(argv, **kwargs):
            result=run(argv, **kwargs)
            if '--run' not in argv:
                self.audio.write_bytes(b'changed after preview')
            return result

        with patch.object(t,'main',side_effect=mutate_after_preview):
            with self.assertRaisesRegex(ValueError,'changed since batch preflight'):
                batch.main(['--manifest',str(jobs),'--run'])
        self.assertFalse(self.out.exists())
        self.assertEqual(self.calls,[])

    def test_gap_in_saved_sections_is_blocked(self):
        t.main(self.args+['--run'])
        (self.out/'section-00001.json').rename(self.out/'displaced')
        with self.assertRaisesRegex(ValueError,'gap'):
            t.main(self.args+['--check'])

    def test_draft_and_atomic_write_protection(self):
        t.main(self.args+['--run'])
        file=self.out/'transcript.txt'
        original=file.read_bytes()
        with self.assertRaises(FileExistsError): t.exclusive(file,'x')
        self.assertEqual(file.read_bytes(),original)
        file.write_bytes(b'edited')
        with self.assertRaisesRegex(ValueError,'differs'):
            t.main(self.args+['--check'])
        self.assertEqual(file.read_bytes(),b'edited')

    def test_batch_recovery_checks_all_before_any_new_job(self):
        other=self.root/'two.wav'
        other.write_bytes(b'2')
        target=self.root/'second'
        jobs=self.root/'batch.json'
        jobs.write_text(json.dumps([dict(audio=str(other),output=str(target)),
                        dict(audio=str(self.audio),output=str(self.out))]))
        t.main(self.args+['--run'])
        command=['--manifest',str(jobs),'--recover','--threads','1']
        batch.main(command)
        self.assertFalse(target.exists())
        part=self.out/'transcript.srt'
        part.rename(self.out/'held')
        with self.assertRaisesRegex(ValueError,'Partial final'):
            batch.main(command+['--run'])
        self.assertFalse(target.exists())
        (self.out/'held').rename(part)
        batch.main(command+['--run'])
        batch.main(command+['--run'])
        self.assertEqual(len(self.calls),6)

    def test_interrupted_batch_keeps_completed_section(self):
        jobs=self.root/'batch.json'
        jobs.write_text(json.dumps([dict(audio=str(self.audio),output=str(self.out))]))
        command=['--manifest',str(jobs),'--threads','1','--run']
        with patch.object(t,'read_audio',side_effect=[[],RuntimeError('interrupt')]):
            with self.assertRaises(RuntimeError): batch.main(command)
        first=self.out/'section-00001.json'
        when=first.stat().st_mtime_ns
        batch.main(command+['--recover'])
        self.assertEqual(first.stat().st_mtime_ns,when)
        self.assertEqual(len(self.calls),3)
        report=json.loads((self.out/'listening-review.json').read_text())
        self.assertEqual(sum('boundary' in q['reason'] for q in report['flags']),2)
        self.assertTrue(any('confidence' in q['reason'] for q in report['flags']))

    def test_batch_finishes_a_paused_finalization_without_recognizing_again(self):
        jobs=self.root/'batch.json'
        jobs.write_text(json.dumps([dict(audio=str(self.audio),output=str(self.out),tape_filter=True)]))
        command=['--manifest',str(jobs),'--threads','1','--run']
        write=dc.atomic_new

        def interrupt(path, content):
            if path.name=='transcript.srt':
                raise RuntimeError('interrupted while publishing drafts')
            write(path,content)

        with patch.object(dc,'atomic_new',side_effect=interrupt):
            with self.assertRaisesRegex(RuntimeError,'interrupted'):
                batch.main(command)
        draft=self.out/'transcript.txt'
        published=(draft.read_bytes(),draft.stat().st_mtime_ns)
        self.assertFalse((self.out/'finalized.json').exists())
        self.assertEqual(t.main(self.args+['--tape-filter','--check']),'resume')
        with self.assertRaisesRegex(ValueError,'settings'):
            t.main(self.args+['--check'])
        batch.main(command+['--recover'])
        batch.main(command+['--recover'])
        self.assertEqual(len(self.calls),3)
        self.assertEqual((draft.read_bytes(),draft.stat().st_mtime_ns),published)
        report=json.loads((self.out/'transcript.json').read_text(encoding='utf-8'))
        self.assertEqual(report['audio_filter'],t.TAPE_FILTER)

    def test_interrupted_finalization_refuses_an_edited_existing_draft(self):
        write=dc.atomic_new

        def interrupt(path, content):
            if path.name=='transcript.srt':
                raise RuntimeError('interrupted')
            write(path,content)

        with patch.object(dc,'atomic_new',side_effect=interrupt):
            with self.assertRaisesRegex(RuntimeError,'interrupted'):
                t.main(self.args+['--run'])
        draft=self.out/'transcript.txt'
        draft.write_bytes(b'edited elsewhere')
        with self.assertRaisesRegex(ValueError,'Saved draft differs'):
            t.main(self.args+['--run','--resume'])
        self.assertEqual(draft.read_bytes(),b'edited elsewhere')
        self.assertFalse((self.out/'transcript.srt').exists())

    def test_flags_do_not_rewrite_text(self):
        segments=[dict(start=1,end=3,text='hello'),dict(start=2,end=4,text='hello')]
        marks=dc.review(segments,dict(start=0,end=10,chunk_seconds=120))
        self.assertEqual(len(marks),3)
        self.assertEqual(len(segments),2)

    def test_sparse_span_suggests_listening_even_with_good_model_confidence(self):
        segments=[dict(start=0,end=20,text='three invented words',avg_logprob=-0.1,
                       no_speech_probability=0.02)]
        meta=dict(start=0,end=20,chunk_seconds=120,sparse_span_review=True)
        marks=dc.review(segments,meta)
        self.assertEqual(len(marks),1)
        self.assertIn('Very few words',marks[0]['reason'])
        self.assertEqual((marks[0]['start'],marks[0]['end']),(0,20))

    def test_invalid_time_and_number(self):
        for start in (None,-1,True,float('nan'),121):
            s=dict(start=start,end=1,text='a',avg_logprob=0,no_speech_probability=0)
            m=dict(start=0,end=120,version=2,overlap_seconds=1)
            with self.assertRaises(ValueError):
                dc.verify(dc.seal(dict(index=0,start=0,end=120,segments=[s]),m),0,0,120,m)

if __name__=='__main__': unittest.main()
