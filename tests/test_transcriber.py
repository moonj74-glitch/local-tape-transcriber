import json
import sys
import tempfile
import types
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
import transcriber as t

class TranscriberTests(unittest.TestCase):
    def test_job_lock_prevents_overlap_and_can_be_reused(self):
        with tempfile.TemporaryDirectory(prefix='local-transcriber-lock-',dir=Path(__file__).parent) as name:
            folder=Path(name)
            with t.job_lock(folder):
                with self.assertRaisesRegex(ValueError,'Another process'):
                    with t.job_lock(folder): pass
            with t.job_lock(folder): pass

    def test_decoder_padding_is_bounded_by_section_audio(self):
        with tempfile.TemporaryDirectory(prefix='local-transcriber-padding-',dir=Path(__file__).parent) as name:
            directory=Path(name)
            audio=directory/'input.wav'
            audio.write_bytes(b'synthetic source')
            model=directory/'model'
            model.mkdir()
            for filename in ('model.bin','config.json','tokenizer.json','vocabulary.txt'):
                (model/filename).write_bytes(b'synthetic model')
            output=directory/'job'
            calls=[]
            class FakeModel:
                def __init__(self,*args,**kwargs): pass
                def transcribe(self,signal,**kwargs):
                    calls.append(1)
                    segment=types.SimpleNamespace(start=117.88,end=122.84,text='synthetic edge',
                                                  avg_logprob=-.1,no_speech_prob=.02)
                    return iter([segment] if len(calls)==1 else []),None
            engine=types.SimpleNamespace(WhisperModel=FakeModel)
            with patch.object(t,'MODEL',model),patch.object(t,'probe',return_value=240),\
                 patch.object(t,'read_audio',return_value=[]),patch.dict(sys.modules,{'faster_whisper':engine}):
                t.main(['--audio',str(audio),'--output',str(output),'--run'])
            first=json.loads((output/'section-00001.json').read_text(encoding='utf-8'))
            self.assertEqual((first['segments'][0]['start'],first['segments'][0]['end']),(117.88,121.0))
            self.assertIn('synthetic edge',(output/'transcript.srt').read_text(encoding='utf-8'))

    def test_timestamps_and_draft_label(self):
        self.assertEqual(t.stamp(3661.234),'01:01:01.234')
        self.assertEqual(t.stamp(3661.234,True),'01:01:01,234')
        text,srt,report=t.render([{'start':1.0,'end':2.0,'text':'Synthetic test.'}],{'audio':'fake.wav','audio_sha256':'abc'})
        self.assertIn('UNVERIFIED MACHINE TRANSCRIPT',text)
        self.assertIn('00:00:01,000 --> 00:00:02,000',srt)
        self.assertFalse(json.loads(report)['speaker_identification'])

    def test_resume_keeps_completed_sections(self):
        with tempfile.TemporaryDirectory(prefix='local-transcriber-test-',dir=Path(__file__).parent) as name:
            d=Path(name); audio=d/'input.wav';audio.write_bytes(b'synthetic source')
            model=d/'model';model.mkdir()
            for n in ('model.bin','config.json','tokenizer.json','vocabulary.txt'): (model/n).write_bytes(b'synthetic model')
            output=d/'job';calls=[]
            class FakeModel:
                def __init__(self,*args,**kwargs): pass
                def transcribe(self,signal,**kwargs):
                    calls.append(1)
                    if len(calls)==2: raise RuntimeError('synthetic interruption')
                    return iter([types.SimpleNamespace(start=1.1,end=1.3,text=' synthetic words',avg_logprob=-.1,no_speech_prob=.01)]),None
            fake=types.SimpleNamespace(WhisperModel=FakeModel)
            args=['--audio',str(audio),'--output',str(output),'--run']
            with patch.object(t,'MODEL',model),patch.object(t,'probe',return_value=240),patch.object(t,'read_audio',return_value=[]),patch.dict(sys.modules,{'faster_whisper':fake}):
                with self.assertRaisesRegex(RuntimeError,'synthetic interruption'): t.main(args)
                first=(output/'section-00001.json').read_bytes()
                self.assertFalse((output/'transcript.txt').exists())
                audio.write_bytes(b'different source')
                with self.assertRaisesRegex(ValueError,'hash do not match'): t.main(args+['--resume'])
                self.assertEqual((output/'section-00001.json').read_bytes(),first)
                audio.write_bytes(b'synthetic source')
                t.main(args+['--resume'])
                self.assertEqual((output/'section-00001.json').read_bytes(),first)
                report=json.loads((output/'transcript.json').read_text(encoding='utf-8'))
                self.assertEqual(len(report['segments']),2)
                self.assertEqual(len(calls),3)

if __name__=='__main__': unittest.main()
