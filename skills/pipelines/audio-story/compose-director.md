# Compose Director — Audio Story Pipeline

## Runtime Routing

Check `edit_decisions.render_runtime` first. `ffmpeg` → render with `audio_story_compose` as below. Anything else (`remotion`, `hyperframes`) means the user chose animated captions or graphics: this tool cannot draw them, so stop, say so and take the decision back to the `idea` stage. Never rewrite `render_runtime` to make the render pass; log a change as a `render_runtime_selection` decision.

## Render

```
audio_story_compose(narration_parts=[…], cuts=<edit_decisions.cuts with focus_x>, fixed_text=[…],
                    music_path=<or omit>, output_path="projects/<id>/renders/final.mp4")
```

The tool refuses cuts that do not match the narration length. Plan again instead of trimming by hand. It writes `<output>.story.json` with every cut and the real narration timing.

## Full Story for YouTube (16:9)

When every episode is finished and the user asks for one long video:

- Use the full script, not the episode scripts: episode hooks, calls to another channel and "see you in the next part" lines do not belong here. Reuse the audited episode recordings paragraph by paragraph and voice only what is missing (usually the intro and the outro).
- `aspect="16:9"`, landscape clips only, `segment_min=6`, `segment_max=9`. An hour needs about 50 minutes of distinct footage; plan first and check how much repeats.
- `cards=[{path, before_part, pause}]` shows the approved 16:9 cover for five seconds where each chapter starts. `before_part` is the index of the chapter's first narration part.
- On-screen line: the channel name only, small, in a corner (`text_size=38`, `text_align="left"`, `text_y=0.045`).
- Chapter times for the description come from the still cuts in `<output>.story.json`, never from an estimate. The first chapter is 00:00.

## Output

Produce `render_report` (path, 1080x1920 or 1920x1080, 30 fps, real duration). Quality checks and `final_review` belong to the `audit` stage; do not present the render to the user before it.
