# Script Director — Audio Story Pipeline

## Goal

A `script` for one voice and a listener who is not watching. One section per paragraph, in reading order; each section becomes one narration file.

## Episode Shape

1. **Hook (40-70 s).** Trailer style: the situation, the wound, two or three unanswered questions, one or two of the strongest lines of dialogue. The first sentence must work with no context.
2. **Call to action (≤ 6 s).** Spoken once, then the story title and part number.
3. **Story.** Starts at the first scene, in order.
4. **Closing hook (1-2 sentences).** Stop on an open question and name the next part.

Hooks use only events and lines that exist in the source.

## Writing For The Ear

- Third person, steady narrator. Name the speaker at the first line of each exchange; one voice reads everyone.
- Say time and place changes aloud ("Seven years earlier…").
- Sentences up to about 35 syllables; paragraphs of 1-4 sentences.
- Numbers in words. No symbols, brackets, headings, stage directions or abbreviations. Foreign words only when the story needs them; add a `pronunciation_guides` entry.
- Keep famous lines nearly verbatim. Cut description, side characters and repeated beats first.
- Avoid summary prose and moralising endings. It should sound like a person telling a story.

If the user supplied a finished script, do not rewrite it. Split it into sections, fix only what a TTS engine cannot read, and list those fixes.

## Timing

Estimate from the pace measured in the sample, not from a rule of thumb. `start_seconds` and `end_seconds` are estimates here; the real ones come from the edit stage.

---

## Gate Reminder (Binding)

This stage gates on human approval (`human_approval_default: true`). After review passes: checkpoint with `status="awaiting_human"`, present the summary, and **END YOUR TURN**. Approval is per gate; an earlier "go ahead" does not cover this one.
