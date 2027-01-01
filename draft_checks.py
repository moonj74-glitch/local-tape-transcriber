"""Local draft checks. No recognition, identifying labels, or archive decisions."""
import hashlib
import json
import math
import os
import tempfile
from pathlib import Path


def digest(obj):
    data = json.dumps(obj, ensure_ascii=False, sort_keys=True, separators=(',', ':'), allow_nan=False)
    return hashlib.sha256(data.encode('utf-8')).hexdigest()


def atomic_new(path, data):
    """Do not expose truncated JSON if the writer is interrupted."""
    temp = None
    try:
        with tempfile.NamedTemporaryFile(dir=path.parent, prefix='.writing-', suffix='.tmp',
                                         delete=False, mode='wb') as fp:
            temp = Path(fp.name)
            fp.write(data.encode('utf-8'))
            fp.flush()
            os.fsync(fp.fileno())
        if os.name == 'nt':
            # Windows rename is atomic within a folder and refuses an existing target.
            os.rename(temp, path)
        else:
            os.link(temp, path)
    finally:
        if temp is not None:
            temp.unlink(missing_ok=True)


def regular(path):
    if path.is_symlink() or path.is_junction() or not path.is_file() or path.resolve()!=path:
        raise ValueError('Expected a regular job file. Inspect the saved job.')
    return path


def read(path):
    return json.loads(regular(path).read_text(encoding='utf-8'))


def seal(section, meta):
    section['job_digest'] = digest(meta)
    section['section_digest'] = digest(section)
    return section


def finite(x):
    return type(x) in (float,int) and math.isfinite(x)


def verify(section, index, start, stop, meta):
    if not isinstance(section,dict):
        raise ValueError('Invalid saved section')
    if meta['version']>=2:
        payload = {k:v for k,v in section.items() if k!='section_digest'}
        if section.get('job_digest')!=digest(meta) or section.get('section_digest')!=digest(payload):
            raise ValueError('Section checksum or provenance mismatch. Inspect before resuming.')
    if (section.get('index'),section.get('start'),section.get('end'))!=(index,start,stop) or not isinstance(section.get('segments'),list):
        raise ValueError('Saved section has incorrect timing or index.')
    prev=-1
    for s in section['segments']:
        if not isinstance(s,dict) or not all(finite(s.get(k)) for k in ('start','end','avg_logprob','no_speech_probability')):
            raise ValueError('Invalid segment record')
        left,right=s['start'],s['end']
        mid=(left+right)/2
        if not (isinstance(s.get('text'),str) and s['text'].strip() and
                0<=s['no_speech_probability']<=1 and left>=prev and left<right and
                left>=max(meta['start'],start-meta['overlap_seconds'])-.001 and
                right<=min(meta['end'],stop+meta['overlap_seconds'])+.001 and
                start-.001<=mid<=stop+.001):
            raise ValueError('Invalid text, section ownership or segment timing')
        prev=left
    return section['segments']


def review(segments,meta):
    """Flag candidates for listening. Never discard a word or guess a speaker."""
    flags=[]
    def mark(a,b,reason):
        flags.append(dict(start=round(max(meta['start'],a),3),end=round(min(meta['end'],b),3),reason=reason))
    cursor=meta['start']
    last=None
    for s in segments:
        a,b=s['start'],s['end']
        if s.get('digital_silence'):
            mark(a,b,'Words timed entirely in digital silence. Check for invented speech.')
        if a-cursor>=5:
            mark(cursor,a,'No words returned for at least five seconds')
        if a<cursor-.025:
            mark(a,cursor,'Overlapping timestamps. Check for duplicate words')
        if s.get('avg_logprob',0)<-0.85 or s.get('no_speech_probability',0)>=.5:
            mark(a,b,'Low model confidence or possible non-speech')
        words=s['text'].casefold().split()
        if meta.get('sparse_span_review') and b-a>=8 and len(words)*2<=b-a:
            mark(a,b,'Very few words across a long span. Compare the draft with the audio.')
        if last and words==last and a-cursor<=2:
            mark(a,b,'Repeated phrase. Confirm against recording')
        if len(words)>=12 and len(set(words))/len(words)<.27:
            mark(a,b,'Unusually repetitive output')
        cursor=max(cursor,b)
        last=words
    if meta['end']-cursor>=5 or not segments:
        mark(cursor,meta['end'],'No words returned. Listen for missed speech')
    step=meta['chunk_seconds']
    for i in range(1,math.ceil((meta['end']-meta['start'])/step)):
        t=meta['start']+step*i
        mark(t-2,t+2,'Section boundary. Check for omitted or repeated words')
    return sorted(flags,key=lambda x:x['start'])


def coverage(folder,meta,unconfirmed=None):
    """Require one consecutive prefix. Scan before doing any further work."""
    count=math.ceil((meta['end']-meta['start'])/meta['chunk_seconds'])
    paths=set(folder.glob('section-*.json'))
    if len(paths)>count or any(folder/f'section-{i+1:05d}.json' not in paths for i in range(len(paths))):
        raise ValueError('Unexpected sections or gap in saved sections. Inspect the job.')
    segments=[]
    for i in range(len(paths)):
        path=folder/f'section-{i+1:05d}.json'
        start=meta['start']+i*meta['chunk_seconds']
        stop=min(meta['end'],start+meta['chunk_seconds'])
        part=read(path)
        segments.extend(verify(part,i,start,stop,meta))
        if unconfirmed is not None and (meta['version']==1 or part.get('decoded_source_sha256')!=meta['audio_sha256']):
            unconfirmed.append(i+1)
    return len(paths),segments


def final_data(render,segments,meta):
    result=dict(zip(('transcript.txt','transcript.srt','transcript.json'), render(segments,meta)))
    if meta['version']>=2:
        flags=review(segments,meta)
        result['listening-review.json']=json.dumps({
            'status':'Unverified listening suggestions. No archive or review decision.',
            'source_sha256':meta['audio_sha256'],'job_digest':digest(meta),
            'source_seconds':[meta['start'],meta['end']], 'flags':flags
        },ensure_ascii=False,indent=2)+'\n'
    return result


def final_state(folder,meta,files,sections_complete):
    present=[name for name in files if os.path.lexists(folder/name)]
    if meta['version'] < 3:
        if present and not sections_complete:
            raise ValueError('Partial final set. Inspect the job without overwriting it.')
        verify_drafts(folder, files, present)
        return 'complete' if len(present)==len(files) else 'resume'

    plan_path=folder/'finalizing.json'
    receipt_path=folder/'finalized.json'
    planned=os.path.lexists(plan_path)
    finalized=os.path.lexists(receipt_path)
    if not (planned or finalized or present):
        return 'resume'
    if not planned or not sections_complete or (finalized and len(present)!=len(files)):
        raise ValueError('Partial final set or missing finalization record. Inspect the job.')
    plan=final_plan(meta,files)
    if read(plan_path)!=plan or (finalized and read(receipt_path)!=plan):
        raise ValueError('Finalization record differs from the verified sections. Inspect the job.')
    verify_drafts(folder,files,present)
    return 'complete' if finalized else 'resume'


def verify_drafts(folder,files,present):
    for name in present:
        if regular(folder/name).read_bytes()!=files[name].encode('utf-8'):
            raise ValueError('Saved draft differs from its sections. Inspect the job.')


def final_plan(meta,files):
    return {
        'job_digest':digest(meta),
        'files':{name:hashlib.sha256(content.encode('utf-8')).hexdigest() for name,content in files.items()},
    }


def finalize(folder,meta,files):
    if final_state(folder,meta,files,True)=='complete':
        raise ValueError('Final files already exist. Preserve this job.')
    if meta['version'] >= 3:
        plan=json.dumps(final_plan(meta,files),indent=2)+'\n'
        if not os.path.lexists(folder/'finalizing.json'):
            atomic_new(folder/'finalizing.json',plan)
    for name,content in files.items():
        if not os.path.lexists(folder/name):
            atomic_new(folder/name,content)
    if meta['version'] >= 3:
        verify_drafts(folder,files,files)
        atomic_new(folder/'finalized.json',plan)


def inspect(folder,meta,render,unconfirmed=None):
    count,segments=coverage(folder,meta,unconfirmed)
    total=math.ceil((meta['end']-meta['start'])/meta['chunk_seconds'])
    files=final_data(render,segments,meta)
    return final_state(folder,meta,files,count==total),count,segments
