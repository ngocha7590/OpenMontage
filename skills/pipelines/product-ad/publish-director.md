# Publish Director — Product Ad Pipeline

Follow `skills/pipelines/cinematic/publish-director.md` with these additions:

- Poster frame: the packshot or the approved hero storyboard frame.
- Record in `publish_log` which image and video providers made the frames and clips, with their licence notes (e.g. gateway muse: "no clear licence for commercial use"), so the owner can judge commercial use.
- Title and description use only claims from the brief.

---

## Thumbnail And YouTube Export

Before packaging, make one **real thumbnail image** (required; a concept alone is not enough). Read and follow `skills/creative/thumbnail-design.md`: background choice, the `thumbnail_compose` call, the `Brand:` block of the run prompt (logo position, `cover_ai_watermark`) and the small-size self-check. Aspect follows the delivered video: 9:16 (1080x1920) when the render is vertical, 16:9 (1280x720) otherwise. Pass the image as `thumbnail_path` and the concept (`background_source`, `prompt`, `headline`, `warnings`) as `thumbnail_concept` to `export_bundle`, with `category_id` (default `"27"`) and `default_language`, so `metadata/youtube.json` points at the image.

For this pipeline: the packshot or the approved hero frame; an AI background only from approved product references. Use only claims from the brief in the headline.

## Gate Reminder (Binding)

This stage gates on human approval (`human_approval_default: true`). Checkpoint with `status="awaiting_human"`, present the export, and **END YOUR TURN**.
