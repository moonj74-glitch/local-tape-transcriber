#!/usr/bin/env python
"""Local, explicitly requested tape transcription. Never uploads audio."""
from __future__ import annotations
import argparse
from contextlib import contextmanager
import hashlib
import json
import math
import os
from pathlib import Path
import subprocess
import sys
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
        fail('Output already exists; use --resume only for an existing job.')
    return actual

def safe_env():
    env = {k: os.environ[k] for k in ('SYSTEMROOT', 'SystemRoot', 'WINDIR') if k in os.environ}
    env['PATH'] = str(FFBIN) + os.pathsep + r'C:\Windows\System32'
    return env

def probe(audio):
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


def read_audio(audio, start, duration, *, audio_filter=None):
    import numpy as np
    args=[str(FFBIN/'ffmpeg.exe'), '-hide_banner','-loglevel','error','-xerror','-threads','1','-nostdin','-protocol_whitelist','file,pipe',
          '-ss',str(start),'-i',str(audio),'-t',str(duration),'-map','0:a:0','-vn']
    if audio_filter:
        args.extend(['-af', audio_filter])
    args.extend(['-ac','1','-ar','16000','-f','f32le','pipe:1'])
    p=subprocess.run(args, capture_output=True, timeout=180, env=safe_env(), creationflags=CREATE_NO_WINDOW | BELOW_NORMAL)
    if p.returncode or not p.stdout or len(p.stdout)%4: fail('Could not decode this audio section; progress is preserved.')
    signal=np.frombuffer(p.stdout, dtype='<f4').copy()
    # Allow one sample of rounding, not a missing fraction of a word.
    if len(signal)<round(duration*16000)-1 or not np.isfinite(signal).all():
        fail('Incomplete or invalid audio section. Inspect the source.')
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
    a=parser.parse_args(argv)
    if a.check and (a.run or a.resume): fail('--check is read-only.')
    if a.resume and not a.run: fail('--resume requires --run.')
    audio=approved(a.audio,exists=True)
    if audio.suffix.lower() not in EXT: fail('Unsupported recording extension.')
    output=approved(a.output,exists=a.resume or a.check,folder=a.resume or a.check)
    stamp_before_probe=source_stamp(audio)
    source_sha256=sha256(audio) if a.run or a.check else expected_sha256
    if expected_sha256 is not None and source_sha256!=expected_sha256:
        fail('Source bytes changed since batch preflight. No output was written for this selection.')
    duration=probe(audio)
    require_same_source(audio, stamp_before_probe, source_sha256)
    if not math.isfinite(a.start) or a.start < 0 or a.start >= duration: fail('Start time must be inside the recording.')
    if a.seconds is not None and (not math.isfinite(a.seconds) or a.seconds<=0): fail('Seconds must be positive.')
    end=min(duration,a.start+a.seconds) if a.seconds is not None else duration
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
    saved=None
    if a.resume or a.check:
        saved=dc.read(output/'job.json')
        if not isinstance(saved,dict) or saved.get('version') not in (1,2,3): fail('Invalid job manifest')
        if saved['version']==1 and a.resume:
            fail('Legacy jobs lack section source binding. Preserve the folder and start a new job.')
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
        state,done,segments=dc.inspect(output,identity,render)
        print(json.dumps(dict(mode='read-only',state=state,sections=done,total=count,
              legacy=identity['version']==1,review_windows=len(dc.review(segments,identity)) if done==count else None,
              api_calls=0,verified_transcript=False,
              caution='File integrity only. Even zero flagged passages may contain incorrect words. Respect prior listening notes.',
              listening=dc.review(segments,identity) if done==count else [])))
        return state
    with recording_lock(identity['audio_sha256']):
        return run_locked(a,audio,output,identity,count,end,stamp_before_probe)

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
    with job_lock(output):
        if dc.read(manifest)!=identity: fail('Manifest changed while acquiring the job lock.')
        if a.resume:
            state,done,all_segments=dc.inspect(output,identity,render)
            if state=='complete': fail('Final files already exist. Preserve this job.')
        else:
            done,all_segments=0,[]
        os.environ.update({'HF_HUB_OFFLINE':'1','TRANSFORMERS_OFFLINE':'1','HF_HUB_DISABLE_TELEMETRY':'1',
                           'OMP_NUM_THREADS':str(a.threads),'OPENBLAS_NUM_THREADS':str(a.threads),'MKL_NUM_THREADS':str(a.threads)})
        model=None
        print(f'Local CPU transcription; {count} section(s). No API calls.',flush=True)
        for index in range(done,count):
            start=a.start+index*CHUNK; stop=min(end,start+CHUNK)
            section=output/f'section-{index+1:05d}.json'
            if model is None:
                from faster_whisper import WhisperModel
                model=WhisperModel(str(MODEL),device='cpu',compute_type='int8',cpu_threads=a.threads,num_workers=1,local_files_only=True)
            decode_start=max(a.start,start-OVERLAP); decode_end=min(end,stop+OVERLAP)
            require_same_source(audio, source_version)
            signal=read_audio(audio,decode_start,decode_end-decode_start,
                              audio_filter=identity.get('audio_filter'))
            require_same_source(audio, source_version, identity['audio_sha256'])
            # Unsigned 8-bit PCM is centered at 128; float PCM at zero.
            silent = (signal.count(128)==len(signal) if isinstance(signal, bytes)
                      else len(signal)>0 and not signal.any())
            if silent:
                parts=()
            else:
                parts,info=model.transcribe(signal,language='en',beam_size=5,vad_filter=a.vad,condition_on_previous_text=False)
            segments=[]
            for seg in parts:
                # Model padding can put a cue beyond the audio supplied for this section.
                begin,finish=float(seg.start),float(seg.end)
                if not math.isfinite(begin) or not math.isfinite(finish):
                    fail('Invalid model timestamp; section not saved.')
                left=max(decode_start,decode_start+begin)
                right=min(decode_end,decode_start+finish)
                midpoint=(left+right)/2
                rounded_left,rounded_right=round(left,3),round(right,3)
                text=seg.text.strip()
                if text and rounded_right>rounded_left and start<=midpoint<stop:
                    segments.append({'start':rounded_left,'end':rounded_right,'text':text,
                      'avg_logprob':round(float(seg.avg_logprob),4),'no_speech_probability':round(float(seg.no_speech_prob),4)})
            record=dict(index=index,start=start,end=stop,segments=segments)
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
