# Edit Director — Cat TV Pipeline

## Goal

`edit_decisions` whose cuts cover the loop exactly.

## Steps

1. Plan:

```
cat_tv_compose(clips=[{path}, …], loop_seconds=<brief.loop_minutes*60>, total_seconds=<brief.total_minutes*60>, plan_only=true, seed=<number>)
```

2. Read the result: `loop_seconds`, `repeat`, `distinct_clips`, `cuts`. Every approved clip should appear before any appears twice.
3. Copy `cuts` into `edit_decisions.cuts` (`id`, `source`, `in_seconds`, `out_seconds`). Set `render_runtime: "ffmpeg"`, `renderer_family: "documentary-montage"`, and put `loop_seconds`, `repeat`, `seed` in `metadata`.

Change `seed` for a different order. Use the same cuts in the compose stage; do not trim by hand.
