"""Benchmark the local engine with known words and deterministic tape-like noise."""
import argparse
import json
from pathlib import Path
import re
import socket
import sys
import time
import wave

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import transcriber as t

REFERENCE = ('this is a local transcription test the recording stays on this computer '
             'the quick brown fox jumps over the lazy dog').split()


def block_network(*args, **kwargs):
    raise RuntimeError('Network blocked during the offline benchmark')


def word_distance(expected, observed):
    previous = list(range(len(observed) + 1))
    for row, target in enumerate(expected, 1):
        current = [row]
        for column, word in enumerate(observed, 1):
            current.append(min(current[-1] + 1, previous[column] + 1,
                               previous[column - 1] + (target != word)))
        previous = current
    return previous[-1]


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--source', required=True,
                        help='Existing synthetic speech WAV; private audio is not included in the package')
    parser.add_argument('--output', required=True)
    parser.add_argument('--run', action='store_true')
    args = parser.parse_args()
    root = t.approved(args.output, exists=False)
    if not args.run:
        print('Synthetic tests only. Add --run to create the new folder.')
        return
    socket.socket.connect = block_network
    socket.socket.connect_ex = block_network
    socket.create_connection = block_network
    import numpy as np

    source = t.approved(args.source, exists=True)
    voice = t.read_audio(source, 0, t.probe(source))
    root.mkdir()
    rng = np.random.default_rng(317)
    speech = np.concatenate([np.zeros(16000), voice * .04, np.zeros(96000)])
    quiet = speech + rng.normal(0, .00095, len(speech))
    seconds = np.arange(len(speech)) / 16000
    interference = (.018 * np.sin(2 * np.pi * 60 * seconds)
                    + .007 * np.sin(2 * np.pi * 5900 * seconds)
                    + rng.normal(0, .0011, len(speech)))
    cases = [
        ('quiet', quiet, REFERENCE, [(), ('--vad',)]),
        ('hum-and-hiss', speech + interference, REFERENCE, [(), ('--tape-filter',)]),
        ('interference-only', interference[:128000], [], [(), ('--tape-filter',)]),
    ]
    results = []
    for name, samples, expected, settings in cases:
        source = root/f'{name}.wav'
        with source.open('xb') as dest, wave.open(dest, 'wb') as output:
            output.setparams((1, 2, 16000, 0, 'NONE', 'NONE'))
            output.writeframes(np.rint(samples * 32767).astype('<i2').tobytes())
        for flags in settings:
            option = flags[0][2:] if flags else 'unfiltered'
            folder = root/f'{name}-{option}'
            command = ['--audio', str(source), '--output', str(folder), '--threads', '1', *flags]
            start = time.perf_counter()
            t.main(command + ['--run'])
            elapsed = round(time.perf_counter() - start, 2)
            if t.main(command + ['--check']) != 'complete':
                raise RuntimeError('The synthetic output did not verify')
            segments = json.loads((folder/'transcript.json').read_text(encoding='utf-8'))['segments']
            words = re.findall('[a-z]+', ' '.join(s['text'] for s in segments).lower())
            result = dict(case=name, settings=option, reference_words=len(expected),
                          output_words=len(words), word_errors=word_distance(expected, words),
                          elapsed_seconds=elapsed)
            results.append(result)
            print('RESULT', json.dumps(result), flush=True)
    t.exclusive(root/'synthetic-results.json', json.dumps(results, indent=2) + '\n')


if __name__ == '__main__':
    main()
