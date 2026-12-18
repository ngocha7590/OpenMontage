# Audit Director — Audio Story Pipeline

## Goal

Know that the finished file is right before the user sees it: the words, the sound, the picture and the licences. The output is `final_review`.

## 1. Run

```
audio_story_audit(mode="final", video_path="projects/<id>/renders/final.mp4",
                  sections=[{id, text, audio}, …],      # same parts, same order as the render
                  asset_manifest=<artifact>, brief=<artifact>,
                  output_path="projects/<id>/artifacts/audit_final.json")
```

`text` is what was voiced. If two paragraphs were voiced as one file, pass them as one section.

## 2. Act On The Result

| Check | Meaning | Fix at |
|---|---|---|
| `repeated_phrase`, `word_count` | voice said a phrase twice, or dropped or added words | assets: redo that section |
| `pace`, `short_lines` | worth listening to; not a fault by itself | listen, redo only if wrong |
| `length`, `format`, `colour` | render does not match the plan or is unsafe to play | compose: render again |
| `loudness`, `true_peak` | outside -14 ±1 LUFS, or above -1 dBTP | compose: `loudness`, `music_below_voice` |
| `silence`, `black_frames`, `frozen_picture` | gap or dead picture at the given second | edit: replace that clip or pause |
| `neighbour_shots`, `reused_footage` | viewers will notice repeats | assets: more clips, then plan again |
| `licences`, `story_rights` | missing source, or the right to the story is not confirmed | assets / ask the owner |

After any fix, render and audit again. Two rounds at most; then present what is left and let the user decide.

## 3. Look

Open `<video>.contact.jpg` and go through `needs_eyes`. The tool cannot see foreign text, faces or a bad crop.

## 4. Report Honestly

- `incomplete` means a check did not run, usually because no speech-to-text engine is installed. Say which one and what would enable it. Do not call the episode checked.
- The tool returns a draft `final_review` with status `revise`. Set `pass` only when no check failed and the contact sheet was looked at. Remove the `needs eyes` lines you have settled and keep the warnings.
- Tell the user in plain words what was measured, what was looked at, and that nobody has listened to it unless somebody did.
