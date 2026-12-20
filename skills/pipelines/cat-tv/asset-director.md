# Asset Director — Cat TV Pipeline

## 1. Clips

```
cat_tv_clipgen(shots=[{id, subject, seed}, …], output_dir="projects/<id>/assets/video/raw")
```

- The server makes one clip at a time (about 20 s). Send batches of 20-40 shots, not all at once, so a failure costs little. `skip_existing` makes a repeat safe.
- Set `CATTV_GEN_URL` to the GPU server. If the tool reports it unavailable, stop and tell the user; do not switch model or provider silently.
- The model is shared with other services on the machine. A CUDA out-of-memory error means another service holds the GPU: wait and retry once, then report.
- Every clip has a sidecar `<id>.json` (prompt, seed, model). Keep it.

## 2. Filter

1. `cat_tv_audit(mode="clips", clips=[…])`: drops clips that are still or dead in the first two seconds.
2. Open a contact sheet of the survivors and look at every clip: reject deformed bodies, extra limbs, two tails, animals that vanish or dissolve before the end, tiny animals, text.
3. Keep the file list in `assets/video/approved/`.
4. Count. Approved clips must cover the loop: ≥ loop length ÷ 5 s. If not, write more shots (change the prompts of the failures, do not just reroll the seed) and go back to step 1.

Record the measured pass rate in `asset_manifest.metadata`.

## 3. Sound Bed

Bird song, wind, leaves. No music, no voice, no dog barks. At least 15 s; the renderer loops it with a cross-fade. `freesound_music` or `pixabay_music`; the licence must allow reuse in monetised videos. If the licence is unclear, take another track.

## 4. Manifest

Register each approved clip (`type: video`, `subtype: generated`) with `license`, `generator` (`cat_tv_clipgen`), `model`, `prompt`, `seed`. Register the sound bed (`type: audio`) with `license` and `original_url`.

---

## Gate Reminder (Binding)

This stage gates on human approval (`human_approval_default: true`). After review passes: checkpoint with `status="awaiting_human"`, present the summary, and **END YOUR TURN**. Approval is per gate; an earlier "go ahead" does not cover this one.
