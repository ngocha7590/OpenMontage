# Compose Director — Audio Story Pipeline

## Render

```
audio_story_compose(narration_parts=[…], cuts=<edit_decisions.cuts with focus_x>, fixed_text=[…],
                    music_path=<or omit>, output_path="projects/<id>/renders/final.mp4")
```

The tool refuses cuts that do not match the narration length. Plan again instead of trimming by hand. It writes `<output>.story.json` with every cut and the real narration timing.

## Checks Before `final_review`

1. `ffprobe`: 1080x1920, 30 fps, audio present, length equals the plan within 0.2 s.
2. Contact sheet, one frame about every 3 s: on-screen line readable on light and dark shots, no foreign text, no face as subject, no black frame, no neighbouring shots from the same clip.
3. Loudness near -14 LUFS, true peak ≤ -1 dBTP, no silence longer than 1.2 s.
4. Transcribe the render when a transcriber is available and compare it with the script. If none is available, say that the words were not machine-checked.
5. With music: every word is still clear at low phone volume.

Say which checks ran and which did not. Produce `render_report` and `final_review` (`render_runtime_used: "ffmpeg"`).
