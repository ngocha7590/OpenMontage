# Script Director — Cat TV Pipeline

## Goal

A `script` that is a **shot list**: one section per clip to generate. `section.text` is the subject line sent to `cat_tv_clipgen`; the camera line is added by the tool. `start_seconds`/`end_seconds` are 5 s estimates.

## Writing A Shot Line

Measured in RS-2: the prompt decides whether the clip works.

- **Name the species and how it looks:** "An eastern gray squirrel with a bushy grey tail", "An American red squirrel with orange-brown fur and a white belly". A bare "squirrel" gives a pink-red blob.
- **One concrete action:** runs along a fence rail, sits up and nibbles a nut, climbs head-first down a trunk, stuffs seeds into its cheeks, hops sideways and flaps its wings.
- **The animal is large in the frame.** Say "close-up" for birds. Chickadee and sparrow shots fail when the bird is small.
- **A place the animal can stay in:** a rail, a branch, a log, a feeder. Avoid actions that leave the frame in the first seconds.
- One animal, or two at most. No people, no text, no signs.
- Do not write camera or lens words: the tool adds them.

## Quantity And Variety

- Shots needed = loop length ÷ 5 s × 1.5 (pass rate about 70 % plus a margin). A 15-minute loop: about 270 shots.
- Cycle through the species and actions. No two neighbouring shots with the same species and place.
- Give each shot an `id` of `s001`, `s002`, … and a different `seed`.

Keep the list in `script.sections`; set `total_duration_seconds` to the loop length.

---

## Gate Reminder (Binding)

This stage gates on human approval (`human_approval_default: true`). After review passes: checkpoint with `status="awaiting_human"`, present the summary, and **END YOUR TURN**. Approval is per gate; an earlier "go ahead" does not cover this one.
