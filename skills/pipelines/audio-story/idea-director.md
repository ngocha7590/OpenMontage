# Idea Director — Audio Story Pipeline

## Goal

A `brief` plus a **one-minute sample** the user can watch before anything long is produced.

## 1. Source

- **Finished script or novel text supplied:** use it. Look for an existing brief, voice assignment, hook file or on-screen line next to it and follow them; they are decisions the user already made.
- **Only an idea:** propose 2-3 premises, each with its hook line, and let the user choose.

Record who wrote the story and whether the user may publish an adaptation. If it is a published novel and the rights are unknown, say so once, plainly, and write it in `brief.metadata.rights`.

## 2. Choices To Put In The Brief

| Choice | Guidance |
|---|---|
| Voice | One narrator. Match the story: low and slow for angst, bright for sweet romance, firm for crime. Name provider and voice id. |
| Footage theme | One theme per episode: baking, drinks, cleaning, crafts, cooking. |
| Footage source | User's own folder first, then stock through `direct_clip_search`. Check which sources are available; say when a missing key limits the choice. |
| On-screen line | One or two short lines kept for the whole video, e.g. where to hear the full story. |
| Music | Optional. Follow the Music Plan in `AGENT_GUIDE.md`; "no music" is a valid, common choice for this format. |
| Length | Vietnamese narration runs about 210-240 syllables per minute. Confirm with the sample's measured pace. |

`brief.metadata` holds: `source_path`, `rights`, `part`, `voice`, `footage_theme`, `fixed_text`, `music_plan`, `sample_path`.

### Runtime (say it, do not pick it silently)

`render_runtime` is `ffmpeg` here: `audio_story_compose` cuts plain footage under one fixed text block. Per `AGENT_GUIDE.md` → "Present Both Composition Runtimes", tell the user so when presenting the brief: Remotion and hyperframes are available choices, but this format has no animated captions or motion graphics for them to draw, so they only add render time. Record a `render_runtime_selection` decision in `decision_log` with both as rejected options and that reason. If the user wants animated captions or graphics, the choice is open again.

## 3. The Sample

1. Take the real opening: the hook plus the call to action, about 60 s.
2. Voice it paragraph by paragraph with `tts_selector`, one file per paragraph.
3. Fetch 12-18 clips of the theme with `direct_clip_search`. Look at the thumbnails cropped to 9:16 and drop the bad ones (rules in `asset-director.md`).
4. Render to `renders/sample.mp4` with `audio_story_compose`.
5. Check it like a final render (`compose-director.md`), then present it with the voice, the footage sources and anything missing, such as music.

---

## Gate Reminder (Binding)

This stage gates on human approval (`human_approval_default: true`). After review passes: checkpoint with `status="awaiting_human"`, present the summary, and **END YOUR TURN**. Approval is per gate; an earlier "go ahead" does not cover this one.
