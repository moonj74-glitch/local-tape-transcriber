#!/usr/bin/env python
"""Local, explicitly requested tape transcription. Never uploads audio."""
from __future__ import annotations
import argparse
from contextlib import contextmanager, ExitStack
from functools import lru_cache
import hashlib
import json
import math
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import draft_checks as dc

# Configurable paths (Vibe Computer Code, B8 shared-package): each value can be
# overridden by an environment variable. Defaults are unchanged from the original
# hardcoded values on Jason's PC. approved() remains fail-closed against whatever
# ROOT resolves to; MODEL and FFBIN are read directly (not via approved()).
ROOT = Path(os.environ.get('LOCAL_TAPE_TRANSCRIBER_ROOT', r'C:\Users\jason'))
# Keep the installed package on Jason's existing model, not site-packages/models.
# Vibe Computer Code, 2026-12-18: environment override remains available for clean clones.
DEFAULT_MODEL = Path(r'C:\Users\jason\api-programs\local-tape-transcriber\models\small.en')
MODEL = Path(os.environ.get('LOCAL_TAPE_TRANSCRIBER_MODEL', str(DEFAULT_MODEL)))
FFBIN = Path(os.environ.get('LOCAL_TAPE_TRANSCRIBER_FFMPEG_BIN', r'C:\Users\jason\scoop\apps\ffmpeg-shared\current\bin'))
EXT = {'.wav', '.mp3', '.m4a', '.mp4', '.mov', '.mkv', '.ogg', '.opus', '.flac', '.webm', '.aac', '.wma'}
CHUNK = 120
OVERLAP = 1.0
CREATE_NO_WINDOW = getattr(subprocess, 'CREATE_NO_WINDOW', 0)
BELOW_NORMAL = getattr(subprocess, 'BELOW_NORMAL_PRIORITY_CLASS', 0)
TAPE_FILTER = 'highpass=f=100,lowpass=f=4800'

def fail(message):
    raise ValueError(message)

def approved(raw, *, exists, folder=False, allow_job=False):
    p = Path(raw)
    if os.name == 'nt':
        if p.drive.lower()!='c:' or ':' in str(p)[2:]:
            fail('Use a normal absolute path on C: outside OneDrive.')
    elif not ROOT.is_absolute() or ':' in str(p) or '\\' in str(p):
        fail('Configure an absolute local root and use native paths.')
    if '..' in p.parts or any(q.endswith((' ','.')) for q in p.parts):
        fail('Use a normal absolute path without traversal.')
    if not p.is_absolute() or str(p).startswith(('\\\\', '//')) or 'onedrive' in str(p).lower():
        fail('Paths must be absolute local paths outside OneDrive.')
    root = ROOT.resolve(strict=True)
    actual = p.resolve(strict=True) if exists else p.parent.resolve(strict=True) / p.name
    if 'onedrive' in str(actual).lower() or str(actual).startswith(('\\\\', '//')) or not actual.is_relative_to(root):
        fail('Path resolves outside C:\\Users\\jason or into OneDrive.')
    if exists and not (actual.is_dir() if folder else actual.is_file()):
        fail('Selected path is not the required type.')
    if not exists and allow_job and actual.exists():
        return approved(str(actual),exists=True,folder=True)
    if not exists and actual.exists():
        fail('Output already exists. Choose another name. (--resume is only for going on with a transcription job.)')
    return actual

def safe_env():
    env = {k: os.environ[k] for k in ('SYSTEMROOT', 'SystemRoot', 'WINDIR') if k in os.environ}
    env['PATH'] = str(FFBIN) + os.pathsep + r'C:\Windows\System32'
    return env

def reported_duration(audio):
    result = subprocess.run([str(FFBIN/'ffprobe.exe'), '-v', 'error', '-protocol_whitelist', 'file,pipe',
        '-show_entries', 'format=duration:stream=codec_type,duration,start_time', '-of', 'json', str(audio)],
        capture_output=True, text=True, timeout=30, env=safe_env(), creationflags=CREATE_NO_WINDOW)
    if result.returncode: fail('Could not read the selected recording.')
    try:
        data = json.loads(result.stdout)
        duration = float(data['format']['duration'])
    except (ValueError, KeyError, TypeError, json.JSONDecodeError):
        fail('Recording has no usable duration.')
    if not math.isfinite(duration) or duration <= 0 or not any(s.get('codec_type') == 'audio' for s in data.get('streams', [])):
        fail('Recording must contain audio with a known duration.')
    tracks=[s for s in data['streams'] if s.get('codec_type')=='audio']
    if len(tracks)!=1:
        fail('Multiple audio tracks. Select a single-track recording to avoid omitting audio.')
    audio_track=tracks[0]
    if audio_track.get('duration') not in (None,'N/A'):
        duration=float(audio_track['duration'])
    if not math.isfinite(duration) or duration<=0: fail('Invalid audio duration.')
    if abs(float(audio_track.get('start_time',0)))>.25:
        fail('Audio has a nonzero start beyond 250 ms. Inspect timestamps before transcription.')
    return duration

# Bitrate estimates, chained Ogg clocks and stalled capture timestamps are
# not sample counts. Measure to EOF without retaining the PCM in memory.
SAMPLE_CLOCK = {'.mp3', '.aac', '.ogg', '.opus', '.mkv', '.webm'}

@lru_cache(maxsize=4)
def clocks(audio,stamp):
    """The length the file reports, and the length of the sound really in it. Kept, because every piece asks."""
    reported=reported_duration(audio)
    # No -xerror: one damaged spot must not refuse the whole tape. The piece it is in still stops.
    result=subprocess.run([str(FFBIN/'ffmpeg.exe'),'-v','error','-nostdin',
        '-protocol_whitelist','file,pipe','-i',str(audio),'-map','0:a:0','-vn',
        '-af','aresample=16000,asetpts=N/SR/TB','-progress','pipe:1','-f','null','-'],
        capture_output=True,text=True,timeout=1800,env=safe_env(),creationflags=CREATE_NO_WINDOW)
    progress=dict(line.split('=',1) for line in result.stdout.splitlines() if '=' in line)
    if result.returncode or progress.get('progress')!='end' or not progress.get('out_time_us','').isdigit():
        fail('Could not measure the complete decoded recording.')
    seconds=round(int(progress['out_time_us'])*16000/1000000)/16000
    if seconds<=0: fail('No decoded audio.')
    if result.stderr.strip():
        print('Warning: this recording has a damaged spot. The work stops there; what is done before it is kept.',file=sys.stderr)
    if abs(seconds-reported)>.25:
        print(f'Warning: file reports {reported:.3f}s but decoded audio lasts {seconds:.3f}s. '
              'Times follow continuous audio; compare with the recording.',file=sys.stderr)
    return reported,seconds

def probe(audio):
    if audio.suffix.lower() not in SAMPLE_CLOCK:
        return reported_duration(audio)
    return clocks(audio,source_stamp(audio))[1]

def selected_end(audio,a,saved_end=None):
    duration=probe(audio)
    end=min(duration,a.start+a.seconds) if a.seconds is not None else duration
    if saved_end is not None and saved_end!=end and audio.suffix.lower() in SAMPLE_CLOCK:
        old=reported_duration(audio)
        if saved_end==(min(old,a.start+a.seconds) if a.seconds is not None else old):
            print(f'Warning: preserving older job end {saved_end:.3f}s instead of {end:.3f}s. '
                  'Start a separate job for full coverage.',file=sys.stderr)
            return saved_end
    return end

def sha256(path):
    h = hashlib.sha256()
    with path.open('rb') as f:
        for block in iter(lambda: f.read(4*1024*1024), b''): h.update(block)
    return h.hexdigest()

def source_stamp(path):
    info = path.stat()
    return (info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns, info.st_ctime_ns)

def require_same_source(path, stamp, expected_hash=None):
    # Equal-length replacements can share a filesystem timestamp. Metadata
    # alone is not enough when accepting a duration or saving reusable work.
    if source_stamp(path) != stamp or (expected_hash is not None and sha256(path) != expected_hash):
        fail('The source changed. Restore the original before resuming.')

def stamp(t, srt=False):
    ms = max(0, round(t*1000)); h, rem = divmod(ms, 3600000); m, rem = divmod(rem, 60000); s, milli = divmod(rem, 1000)
    return f'{h:02d}:{m:02d}:{s:02d}{"," if srt else "."}{milli:03d}'

def exclusive(path, data):
    dc.atomic_new(path,data)

@contextmanager
def job_lock(folder):
    lock=folder/'job.lock'
    if lock.is_symlink() or (lock.exists() and not lock.is_file()):
        fail('Job lock is not a regular file.')
    if lock.exists():
        dc.regular(lock)
        if lock.stat().st_nlink!=1: fail('Job lock has an unexpected link.')
    fd=os.open(lock,os.O_CREAT | os.O_RDWR | getattr(os,'O_BINARY',0),0o600)
    acquired=False
    try:
        if os.name != 'nt':
            import fcntl
            try:
                fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError:
                fail('Another process is using this job; wait for it to finish.')
            yield
            return  # Closing fd releases flock.
        import msvcrt
        if os.fstat(fd).st_size==0: os.write(fd,b'0')
        os.lseek(fd,0,os.SEEK_SET)
        try: msvcrt.locking(fd,msvcrt.LK_NBLCK,1); acquired=True
        except OSError: fail('Another process is using this job; wait for it to finish.')
        yield
    finally:
        if acquired:
            os.lseek(fd,0,os.SEEK_SET); msvcrt.locking(fd,msvcrt.LK_UNLCK,1)
        os.close(fd)

@contextmanager
def recording_lock(source_hash):
    # Same bytes in two differently named selections must not run together.
    # Windows releases this handle on process exit, even on a crash.
    if sys.platform.startswith('linux'):
        # A local abstract socket is released on exit, including after a crash.
        import errno
        import socket
        with socket.socket(socket.AF_UNIX, socket.SOCK_DGRAM) as lock:
            try:
                lock.bind('\0TapeDraft-' + source_hash)
            except OSError as exc:
                if exc.errno != errno.EADDRINUSE:
                    raise
                fail('Another local transcriber job has this recording open.')
            yield
        return
    import ctypes
    from ctypes import wintypes as w
    dll=ctypes.WinDLL('kernel32',use_last_error=True)
    create=dll.CreateMutexW
    create.argtypes=[w.LPVOID,w.BOOL,w.LPCWSTR]
    create.restype=w.HANDLE
    close=dll.CloseHandle
    close.argtypes=[w.HANDLE]
    close.restype=w.BOOL
    ctypes.set_last_error(0)
    handle=create(None,False,'Local\\TapeDraft-'+source_hash)
    err=ctypes.get_last_error()
    if not handle: raise ctypes.WinError(err)
    try:
        if err==183: fail('Another local transcriber job has this recording open.')
        yield
    finally:
        close(handle)

def lower_priority():
    if os.name != 'nt':
        return
    import ctypes
    from ctypes import wintypes
    kernel = ctypes.WinDLL('kernel32')
    current = kernel.GetCurrentProcess
    current.restype = wintypes.HANDLE
    set_priority = kernel.SetPriorityClass
    set_priority.argtypes = [wintypes.HANDLE, wintypes.DWORD]
    set_priority.restype = wintypes.BOOL
    try:
        changed = set_priority(current(), BELOW_NORMAL)
    except OSError:
        changed = False
    if not changed:
        print('Could not lower process priority; the selected thread limit still applies.', file=sys.stderr)


def is_silent(pcm):
    # Unsigned 8-bit PCM is centered at 128; decoded float PCM at zero.
    return pcm.count(128)==len(pcm) if isinstance(pcm,bytes) else len(pcm)>0 and not pcm.any()

def opus_padding(audio, end):
    # Ogg Opus duration can include the initial samples the decoder must skip.
    # Only credit the measured pre-skip at EOF, never a short interior section.
    if audio.suffix.lower() not in ('.opus','.ogg'): return 0
    result=subprocess.run([str(FFBIN/'ffprobe.exe'),'-v','error','-protocol_whitelist','file,pipe',
        '-select_streams','a:0','-read_intervals','%+#1','-show_entries',
        'packet_side_data=skip_samples:stream=codec_name,duration,sample_rate','-of','json',str(audio)],
        capture_output=True,text=True,timeout=30,env=safe_env(),creationflags=CREATE_NO_WINDOW)
    if result.returncode: return 0
    data=json.loads(result.stdout)
    stream=data['streams'][0]
    if stream['codec_name']!='opus' or abs(float(stream['duration'])-end)>1/16000: return 0
    skip=sum(s.get('skip_samples',0) for s in data['packets'][0].get('side_data_list',[]))
    return round(skip*16000/int(stream['sample_rate']))

def read_audio(audio, start, duration, *, audio_filter=None):
    import numpy as np
    # Only a file whose own clock is wrong is counted from its first moment: that is slow in a long tape.
    continuous=False
    if audio.suffix.lower() in SAMPLE_CLOCK:
        reported,seconds=clocks(audio,source_stamp(audio))
        continuous=abs(seconds-reported)>.25
    seek=0 if continuous else max(0,start-1)
    args=[str(FFBIN/'ffmpeg.exe'), '-hide_banner','-loglevel','error','-xerror','-threads','1','-nostdin','-protocol_whitelist','file,pipe',
          # A jump into AAC loses its first moment, so land a second early and drop that second.
          # AAC and WMA also stop a little before -t, so ask for more and keep exactly what was wanted.
          *(['-ss',str(seek)] if seek else []),'-i',str(audio),'-ss',str(start-seek),'-t',str(duration+.25),'-map','0:a:0','-vn']
    if continuous:
        audio_filter='aresample=16000,asetpts=N/SR/TB'+(','+audio_filter if audio_filter else '')
    if audio_filter:
        args.extend(['-af', audio_filter])
    args.extend(['-ac','1','-ar','16000','-f','f32le','pipe:1'])
    p=subprocess.run(args, capture_output=True, timeout=180, env=safe_env(), creationflags=CREATE_NO_WINDOW | BELOW_NORMAL)
    if p.returncode or not p.stdout or len(p.stdout)%4: fail('Could not decode this audio section; progress is preserved.')
    signal=np.frombuffer(p.stdout, dtype='<f4')[:round(duration*16000)].copy()
    # Allow one sample of rounding, not a missing fraction of a word.
    missing=round(duration*16000)-len(signal)
    if 1<missing<=1600 and audio.suffix.lower()=='.wma' and start+duration>=probe(audio)-.01:
        missing=0  # only at the very end: a WMA's stated length is up to two packets too long
    if not np.isfinite(signal).all() or (missing>1 and abs(missing-opus_padding(audio,start+duration))>1):
        fail('Incomplete or invalid audio section. Inspect the source.')
    # A single track may still have two channels that cancel in the mono mix.
    # Residual hum can mask cancellation. Compare quiet 100 ms blocks with
    # the original channels and recover the left side where the sum collapses.
    blocks=signal[:len(signal)//1600*1600].reshape(-1,1600)
    power=np.mean(blocks**2,axis=1)
    quiet=power<.03**2
    if quiet.any():
        args[args.index('-ac')+1]='2'
        stereo=subprocess.run(args,capture_output=True,timeout=180,env=safe_env(),creationflags=CREATE_NO_WINDOW | BELOW_NORMAL)
        if stereo.returncode or len(stereo.stdout)!=len(p.stdout)*2:
            fail('Cannot check silent audio against the individual channels.')
        channels=np.frombuffer(stereo.stdout,dtype='<f4')[:blocks.size*2].reshape(-1,1600,2)
        if not np.isfinite(channels).all(): fail('Invalid audio channel.')
        cancelled=quiet & (np.mean(channels**2,axis=(1,2))>100*power)
        if cancelled.any():
            blocks[cancelled]=channels[cancelled,:,0]
            first=start+int(np.argmax(cancelled))*.1
            print(f'Warning: stereo cancellation near {first:.1f}s. Used left channel for affected '
                  'passages; compare both channels.',file=sys.stderr)
    return signal

def render(segments, meta):
    heading = 'UNVERIFIED MACHINE TRANSCRIPT — compare with the original recording.\n'
    heading += 'Speaker names are not identified; timestamps are approximate.\n\n'
    lines = [f'[{stamp(s["start"])}] {s["text"]}' for s in segments]
    txt=heading+'\n'.join(lines)+'\n'
    srt='\n'.join(f'{i}\n{stamp(s["start"], True)} --> {stamp(s["end"], True)}\n{s["text"]}\n' for i,s in enumerate(segments,1))
    report={'status':'unverified draft','source':meta['audio'],'source_sha256':meta['audio_sha256'],
            'model':'Systran/faster-whisper-small.en','processing':'local CPU int8; no API',
            'speaker_identification':False,'times':'approximate source-audio seconds',
            'note':'Machine transcription can omit or invent words, particularly with noisy audio and pauses. Review against the original.',
            'segments':segments}
    if meta.get('version', 1) >= 3:
        report['audio_filter'] = meta['audio_filter']
    return txt,srt,json.dumps(report,ensure_ascii=False,indent=2)+'\n'

def main(argv=None, *, expected_sha256=None):
    parser=argparse.ArgumentParser(description='Private local tape transcription; preview by default.')
    parser.add_argument('--audio',required=True,help='One selected local recording')
    parser.add_argument('--output',required=True,help='New output folder in an existing local parent')
    parser.add_argument('--start',type=float,default=0,help='Source time in seconds')
    parser.add_argument('--seconds',type=float,default=None,help='Limit to this duration; omit to process remainder')
    parser.add_argument('--threads',type=int,default=2,choices=[1,2,3,4])
    parser.add_argument('--vad',action='store_true',help='Experimental local speech detection. May omit quiet speech.')
    parser.add_argument('--tape-filter',action='store_true',
                        help='Optional speech-band filter for rumble and hiss. Compare against unfiltered audio.')
    parser.add_argument('--check',action='store_true',help='Read-only integrity check of a previous job. No text displayed.')
    parser.add_argument('--run',action='store_true',help='Actually transcribe on CPU')
    parser.add_argument('--resume',action='store_true',help='Resume a previous interrupted job')
    parser.add_argument('--confirm-reviewed-sections',action='store_true',
                        help='Resume older work only after personally checking saved sections against this tape.')
    a=parser.parse_args(argv)
    if a.confirm_reviewed_sections and not a.resume: fail('Confirmation requires --resume.')
    if a.check and (a.run or a.resume): fail('--check is read-only.')
    if a.resume and not a.run: fail('--resume requires --run.')
    audio=approved(a.audio,exists=True)
    if audio.suffix.lower() not in EXT: fail('Unsupported recording extension.')
    output=approved(a.output,exists=a.resume or a.check,folder=a.resume or a.check)
    stamp_before_probe=source_stamp(audio)
    source_sha256=sha256(audio) if a.run or a.check or expected_sha256 is not None else None
    if expected_sha256 is not None and source_sha256!=expected_sha256:
        fail('Source bytes changed since batch preflight. No output was written for this selection.')
    saved=None
    if a.resume or a.check:
        saved=dc.read(output/'job.json')
        if not isinstance(saved,dict) or saved.get('version') not in (1,2,3): fail('Invalid job manifest')
    end=selected_end(audio,a,saved.get('end') if saved else None)
    require_same_source(audio, stamp_before_probe, source_sha256)
    if not math.isfinite(a.start) or a.start < 0 or a.start >= end: fail('Start time must be inside the recording.')
    if a.seconds is not None and (not math.isfinite(a.seconds) or a.seconds<=0): fail('Seconds must be positive.')
    count=math.ceil((end-a.start)/CHUNK)
    if not MODEL.is_dir() or not all((MODEL/n).is_file() for n in ('model.bin','config.json','tokenizer.json','vocabulary.txt')):
        fail('Local speech model is missing. It must be installed separately before transcription.')
    if not a.run and not a.check:
        print(json.dumps({'mode':'preview','audio':str(audio),'output':str(output),'start_seconds':a.start,'end_seconds':end,
          'sections':count,'vad':a.vad,'tape_filter':a.tape_filter,'engine':'local CPU','api_calls':0,
          'note':'No transcription or output created. Add --run to start.'},indent=2)); return
    if a.run:
        lower_priority()
    identity={'version':1,'audio':str(audio),'audio_sha256':source_sha256,'start':a.start,'end':end,'chunk_seconds':CHUNK,
              'overlap_seconds':OVERLAP,'model':'small.en','model_sha256':sha256(MODEL/'model.bin')}
    if saved is not None:
        if saved['version']==1 and a.vad: fail('Legacy jobs do not use VAD.')
        if saved['version']<3 and a.tape_filter: fail('Legacy jobs do not use the tape filter.')
    version = saved['version'] if saved is not None else 3
    if version >= 2:
        identity.update(version=version,vad=a.vad,threads=a.threads,beam_size=5,
                        assets={k:sha256(MODEL/k) for k in ('config.json','tokenizer.json','vocabulary.txt')})
    if version >= 3:
        identity['audio_filter'] = TAPE_FILTER if a.tape_filter else None
        if saved is None or 'sparse_span_review' in saved:
            identity['sparse_span_review'] = True
    if (a.resume or a.check) and saved!=identity:
        fail('Resume refused: job settings or source/model hash do not match.')
    if a.check:
        unconfirmed=[]
        state,done,segments=dc.inspect(output,identity,render,unconfirmed)
        needs_review=state=='resume' and needs_confirmation(output,version,unconfirmed)
        if needs_review and expected_sha256 is not None: fail(REVIEW_REQUIRED)
        print(json.dumps(dict(mode='read-only',state=state,sections=done,total=count,
              resume_review=REVIEW_REQUIRED if needs_review else None,
              legacy=identity['version']==1,review_windows=len(dc.review(segments,identity)) if done==count else None,
              api_calls=0,verified_transcript=False,
              caution='File integrity only. Even zero flagged passages may contain incorrect words. Respect prior listening notes.',
              listening=dc.review(segments,identity) if done==count else [])))
        return state
    with recording_lock(identity['audio_sha256']):
        return run_locked(a,audio,output,identity,count,end,stamp_before_probe)

REVIEW_REQUIRED=('Older sections need listening against the original tape. After checking them, '
                 'resume this job individually with --confirm-reviewed-sections or start a separate job.')

def needs_confirmation(output,version,unconfirmed):
    # A matching partial publication already passed the old end-of-run check.
    # V1 has no section binding, so it always needs explicit review before reuse.
    marker='finalizing.json' if version>=3 else 'transcript.txt'
    return bool(unconfirmed) and (version==1 or not (output/marker).exists())

def run_locked(a,audio,output,identity,count,end,source_version):
    manifest=output/'job.json'
    if not a.resume:
        output.mkdir()
        try:
            exclusive(manifest,json.dumps(identity,indent=2)+'\n')
        except BaseException:
            # Roll back only this run's still-empty directory, never saved work.
            try:
                output.rmdir()
            except OSError:
                pass
            raise
    with job_lock(output), ExitStack() as scratch:
        if dc.read(manifest)!=identity: fail('Manifest changed while acquiring the job lock.')
        if a.resume:
            unconfirmed=[]
            state,done,all_segments=dc.inspect(output,identity,render,unconfirmed)
            if state=='complete': fail('Final files already exist. Preserve this job.')
            # Older writers could save a section before noticing a source change.
            if not a.confirm_reviewed_sections and needs_confirmation(output,identity['version'],unconfirmed):
                fail(REVIEW_REQUIRED)
        else:
            done,all_segments=0,[]
        os.environ.update({'HF_HUB_OFFLINE':'1','TRANSFORMERS_OFFLINE':'1','HF_HUB_DISABLE_TELEMETRY':'1',
                           'OMP_NUM_THREADS':str(a.threads),'OPENBLAS_NUM_THREADS':str(a.threads),'MKL_NUM_THREADS':str(a.threads)})
        model=None
        if done<count:
            # FFmpeg opens a filename, not our previously hashed file handle.
            # Decode one verified private copy so swapping source folders cannot mix tapes.
            temp=Path(scratch.enter_context(tempfile.TemporaryDirectory(dir=output)))
            snapshot=temp/('source'+audio.suffix)
            shutil.copyfile(audio,snapshot)
            if sha256(snapshot)!=identity['audio_sha256']: fail('The source changed while copying.')
            if selected_end(snapshot,a,end if a.resume else None)!=end:
                fail('The source changed while measuring duration.')
        print(f'Local CPU transcription; {count} section(s). No API calls.',flush=True)
        for index in range(done,count):
            start=a.start+index*CHUNK; stop=min(end,start+CHUNK)
            section=output/f'section-{index+1:05d}.json'
            if model is None:
                from faster_whisper import WhisperModel
                model=WhisperModel(str(MODEL),device='cpu',compute_type='int8',cpu_threads=a.threads,num_workers=1,local_files_only=True)
            decode_start=max(a.start,start-OVERLAP); decode_end=min(end,stop+OVERLAP)
            require_same_source(audio, source_version)
            signal=read_audio(snapshot,decode_start,decode_end-decode_start,
                              audio_filter=identity.get('audio_filter'))
            require_same_source(audio, source_version, identity['audio_sha256'])
            if is_silent(signal):
                parts=()
            else:
                parts,info=model.transcribe(signal,language='en',beam_size=5,vad_filter=a.vad,condition_on_previous_text=False)
            segments=[]
            for seg in parts:
                # Model padding can put a cue beyond the audio supplied for this section.
                begin,finish=float(seg.start),float(seg.end)
                if not math.isfinite(begin) or not math.isfinite(finish) or finish<=begin:
                    fail('Invalid model timestamp; section not saved.')
                left=max(decode_start,decode_start+begin)
                right=min(decode_end,decode_start+finish)
                midpoint=(left+right)/2
                rounded_left,rounded_right=round(left,3),round(right,3)
                text=seg.text.strip()
                if text and rounded_right>rounded_left and start<=midpoint<stop:
                    segments.append({'start':rounded_left,'end':rounded_right,'text':text,
                      'avg_logprob':round(float(seg.avg_logprob),4),'no_speech_probability':round(float(seg.no_speech_prob),4)})
                    rate=8000 if isinstance(signal,bytes) else 16000
                    window=signal[round((left-decode_start)*rate):round((right-decode_start)*rate)]
                    if len(window) and is_silent(window):
                        segments[-1]['digital_silence']=True
            record=dict(index=index,start=start,end=stop,segments=segments,
                        decoded_source_sha256=identity['audio_sha256'])
            if identity['version']>=2: dc.seal(record,identity)
            dc.verify(record,index,start,stop,identity)
            require_same_source(audio, source_version)
            exclusive(section,json.dumps(record,ensure_ascii=False,indent=2,allow_nan=False)+'\n')
            all_segments.extend(segments); print(f'Section {index+1}/{count}: saved.',flush=True)
        if sha256(audio)!=identity['audio_sha256']:
            fail('The source changed during transcription; saved sections need review and no final transcript was created.')
        require_same_source(audio, source_version)
        done,verified=dc.coverage(output,identity)
        if done!=count or verified!=all_segments or dc.read(manifest)!=identity: fail('Job changed during processing.')
        dc.finalize(output,identity,dc.final_data(render,verified,identity))
        state,_,_=dc.inspect(output,identity,render)
        if state!='complete': fail('Finalization incomplete. Resume this job.')
        print(f'Finished. Drafts saved in {output}. No API calls.',flush=True)
        return state

def console_main():
    # Packaged command parity with direct execution. Vibe Computer Code, 2026-12-18.
    try: main()
    except KeyboardInterrupt: print('Stopped. Completed sections remain for --resume.',file=sys.stderr); return 130
    except Exception as exc: print(f'Error: {exc}',file=sys.stderr); return 1
    return 0

if __name__=='__main__':
    sys.exit(console_main())
