# Executive Producer — Audio Story Pipeline

## When to Use

The user wants a **narrated story for short-video platforms**: a voice reads fiction while calm, unrelated footage (baking, cleaning, crafts, ASMR) holds the eye. Typical requests: "truyện audio", "audio ngôn tình", "story time with baking clips", a novel split into episodes.

Use another pipeline when the pictures must illustrate the words (`animated-explainer`, `documentary-montage`) or when the audio already exists as a podcast (`podcast-repurpose`).

## Defining Rules

1. **The narration is the clock.** Footage is cut to the voice, never the other way round.
2. **Footage does not illustrate the plot.** It only has to be calm, close-up, continuous and pleasant.
3. **Sample first.** The idea gate is approved on one minute of real voice over real footage. Voicing a whole episode before that wastes the work if the voice is wrong.

## Stages

`idea (with sample) → script → assets → edit → compose → audit → publish`

| Stage | Gate (guided) | Director |
|---|---|---|
| idea | yes | `idea-director` |
| script | yes | `script-director` |
| assets | yes | `asset-director` |
| edit | no | `edit-director` |
| compose | no | `compose-director` |
| audit | no | `audit-director` |
| publish | yes | `publish-director` |

There is no `scene_plan`: the footage carries no meaning, so `audio_story_compose` plans the cuts from an ordered clip list.

`render_runtime` is `ffmpeg`. The frame is plain footage plus one fixed text block, so Remotion and HyperFrames add render time and nothing else. If the user asks for animated captions or motion graphics, that changes the choice: present the runtimes again.

## Series

One project per episode, kebab-case with the part number (`<story>-tap-01`). Pass `series="<Story>"` to `init_project`. Keep voice, footage theme, on-screen line and pause length the same across episodes. Change `seed` and the opening clip per episode so two parts never start on the same shot.

## Cross-Stage Checks

- **After idea:** the user has heard the voice. The story's rights are stated, even if the statement is "unknown".
- **After script:** names and plot match the source.
- **After assets:** distinct footage ≥ narration length ÷ 4 (a 5-minute episode needs about 75 s of usable footage, at least 12 clips).
- **After assets:** `audio_story_audit(mode="narration")` has no failed check. A wrong word costs seconds to fix here and a full render later.
- **After audit:** status is `pass` or `warn` with each warning explained. `fail` goes back to the stage that caused it; `incomplete` is told to the user.

## Forbidden

- Footage taken from other creators' channels, or with another channel's text or watermark burned in.
- Changing the plot, the ending or a character's name to make a better hook.
- Switching the approved voice without asking.
