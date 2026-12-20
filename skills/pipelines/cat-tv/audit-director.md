# Audit Director — Cat TV Pipeline

## Run

```
cat_tv_audit(mode="final", video_path="…/renders/final.mp4", loop_path="…/renders/loop.mp4",
             expected_seconds=<total>, story_json="…/renders/final.mp4.cattv.json",
             asset_manifest=<artifact>, output_path="projects/<id>/artifacts/audit_final.json")
```

## Act On The Result

| Check | Meaning | Fix at |
|---|---|---|
| `format`, `length` | not 1920x1080 at 60 fps, or off target by more than 5 % | compose: render again |
| `loudness`, `true_peak` | outside -16 ±2 LUFS, or above -1 dBTP | compose: `loudness` |
| `black_frames`, `frozen_picture` | dead picture at the given second | assets: replace that clip, plan again |
| `repeats_in_loop` | the same clips come back too soon | assets: more clips |
| `clip_motion` | a clip in the cut list is nearly still | assets: remove it, plan again |
| `licences` | missing licence or no sound bed in the manifest | assets |

After any fix, render and audit again. Two rounds at most; then present what is left.

## Look

Open the contact sheet and go through `needs_eyes`. The tool cannot see a deformed animal, one that vanishes, or the wrong species. Watch the seam where `loop.mp4` ends and begins again, with sound.

## Report Honestly

- `incomplete` means a check did not run. Say which and why.
- The tool cannot judge anatomy or species. Say what was measured, what was looked at, and that nobody has watched a cat watch it.
