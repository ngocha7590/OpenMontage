# Publish Director — Talking Head Pipeline

## When to Use

You have a render report with the final video. Your job is to prepare metadata, thumbnails, and an export package for publishing.

## Prerequisites

| Layer | Resource | Purpose |
|-------|----------|---------|
| Schema | `schemas/artifacts/publish_log.schema.json` | Artifact validation |
| Prior artifacts | Render report, Brief | Video file and context |

## Process

### Step 1: Generate Metadata

Create platform-specific metadata:
- **Title**: Based on the brief's title and hook
- **Description**: Summary of the content with relevant keywords
- **Tags**: Derived from brief's key_points
- **Chapters**: From script section timestamps

### Step 2: Thumbnail

Make a real thumbnail image as described in "Thumbnail And YouTube Export" below.

### Step 3: Package Export

Create the export directory:
- Video file
- Metadata JSON
- Description text file
- Chapter markers
- Thumbnail image (`thumbnails/thumbnail.png`) and `concept.json`

### Step 4: Build Publish Log

Document the publish event with platform, status (draft), and export path.

### Step 5: Self-Evaluate

| Criterion | Question |
|-----------|----------|
| **Metadata quality** | Is the title compelling and description informative? |
| **Completeness** | Is the export package complete? |

### Step 6: Submit

Validate the publish_log against the schema and persist via checkpoint.

---

## Thumbnail And YouTube Export

Before packaging, make one **real thumbnail image** (required; a concept alone is not enough). Read and follow `skills/creative/thumbnail-design.md`: background choice, the `thumbnail_compose` call, the `Brand:` block of the run prompt (logo position, `cover_ai_watermark`) and the small-size self-check. Aspect follows the delivered video: 9:16 (1080x1920) when the render is vertical, 16:9 (1280x720) otherwise. Pass the image as `thumbnail_path` and the concept (`background_source`, `prompt`, `headline`, `warnings`) as `thumbnail_concept` to `export_bundle`, with `category_id` (default `"27"`) and `default_language`, so `metadata/youtube.json` points at the image.

For this pipeline: real frame of the speaker from the footage before captions (face large, eyes open, clear expression); face/emotion layout with the headline on the other side.

## Gate Reminder (Binding)

This stage gates on human approval (`human_approval_default: true`). After review passes:
checkpoint with `status="awaiting_human"`, present the summary (the Backlot board renders
the artifact), and **END YOUR TURN**. Do not start the next stage in the same response.
Approval is per-gate — an earlier "go ahead" does not cover this gate.
