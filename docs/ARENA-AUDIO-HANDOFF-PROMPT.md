# Arena prompt: fixed Curio package recipe

Use this prompt after the return-manifest implementation is available on
`origin/master` and the Drive handoff folder is shared with Arena. Replace
`<EPISODE_ID>` and `<DRIVE_FOLDER_ID>`. The repo command below seals the files;
Arena's render tool itself is still an Arena-side action because this project
does not expose an Arena agent API or render executable.

```text
Follow this fixed CurioPuff package recipe for episode <EPISODE_ID>.

First clone the current Curio repo, which contains the package verifier:

    git clone --depth 1 --branch master https://github.com/abhishek-mule/curiopuff-studio.git curio
    cd curio

Input: retrieve the exact WAV named `<EPISODE_ID>-voice-<sha12>.wav`, its
matching `<EPISODE_ID>-narration_provenance-<sha12>.json`, and the
human-accepted `<EPISODE_ID>-script-<sha12>.txt` from Drive folder
<DRIVE_FOLDER_ID>. Confirm the provenance's script hash matches the script
file and its audio hash matches the WAV. Do not synthesize, replace, or rewrite
the narration. Preserve the source WAV.

Use the WAV as the narration master. Convert/resample to the render mix format
only as required (48 kHz; keep pitch and speed unchanged). Use Hindi-aware
multilingual Whisper alignment (`language=hi`) or forced alignment against the
exact accepted script. Do not use an English-only Whisper model or ASCII-only
word normalization. For Devanagari captions, bundle and register Noto Sans
Devanagari under its OFL license; Roman Hindi can use the existing Latin font.

Render a 1080x1920 H.264/AAC vertical video with synced visuals, music and SFX.
Run the existing FFmpeg/Remotion render and visual/audio QC. Do not overwrite
any existing episode MP4, especially `ep04_troxler_fading.mp4`; write a new
versioned output if a render already exists.

Create exactly these files in `episodes/<EPISODE_ID>/package/`:

- `<EPISODE_ID>.mp4`
- `<EPISODE_ID>_cover.jpg`
- `<EPISODE_ID>.publish.json`
- `timeline.json`
- `narration_provenance.json`
- `asset_manifest.json`
- `curio_clearance.json`
- `master.m4a`
- `render_report.json`

`render_report.json` must use schema `curiopuff.arena-render/1`, declare the
episode ID, `status: PASS`, the exact input WAV SHA-256 as
`input_audio_sha256`, and the final MP4 SHA-256 as `output_video_sha256`. Also
record the render command and renderer version. Do not claim Curio fact-review
or approval; those remain separate human steps.

After every artifact is complete and closed, run this one package command:

    python3 scripts/package_arena_return.py <EPISODE_ID> --package-dir episodes/<EPISODE_ID>/package

It independently probes the MP4 and writes `return_manifest.json` last. Do not
edit files after this command. Upload the nine artifacts first to the separate
`02_Episode_Renders` Drive folder, then upload `return_manifest.json` last.
Do not upload to or alter the narration input folder.

Before rendering, report the input Drive filenames, audio hash, planned output
names, and any missing render dependencies. Stop if the audio/provenance do not
match or if the existing render would be overwritten. Do not modify renderer
source code, Curio manifests, or any episode video already in Drive.
```

Arena session access is not exposed to this local CLI, so this handoff remains a
prompted step. Once Arena can retrieve the WAV, its package must still conform
to [`ARENA-HANDOFF.md`](ARENA-HANDOFF.md); Curio's inbound Drive reader remains
read-only.
