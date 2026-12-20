# Publish Director — Cat TV Pipeline

- **Title:** "Cat TV – Birds & Squirrels – 1 Hour" (or the real length). Name a species only if the footage clearly shows it; the model draws some species wrongly.
- **Description:** what it is, how long, that there is no voice or music, a line that the footage is **AI-generated** (YouTube asks for disclosure of realistic synthetic content), and the sound bed credit and licence.
- **Tags:** cat tv, videos for cats to watch, bird sounds, squirrel, kitty tv, relaxing.
- **Cover:** a frame from an approved clip made with `thumbnail_compose` at 1280x720. Follow `skills/creative/thumbnail-design.md`. No text claiming a species.
- **Rights:** in `publish_log`, list the sound bed licence and URL, the generator model and its licence terms, and that all clips are generated.
- Package with `export_bundle`. Posting is the owner's action.

---

## Gate Reminder (Binding)

This stage gates on human approval (`human_approval_default: true`). After review passes: checkpoint with `status="awaiting_human"`, present the summary, and **END YOUR TURN**. Approval is per gate; an earlier "go ahead" does not cover this one.
