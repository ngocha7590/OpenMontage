# Publish Director — Audio Story Pipeline

- **Caption:** story title, part number, one teasing sentence from the hook, then the series hashtags from the brief. Do not reveal the ending.
- **Cover:** a frame from the footage with the story title and part number, made with `thumbnail_compose` at 1080x1920. Follow `skills/creative/thumbnail-design.md`. Keep the same layout across the series.
- **Rights:** in `publish_log`, list the story's rights status from the brief, every footage source with its licence, the music licence, and the voice model's licence. If the rights to the story are unknown, put that first.
- Package with `export_bundle`. Posting is the owner's action.

---

## Gate Reminder (Binding)

This stage gates on human approval (`human_approval_default: true`). After review passes: checkpoint with `status="awaiting_human"`, present the summary, and **END YOUR TURN**. Approval is per gate; an earlier "go ahead" does not cover this one.
