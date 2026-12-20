# Idea Director — Cat TV Pipeline

## Goal

A `brief` plus a **one-minute sample** the user can watch and listen to before about 200 clips are generated.

## 1. Choices To Put In The Brief

| Choice | Guidance |
|---|---|
| Species | Pick from what the model draws well at close range: eastern gray squirrel, American red squirrel, chipmunk, nuthatch, blue jay-like bird. Skip tiny or distant birds. |
| Scene | One place per video: autumn garden, snowy pine branch, wooden fence, bird feeder. Scenery changes slowly; only animals move fast. |
| Sound bed | Bird song and light wind or leaves. No music, no voice. Must be at least 15 s so it can loop. |
| Length | One loop of 10-20 min (`loop_minutes`, default 15) repeated to `total_minutes` (default and maximum 60). |
| Output | 1920x1080, 60 fps. Nothing else. |

`brief.metadata` holds: `species`, `scene`, `loop_minutes`, `total_minutes`, `sound_plan`, `sample_path`. For the required brief fields use: `hook` = "an animal is moving in the first frame", `tone` = "calm, natural", `target_platform` = "youtube", `target_duration_seconds` = total length.

### Runtime (say it, do not pick it silently)

`render_runtime` is `ffmpeg`. Tell the user why when presenting the brief and record a `render_runtime_selection` decision in `decision_log` with Remotion and hyperframes as rejected options.

## 2. The Sample

1. Write 10-12 shots following `script-director.md` (mix of species, all close).
2. Generate them with `cat_tv_clipgen` (`output_dir=projects/<id>/assets/video/sample`). The server makes one clip at a time, about 20 s each.
3. Run `cat_tv_audit(mode="clips")` and drop failures. Look at the contact sheet; drop deformed, tiny or vanishing animals. If fewer than 8 remain, change the prompts and generate again, once.
4. Find the sound bed (`freesound_music` / `pixabay_music`), record licence and URL.
5. Render the sample with `cat_tv_compose` with `sample=true`, `loop_seconds=60`, `total_seconds=60`, `output_path=renders/sample.mp4` (`sample` lifts the 10-minute floor; use it for the sample only).
6. Present it with the pass rate you measured, how many clips and how many hours the full loop needs, and anything missing.

---

## Gate Reminder (Binding)

This stage gates on human approval (`human_approval_default: true`). After review passes: checkpoint with `status="awaiting_human"`, present the summary, and **END YOUR TURN**. Approval is per gate; an earlier "go ahead" does not cover this one.
