# Asset Director — Audio Story Pipeline

## 1. Narration

- `tts_selector` with the approved provider and voice, one file per script section: `assets/audio/vo/<section_id>.wav`. Separate files let one bad line be redone alone.
- A self-hosted voice server may accept one request at a time (HTTP 429 `OVERLOADED`). Voice sections one after another, then check that every section has a file.
- Never switch voice or provider silently. If the approved one is down, stop and report.
- Transcribe every section when a transcriber is available and compare word counts and repeated phrases with the script. Otherwise listen to the first section, every section with a name or foreign word, and the last one. Known faults: swallowed final syllables, wrong names, and **a name read twice at the end of a list of very short sentences** ("Hà Dĩ Thâm. Hà Dĩ Văn."). Retakes do not cure that one; cut the repeat at the pause between the two reads.
- A line of under about six words reads badly alone. Voice it together with the sentence before it.

## 2. Footage

`direct_clip_search` with short concrete queries ("cake", "pouring chocolate", "kneading dough"), `clips_per_query` 2-3. A scraped source may answer HTTP 429: stop, keep what you have, continue later or use another source. Do not retry in a loop.

Keep a clip only if, **after cropping to 9:16**:

- the subject is still in frame (set `focus_x` for off-centre subjects);
- it is close-up, calm and slow, with no face as the subject;
- there is no text, logo or watermark;
- it is at least 4 s long and at least 720 px high.

Landscape 1080p is upscaled about 1.8x by the crop and 720p about 2.7x. Prefer vertical or 4K files, and never open on a 720p clip.

Amount: distinct footage ≥ narration length ÷ 4, and at least 12 clips. With less than that, viewers notice the loop.

## 3. Music (only if the brief asks for it)

Instrumental, slow, no drums or vocals. One track, at least 60 s; the renderer loops and ducks it.

## 4. Manifest

Register narration (`type: narration`), clips (`type: video`, `subtype: stock`) and music in `asset_manifest` with `license` and `original_url`. Use the section id as `scene_id` for narration and `background` for clips.

---

## Gate Reminder (Binding)

This stage gates on human approval (`human_approval_default: true`). After review passes: checkpoint with `status="awaiting_human"`, present the summary, and **END YOUR TURN**. Approval is per gate; an earlier "go ahead" does not cover this one.
