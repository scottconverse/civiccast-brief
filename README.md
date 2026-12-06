# CivicCast Brief pinned dependencies (branch `pinned-deps`)

Pinned copies of the models CivicCast Brief needs at run time, so a cache cleanup or a
Hugging Face change can never stop the weekly runs again. Restore = download the `deps-models-20261205` release asset (or this branch), unzip to a folder and set `HF_HOME` to its `hf` folder
(the diarizer then loads everything offline).

## What is here (Hugging Face cache layout, `hf\hub\`)

| Model | Revision | License | Why |
|---|---|---|---|
| pyannote/speaker-diarization-3.1 | 84fd25912480287da0247647c3d2b4853cb3ee5d | MIT | the diarization pipeline (`speech/__main__.py` default) |
| pyannote/segmentation-3.0 | e66f3d3b9eb0873085418a7b813d3b369bf160bb | MIT | segmentation model used by 3.1 |
| pyannote/wespeaker-voxceleb-resnet34-LM | 837717ddb9ff5507820346191109dc79c958d614 | see model card | speaker embedding model used by 3.1 |
| pyannote/speaker-diarization-community-1 | 3533c8cf8e369892e6b79ff1bf80f7b0286a54ee | CC-BY-4.0 | PLDA weights that pyannote.audio 4.x loads by default |

Downloaded Dec 5 2026 with pyannote.audio 4.0.7 and huggingface_hub 2.4.0; offline load of
`Pipeline.from_pretrained("pyannote/speaker-diarization-3.1")` verified the same day.
The Hugging Face models are gated (accept terms on each model page); the download token is in
Windows Credential Manager as `CivicCastBrief/huggingface` and is NOT stored here.

## Not in git
`lfm3\` (LFM3 voice model GGUF files, over GitHub's 100 MB file limit) stays local only.

