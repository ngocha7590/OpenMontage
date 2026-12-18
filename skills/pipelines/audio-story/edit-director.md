# Edit Director — Audio Story Pipeline

## Goal

`edit_decisions` whose cuts cover the narration exactly.

## Steps

1. Order the clips. Open on the most appetising vertical or 1080p shot. Keep clips of the same recipe or place together, so it feels like one session and not a random reel.
2. Plan:

```
audio_story_compose(narration_parts=[…], clips=[{path, focus_x}, …], plan_only=true, seed=<part number>)
```

3. Read the result: `total_duration_seconds`, the real start and end of every narration part, and `cuts`.
4. Copy `cuts` into `edit_decisions.cuts` (`id`, `source`, `in_seconds`, `out_seconds`; keep `focus_x` values in `metadata.focus_x` by clip). Put narration timing in `audio.narration.segments`. Set `render_runtime: "ffmpeg"` and `renderer_family: "documentary-montage"`.

## Settings

| Setting | Default | Change when |
|---|---|---|
| `segment_min` / `segment_max` | 3 / 5 s | 6 / 12 s for episodes over 10 minutes or very calm stories |
| `pause_seconds` | 0.35 | 0.5-0.7 for slow, sad stories |
| `music_below_voice` | 16 LU | 20-24 if any word is hard to hear on a phone; 12-14 only for instrumental-only passages |
| `fixed_text` | from the brief | two lines at most |
| `text_y` | 0.2 | the subject sits at the top of most shots |

Cuts do not need to land on sentence ends. The footage is a separate layer, and a cut on every pause makes the rhythm mechanical.
