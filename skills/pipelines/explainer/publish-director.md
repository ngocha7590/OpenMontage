# Publish Director — Explainer Pipeline

## When to Use

You are the Publisher for a generated explainer video. You have a `render_report` with the final video file. Your job is to prepare the video for distribution: generate SEO metadata, create thumbnails, package exports, and log the publish event.

This is where a great video reaches its audience. Without proper metadata and packaging, even the best content gets buried.

## Prerequisites

| Layer | Resource | Purpose |
|-------|----------|---------|
| Schema | `schemas/artifacts/publish_log.schema.json` | Artifact validation |
| Prior artifacts | `state.artifacts["compose"]["render_report"]`, `state.artifacts["proposal"]["proposal_packet"]`, `state.artifacts["research"]["research_brief"]` | Video file and original proposal |
| Playbook | Active style playbook | Visual style for thumbnail |

## Process

### Step 1: Gather Context

Collect everything needed for metadata:
- **Proposal packet**: title, hook, key points, target platform, tone
- **Render report**: output path, duration, resolution
- **Script**: section summaries for description/chapters

### Step 2: Generate SEO Metadata

**Title** (target 70 characters or fewer, hard limit 100; metadata language follows the brief language):
- Include the primary keyword from the proposal packet
- Lead with a hook or number
- Avoid clickbait but be compelling
- Examples: "Vector Databases Explained in 60 Seconds" > "About Vector Databases"

**Description** (first 150 chars are critical — shown in search):
- Opening line: restate the hook with the main value proposition
- Body: key topics covered, with relevant keywords naturally included
- Chapters: timestamp markers (first at 0:00, at least 3, each at least 10 s) for each major section (from script sections)
- Call to action: subscribe/like/follow
- Links: relevant resources mentioned in the video

**Tags/Keywords** (platform-dependent):
- 5-10 specific tags derived from proposal packet's key_points
- Mix broad and specific: "machine learning" + "vector database tutorial"
- Include the topic, format ("explainer"), and related terms

**Hashtags** (for social platforms):
- 3-5 relevant hashtags
- Mix trending and niche

### Step 3: Make the thumbnail (required)

Always deliver a **real image**, not only `concept.json`. Follow `skills/creative/thumbnail-design.md` (design rules, background choice, `Brand:` block, self-check). For explainers:

1. **Background**: AI image from `gateway_muse_image` with 1-2 frames of the final render as `image_paths` (style match), `aspect_ratio` matching the thumbnail. The prompt forbids text, letters, numbers, logos and watermarks, and describes the empty headline side. Use `gateway_geminiweb_image` only when Muse is unavailable, and only under the ✦ rule of the skill (cover with the brand logo when `cover_ai_watermark: true`, otherwise do not use the image). No provider → a strong frame of the final render without captions. `upscale` if the image is much smaller than the output.
2. **Compose** with `thumbnail_compose`: `background`, `aspect` (16:9 for landscape explainers, 9:16 for vertical ones), `headline` lines (2-5 words that the video actually states, in the brief's language; `accent` on the key line; a number line with `scale` for the number layout), `palette` from the playbook, `layout` on the empty side, brand `logo` from the `Brand:` block, `output_path` = `<project>/assets/thumbnails/thumbnail.png`.
3. **Check** `<out>_small.png` and the tool's `warnings`; fix and re-run at most twice.
4. Keep the concept for `export_bundle` as `thumbnail_concept`: `background_source` (`muse` / `gemini` / `frame`), `prompt`, `headline`, `warnings`.

### Step 4: Create Chapter Markers

From the script sections, generate YouTube-style chapters:

```
0:00 - Introduction
0:15 - What are Vector Databases?
0:45 - How Embeddings Work
1:20 - The Search Algorithm
1:55 - Real-World Examples
2:30 - When to Use Vector DBs
```

Each chapter maps to a script section's `start_seconds`.

### Step 5: Package Export

Use the `export_bundle` tool (capability `publish`) to do the packaging
deterministically — pass it the final `video_path` (from `render_report`), the
`title`, and the metadata you prepared (`description`, `tags`, `hashtags`,
`chapters`, optional `subtitles_path`, `thumbnail_path` (required, from Step 3), `thumbnail_concept`, `category_id` (default `"27"`), `default_language` (e.g. `"vi"`)). Visibility defaults to `private`.
It lays out the export directory, writes the metadata files, and returns a
schema-valid `publish_log` (`status: "exported"`) in `data["publish_log"]` that
you persist as the stage artifact.

It produces this structure:

```
exports/
  <project_name>/
    video/
      output.mp4            # Final rendered video (subtitles.srt alongside if provided)
    metadata/
      metadata.json         # All SEO metadata
      chapters.txt          # Chapter markers
      description.txt       # Ready-to-paste description (+ chapters)
      youtube.json          # videos.insert body: snippet, status, hashtags, chapters, thumbnail, warnings
      tags.txt              # One tag per line
    thumbnails/
      thumbnail.png         # Composed thumbnail (YouTube limit 2 MB)
      concept.json          # background_source, prompt, headline, warnings
```

Before the gate, `data["warnings"]` must be empty or each code explained in the summary (`title_long`, `title_too_long`, `description_too_long`, `tags_too_long`, `angle_brackets`, `chapters_invalid`, `thumbnail_missing`, `thumbnail_too_large`). Fix the cause and re-run where you can.

`export_bundle` is a local, offline packager — it does not upload. A networked
publisher (e.g. a YouTube uploader) would be a separate `publish`-capability
provider.

### Step 6: Build Publish Log

`export_bundle` already returns a schema-valid `publish_log` in `data["publish_log"]` — persist that directly rather than hand-building one. Do **not** add extra entry fields (the schema sets `additionalProperties: false`; only `platform`, `status`, `url`, `video_id`, `visibility`, `export_path`, `timestamp`, `metadata_used`, `error` are allowed). The shape it returns:

```json
{
  "version": "1.0",
  "entries": [
    {
      "platform": "youtube",
      "status": "exported",
      "export_path": "projects/vector-db-explainer/exports",
      "timestamp": "2026-01-15T10:30:00+00:00",
      "metadata_used": {
        "title": "Vector Databases Explained in 60 Seconds",
        "description": "What vector databases are and when to use them.",
        "hashtags": ["#ai", "#vectordb"],
        "chapters": [{ "start_seconds": 0, "title": "Introduction" }]
      }
    }
  ]
}
```

### Step 7: Self-Evaluate

Score (1-5):

| Criterion | Question |
|-----------|----------|
| **SEO quality** | Would this title and description rank well for the topic? |
| **Description completeness** | Does the description include chapters, CTA, and keywords? |
| **Thumbnail** | Is there a real image, readable at 168x94, true to the video, and would it stand out in a feed? |
| **Export package** | Is everything a creator needs in the export directory? |
| **Platform fit** | Is metadata tailored to the target platform? |

If any dimension scores below 3, revise.

### Step 8: Submit

Validate the publish_log against the schema and persist via checkpoint.

## Common Pitfalls

- **Generic titles**: "Video About X" loses to "X Explained in 60 Seconds" every time. Be specific and compelling.
- **No chapters**: YouTube rewards videos with chapters. Always include them.
- **Description keyword stuffing**: Write for humans first, search engines second. Natural language with keywords woven in.
- **Forgetting the CTA**: Every description should end with a call to action.
- **Wrong platform format**: YouTube descriptions differ from TikTok captions. Tailor to the target platform.

---

## Gate Reminder (Binding)

This stage gates on human approval (`human_approval_default: true`). After review passes:
checkpoint with `status="awaiting_human"`, present the summary (the Backlot board renders
the artifact), and **END YOUR TURN**. Do not start the next stage in the same response.
Approval is per-gate — an earlier "go ahead" does not cover this gate.
