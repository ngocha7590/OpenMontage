# Compose Director — Cat TV Pipeline

## Runtime Routing

Check `edit_decisions.render_runtime` first. `ffmpeg` → render with `cat_tv_compose`. Anything else (`remotion`, `hyperframes`) means the user chose graphics or text; this tool cannot draw them, so stop and take the decision back to the `idea` stage. Never rewrite `render_runtime` to make the render pass.

## Render

```
cat_tv_compose(cuts=<edit_decisions.cuts>, sound_path=<sound bed>, loop_seconds=…, total_seconds=…,
               output_path="projects/<id>/renders/final.mp4", interpolation="blend")
```

- Writes `renders/loop.mp4` (one loop), `renders/final.mp4` (loop repeated by stream copy) and `final.mp4.cattv.json`.
- `interpolation`: `blend` (default; a 15-minute loop takes about 5 minutes) brings 24 fps clips to 60 fps and can ghost on fast motion. `mci` is motion-compensated and about 6 times slower. Use `mci` only if the contact sheet shows ghosting that matters, and say that you did.
- The tool refuses cuts that do not match `loop_seconds`; plan again instead of trimming.

## Output

`render_report`: path, 1920x1080, 60 fps, real duration. Quality checks and `final_review` belong to the `audit` stage; do not show the render to the user before it.
