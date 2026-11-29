# Publish Director - Hybrid Pipeline

## When To Use

Package the hybrid outputs so the hero cut and its derivatives stay organized and the source/support mix remains clear.

## Prerequisites

| Layer | Resource | Purpose |
|-------|----------|---------|
| Schema | `schemas/artifacts/publish_log.schema.json` | Artifact validation |
| Prior artifacts | `state.artifacts["compose"]["render_report"]`, `state.artifacts["idea"]["brief"]`, `state.artifacts["script"]["script"]` | Final outputs and hybrid framing |
| Playbook | Active style playbook | Tone consistency |

## Process

### 1. Distinguish Master And Variants

Group outputs as:

- master cut,
- short-form derivatives,
- format variants,
- chaptered or contextual variants.

### 2. Preserve Source Truth In Packaging

If the project uses interview footage, screen recording, or product footage as its anchor, the metadata should reflect that instead of packaging it like a pure generated piece.

### 3. Store Cross-Output Notes

Recommended metadata keys:

- `master_output`
- `derivative_outputs`
- `source_mix_notes`
- `platform_copy_map`

### 4. Quality Gate

- master and variants are clearly labeled,
- metadata matches the true source mix,
- export folders are organized by purpose,
- the package is ready to use without manual cleanup.

## Thumbnail And YouTube Export

Before packaging, make one **real thumbnail image** (required; a concept alone is not enough). Read and follow `skills/creative/thumbnail-design.md`: background choice, the `thumbnail_compose` call, the `Brand:` block of the run prompt (logo position, `cover_ai_watermark`) and the small-size self-check. Aspect follows the delivered video: 9:16 (1080x1920) when the render is vertical, 16:9 (1280x720) otherwise. Pass the image as `thumbnail_path` and the concept (`background_source`, `prompt`, `headline`, `warnings`) as `thumbnail_concept` to `export_bundle`, with `category_id` (default `"27"`) and `default_language`, so `metadata/youtube.json` points at the image.

For this pipeline: real frame when the video is built on real footage; otherwise an AI background from `gateway_muse_image` with 1-2 frames as `image_paths`.

## Common Pitfalls

- Hiding which output is the hero cut.
- Packaging a source-led project like a generic generated asset.
- Losing platform-specific copy and labeling across variants.

---

## Gate Reminder (Binding)

This stage gates on human approval (`human_approval_default: true`). After review passes:
checkpoint with `status="awaiting_human"`, present the summary (the Backlot board renders
the artifact), and **END YOUR TURN**. Do not start the next stage in the same response.
Approval is per-gate — an earlier "go ahead" does not cover this gate.
