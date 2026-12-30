# Local Tape Transcriber — package guide

Signed: **Vibe Computer Code**, 2026-12-18.

Made for Jason Moon's PC. Do not publish it to a package index. No recordings, transcripts or speech model are included. On another computer, set the three variables under Configuration.

## Install

From a source checkout:

```powershell
py -m pip install -e .
py -m pip install -e '.[transcription]'
```

The base install uses only the Python standard library. The `transcription` extra adds the pinned local Faster Whisper runtime. Model weights and FFmpeg are separate and are never downloaded by this package.

Console commands:

- `local-tape-transcriber`: one explicitly selected recording; preview by default.
- `local-tape-batch`: an explicit JSON list; preview by default.

## Configuration

| Variable | Default on Jason's PC |
|---|---|
| `LOCAL_TAPE_TRANSCRIBER_ROOT` | `C:\Users\jason` |
| `LOCAL_TAPE_TRANSCRIBER_MODEL` | `C:\Users\jason\api-programs\local-tape-transcriber\models\small.en` |
| `LOCAL_TAPE_TRANSCRIBER_FFMPEG_BIN` | `C:\Users\jason\scoop\apps\ffmpeg-shared\current\bin` |

The absolute model default keeps an installed wheel from looking under `site-packages`. Set the environment variables for another clone or machine.

## Safety and privacy

- Input and output paths must be approved absolute local C: paths inside the configured root, outside OneDrive; UNC, traversal, and existing outputs are refused.
- Transcription is local CPU only, with offline model flags. No audio or transcript is sent to a transcription API.
- Output is an **unverified machine draft**. Listen against the original; speaker identification and verbatim accuracy are not claimed.
- Existing source recordings, transcripts, receipts, and job outputs are never overwritten or deleted to make a run succeed.
- Wheel/sdist artifacts contain only the three Python modules and package metadata. Models, virtual environments, audio/video, transcripts, real-tape material, synthetic job folders, databases, locks, environment files, and caches are excluded. The historical project `README.md` is also excluded from package artifacts; `PACKAGE_README.md` is used instead.

## Tests

```powershell
py -m unittest discover -s tests -p 'test_*.py' -v
```

Tests use synthetic data and fakes. They do not require a model, network, FFmpeg, real recordings, or API spend. Real transcription accuracy and real-model behavior remain DO NOT KNOW until separately authorized and tested.

— Vibe Computer Code
