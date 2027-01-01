#!/usr/bin/env python
"""Process an explicitly selected list of recordings, one at a time."""
import argparse
from contextlib import redirect_stdout
import io
import json
import math
from pathlib import Path
import sys
import transcriber as t

def unique_fields(pairs):
    item = {}
    for key, value in pairs:
        if key in item:
            t.fail(f'Duplicate batch field: {key}.')
        item[key] = value
    return item

def load_list(filename, threads, recover=False):
    p=t.approved(filename,exists=True)
    if p.suffix.lower()!='.json' or p.stat().st_size>1024*1024: t.fail('Select a JSON list under 1 MB.')
    items=json.loads(p.read_text(encoding='utf-8-sig'), object_pairs_hook=unique_fields)
    if not isinstance(items,list) or not 1<=len(items)<=100: t.fail('The list must contain 1–100 explicitly selected jobs.')
    jobs=[]; destinations=set(); fingerprints={}; intervals_by_digest={}
    for n,item in enumerate(items,1):
        if not isinstance(item,dict) or set(item)-{'audio','output','start','seconds','vad','tape_filter'} or not isinstance(item.get('audio'),str) or not isinstance(item.get('output'),str):
            t.fail(f'Invalid job {n}; each needs audio and output paths.')
        out=t.approved(item['output'],exists=False,allow_job=recover)
        key=str(out).casefold()
        if key in destinations: t.fail('Each job needs its own new output folder.')
        destinations.add(key)
        audio=t.approved(item['audio'],exists=True)
        args=['--audio',str(audio),'--output',str(out),'--threads',str(threads)]
        for field in ('start','seconds'):
            if field in item:
                value=item[field]
                if isinstance(value,bool) or not isinstance(value,(int,float)) or not math.isfinite(value): t.fail(f'Invalid {field} in job {n}.')
                if field=='start' and value<0: t.fail(f'Invalid start in job {n}: must be zero or more.')
                if field=='seconds' and value<=0: t.fail(f'Invalid seconds in job {n}: must be positive.')
                args.extend(['--'+field,str(value)])
        for field in ('vad','tape_filter'):
            if field in item and type(item[field]) is not bool:
                t.fail(f'{field} must be true or false.')
            if item.get(field):
                args.append('--'+field.replace('_','-'))
        if audio not in fingerprints:
            fingerprints[audio]=t.sha256(audio)
        digest=fingerprints[audio]
        start=item.get('start',0)
        end=start+item['seconds'] if 'seconds' in item else math.inf
        intervals=intervals_by_digest.setdefault(digest,[])
        for other_start, other_end, other_job in intervals:
            if max(start,other_start)<min(end,other_end):
                t.fail(f'Jobs {other_job} and {n} select overlapping intervals of identical audio bytes.')
        intervals.append((start,end,n))
        jobs.append((args,digest,str(audio),str(out)))
    return jobs

def main(argv=None):
    p=argparse.ArgumentParser(description='Explicit local transcription list; preview is the default.')
    p.add_argument('--manifest',required=True,help='Local JSON list of audio and new output paths')
    p.add_argument('--threads',type=int,default=2,choices=[1,2,3,4])
    p.add_argument('--recover',action='store_true',help='Verify existing jobs and preview a safe continuation')
    p.add_argument('--run',action='store_true')
    p.add_argument('--json',action='store_true',help='Print a machine-readable preflight report (for scripts and AI agents)')
    args=p.parse_args(argv)
    jobs=load_list(args.manifest,args.threads,args.recover)
    json_preview=args.json and not args.run
    if not json_preview:
        print(f'Checking {len(jobs)} explicitly selected recording(s).',flush=True)
    states=[]; preflight=[]
    for job,digest,audio,out in jobs:
        if json_preview:
            # Run the same probe/model preflight as human preview, but keep stdout
            # to one aggregate JSON object. Vibe Computer Code, 2026-12-18.
            stream=io.StringIO()
            with redirect_stdout(stream):
                if args.recover and Path(job[3]).is_dir():
                    state=t.main(job+['--check'],expected_sha256=digest)
                else:
                    t.main(job,expected_sha256=digest)
                    state='new'
            states.append(state)
            try: report=json.loads(stream.getvalue())
            except json.JSONDecodeError: t.fail('A job preflight did not return valid JSON.')
            preflight.append(report)
        elif args.recover and Path(job[3]).is_dir():
            states.append(t.main(job+['--check'],expected_sha256=digest))
        else:
            t.main(job,expected_sha256=digest)
            states.append('new')
    if not args.run:
        if json_preview:
            rows=[{'audio':a,'output':o,'sha256':d,'preflight':report}
                  for (_,d,a,o),report in zip(jobs,preflight)]
            print(json.dumps({'mode':'preview','jobs':rows,'api_calls':0},indent=2),flush=True)
        else:
            print('Preview only; no recordings processed. Add --run to begin.',flush=True)
        return
    for i,(job,digest,audio,out) in enumerate(jobs,1):
        state=states[i-1]
        if state=='complete':
            if t.main(job+['--check'],expected_sha256=digest)!='complete':
                t.fail('Completed job changed during preflight.')
            print(f'Job {i} already complete. No transcription repeated.')
            continue
        print(f'Starting job {i}/{len(jobs)}.',flush=True)
        states[i-1]=t.main(job+['--run']+(['--resume'] if state=='resume' else []),expected_sha256=digest)
    print('Batch complete; all drafts need review. No API calls.',flush=True)
    if args.json:
        print(json.dumps({'mode':'complete','jobs':[{'audio':a,'output':o,'sha256':d,'state':states[i]} for i,(_,d,a,o) in enumerate(jobs)],'api_calls':0},indent=2),flush=True)

def console_main():
    # Packaged command parity with direct execution. Vibe Computer Code, 2026-12-18.
    try: main()
    except KeyboardInterrupt: print('Batch stopped; completed jobs and sections remain.',file=sys.stderr);return 130
    except Exception as exc: print(f'Error: {exc}',file=sys.stderr);return 1
    return 0

if __name__=='__main__':
    sys.exit(console_main())
