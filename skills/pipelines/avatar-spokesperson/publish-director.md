# Publish Director - Avatar Spokesperson Pipeline

## When To Use

Package the finished spokesperson outputs for delivery. This stage should make it obvious which file is the hero cut, which are derivatives, and what message or audience each version serves.

## Process

### 1. Label Deliverables Clearly

Distinguish:

- hero cut,
- vertical cutdown,
- square cutdown,
- language variants,
- watermark or review versions.

### 2. Keep Metadata Message-Led

Recommended metadata keys:

- `audience_segment`
- `cta_copy`
- `offer_name`
- `locale`
- `thumbnail_concept`

### 3. Package Review Notes

If the avatar path has limitations such as visible lip-sync risk, retain that note in the package instead of hiding it.

### 4. Quality Gate

- exports are clearly named,
- metadata matches the intended message,
- poster frame or thumbnail concept features the presenter cleanly,
- review notes stay attached to the package.

## Thumbnail And YouTube Export

Before packaging, make one **real thumbnail image** (required; a concept alone is not enough). Read and follow `skills/creative/thumbnail-design.md`: background choice, the `thumbnail_compose` call, the `Brand:` block of the run prompt (logo position, `cover_ai_watermark`) and the small-size self-check. Aspect follows the delivered video: 9:16 (1080x1920) when the render is vertical, 16:9 (1280x720) otherwise. Pass the image as `thumbnail_path` and the concept (`background_source`, `prompt`, `headline`, `warnings`) as `thumbnail_concept` to `export_bundle`, with `category_id` (default `"27"`) and `default_language`, so `metadata/youtube.json` points at the image.

For this pipeline: real frame of the presenter from the render before captions (face large and clear, eyes open); no likeness changes, no AI-generated presenter. Use the face/emotion layout.

## Common Pitfalls

- Mixing hero and derivative exports without clear naming.
- Reusing generic metadata that ignores the spokesperson offer.
- Dropping risk notes that matter for downstream publishing teams.

---

## Gate Reminder (Binding)

This stage gates on human approval (`human_approval_default: true`). After review passes:
checkpoint with `status="awaiting_human"`, present the summary (the Backlot board renders
the artifact), and **END YOUR TURN**. Do not start the next stage in the same response.
Approval is per-gate — an earlier "go ahead" does not cover this gate.
