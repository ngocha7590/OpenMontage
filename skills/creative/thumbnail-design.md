# Thumbnail Design

## When to Use

Every publish stage that delivers a video makes one real thumbnail image with
`thumbnail_compose` (`tools/graphics/thumbnail_compose.py`). A thumbnail
concept on its own (`concept.json` only) is not enough.

This skill holds the shared rules. Each pipeline's `publish-director.md` adds
only what is specific to it (which frame, which background source, which
output to attach the thumbnail to).

Lessons behind these rules come from rebuilding three real thumbnails
(2026-11-28): Shorts given a 16:9 thumbnail, letterbox bars and the source
channel's logo left in the frame, burned-in captions in the background, and an
explainer that shipped only `concept.json`.

## Design Rules

- **True to the video.** The headline states something the video actually
  says or shows. No invented claims, numbers or reactions.
- **5-7 words maximum** in the headline (the tool warns above 7). 2-4 words is
  usually best. Write it in the brief's language with correct diacritics.
- **Three elements maximum:** the main image, the text, and one supporting
  detail (a kicker label, a glow, a number). More than that is clutter at
  168x94.
- **One idea per thumbnail.** It must read in under 3 seconds.
- **Pick one of five layouts:**

| Pattern | Use when | How with `thumbnail_compose` |
|---|---|---|
| Curiosity gap | the video answers a question | headline ending in `?` or `...`, accent on the open part |
| Number | a striking figure carries the story | the number as its own line with `scale` 1.6-2.2, units kept with `uppercase: false` |
| Face / emotion | a person's reaction is the hook | real frame with the face large on one side, `layout` on the other side |
| Before / after | the video shows a change | a frame that already shows both states (split frame), 2-3 word headline |
| Versus | the video compares two things | a frame or AI background with both sides, headline `A VS B` with the `VS` line accented |

## Choosing the Background

### Real frame

Use for videos cut from films, trailers, interviews, vlogs, or anything with
real people.

- Extract from the **source** or from a **reframed render without burned-in
  captions**. Never from a final render with captions or hook titles burned in.
  ```bash
  ffmpeg -ss <t> -i inputs/<source>.mp4 -frames:v 1 frame.png
  ```
- Choose a sharp, well-lit frame: face or key action clear, not mid-blink,
  mid-transition or motion-blurred.
- **Cut letterbox bars and source-channel logos.** Detect bars with
  `ffmpeg -ss <t> -t 5 -i src.mp4 -vf cropdetect=24:2:0 -f null -` and pass the
  kept region as `background_crop` (relative `x, y, w, h`). Make sure no
  channel logo or watermark of the source remains inside the crop; use
  `focus` to keep the subject in frame and the logo out.
- A 16:9 source turned into a 9:16 thumbnail is cropped hard; the tool reports
  `background_upscaled` (expected for Shorts from 16:9 sources). Pick a frame
  where the subject is centred and large so the crop stays sharp.

### AI background

Use for explainers, science, abstract topics, and illustrated styles.

- Call `gateway_muse_image` first. Pass 1-2 frames of the video as
  `image_paths` so the style matches the video.
- The prompt must **forbid text, letters, numbers, logos and watermarks**, and
  leave empty space where the headline goes. Example ending:
  > "Keep the left half darker and empty for a headline to be added later.
  > Absolutely no text, no letters, no numbers, no logos, no watermark anywhere
  > in the image."
- Use `aspect_ratio` matching the thumbnail (`16:9` or `9:16`).
- Use `gateway_geminiweb_image` **only if Muse is unavailable**. Gemini web
  images carry a visible ✦ mark in the bottom-right corner:
  - `Brand.cover_ai_watermark: true` **and** a brand logo exists → call
    `thumbnail_compose` with `cover_watermark: {enabled: true}`; the logo plate
    covers the ✦ (default box measured on real 1376x768 outputs).
  - otherwise → **do not use that image**. Never crop, blur, inpaint or erase
    the mark. Fall back to a real frame.
- If no image provider is available, use a real frame (above) and say so in
  `concept.json`.
- Inspect the AI image before composing: no stray text, no logos, subject not
  in the bottom-right corner.

## Brand

The run prompt may contain a block like this (written by Studio):

```
Brand:
- name: <name>
- logo: inputs/brand/logo.png (place at <top-left|top-right|bottom-left|bottom-right>)
- cover_ai_watermark: true|false
```

- If there is a `logo:` line, pass `logo: {path: "<project>/inputs/brand/logo.png",
  position: <place at>}`. Paths are relative to the project directory.
- `cover_ai_watermark` only matters for Gemini web backgrounds (see above).
- The brand **name never goes into the headline**. It may appear only as the
  `kicker` when the chosen layout uses a small label.
- No `Brand:` block → no logo, no watermark cover, otherwise unchanged.
- A logo in `top-right` or `bottom-right` on 16:9 is partly hidden by YouTube
  overlays; the tool warns, keep the user's choice anyway.

## Composing

```python
thumbnail_compose.execute({
    "background": "<frame or AI image>",
    "aspect": "9:16",                      # 16:9 for landscape videos
    "headline": [{"text": "Đời bị"}, {"text": "đánh cắp?", "accent": True}],
    "kicker": "",                          # optional small label
    "layout": "bottom",                    # left | right | bottom | center
    "palette": {"text": "#FFFFFF", "accent": "#FFC21A", "glow": None, "scrim": "#000000"},
    "logo": {"path": "<project>/inputs/brand/logo.png", "position": "top-left"},
    "cover_watermark": {"enabled": False},
    "background_crop": {"x": 0, "y": 0.12, "w": 1, "h": 0.76},   # e.g. cut letterbox
    "focus": {"x": 0.5, "y": 0.45},
    "output_path": "<project>/assets/thumbnails/thumbnail.png",
})
```

- **Aspect follows the video:** 9:16 (1080x1920) for Shorts, Reels, TikTok
  and any vertical clip; 16:9 (1280x720) for landscape videos.
- **Layout** goes on the empty side, opposite the subject. On 9:16, `bottom`
  is usually right (subject in the upper half).
- **Palette** from the playbook; accent a strong colour that is not YouTube
  red. Add `glow` for neon/illustrated styles.
- The tool draws text in Be Vietnam Pro 900 (Google Fonts; bundled ExtraBold
  when offline), uppercase with line-height 1.3, stroke and shadow. It keeps
  text out of the YouTube overlay zones (bottom-right duration badge, bottom
  progress bar, top-right hover icons) and, on 9:16, inside 15-85 % height.
- Text is **always** drawn by the tool. Never ask an image model for text.

## Output

1. Write the image to `<project>/assets/thumbnails/thumbnail.png` (the tool
   falls back to `.jpg` above 2 MB) and pass that path as `thumbnail_path` to
   `export_bundle`. It copies it to `<export>/thumbnails/thumbnail.png` and
   sets `metadata/youtube.json` → `thumbnail` to that file.
2. Pass a `thumbnail_concept` to `export_bundle`; it is written as
   `thumbnails/concept.json`:
   ```json
   {
     "background_source": "frame | muse | gemini",
     "prompt": "<image prompt, only for muse/gemini>",
     "frame": "<source file and timestamp, only for frame>",
     "headline": ["Đời bị", "đánh cắp?"],
     "aspect": "9:16",
     "warnings": ["<the tool's warnings, each explained>"]
   }
   ```
3. With several outputs (clip batches), one thumbnail for the main output is
   enough unless the director asks for one per clip.

## Self-Check (before the gate)

Read `<out>_small.png` (168x94, or 106x188 for 9:16) and the full image:

- [ ] headline readable at small size and spelled correctly, diacritics intact;
- [ ] no burned-in captions, hook titles, letterbox bars, source-channel logos
      or AI watermarks in the background;
- [ ] the subject is visible and not covered by the text;
- [ ] logo in the brand corner (when a brand is set);
- [ ] tool `warnings` empty, or each one explained in `concept.json`
      (`background_upscaled` is expected for 16:9 → 9:16 frames).

Fix one issue and re-run at most twice; then deliver and report what remains.
