# Compose Director — Audio Story Pipeline

## Render

```
audio_story_compose(narration_parts=[…], cuts=<edit_decisions.cuts with focus_x>, fixed_text=[…],
                    music_path=<or omit>, output_path="projects/<id>/renders/final.mp4")
```

The tool refuses cuts that do not match the narration length. Plan again instead of trimming by hand. It writes `<output>.story.json` with every cut and the real narration timing.

## Output

Produce `render_report` (path, 1080x1920, 30 fps, real duration). Quality checks and `final_review` belong to the `audit` stage; do not present the render to the user before it.
