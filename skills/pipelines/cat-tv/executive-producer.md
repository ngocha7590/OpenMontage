# Executive Producer — Cat TV Pipeline

## When to Use

The user wants a **long video for cats to watch**: birds, chipmunks and squirrels moving all the time, with bird song, for a cat left alone at home. Typical requests: "cat tv", "video cho mèo xem", "chim và sóc chạy nhảy cho mèo", "videos for cats to watch".

Use another pipeline when the video needs a voice, a story or on-screen text (`audio-story`, `animated-explainer`).

## Defining Rules

1. **Movement from the first frame.** Every clip shows an animal moving in its first two seconds. No empty scenery, no slow fades.
2. **No voice, no text, no story.** The viewer may leave and come back at any second.
3. **AI clips only.** Footage of other channels is never used. Stock and the user's own footage are outside this pipeline.
4. **Sample first.** The idea gate is approved on one minute of real clips and real sound. About 200 clips follow only after that.
5. **One loop, repeated.** A loop of 10-20 minutes is built once; the hour is made by stream copy. Do not encode an hour.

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

`render_runtime` is `ffmpeg`. The picture is plain clips; Remotion and HyperFrames would add render time and nothing else.

## Measured Facts (RS-1, RS-2 in `orchestra/PLAN-05.md`)

- One 5 s clip takes about 20 s on the RTX 3060 server. A 15-minute loop is about 180 clips, an hour of GPU time; with a 70 % pass rate, ask for about 260.
- About 70 % of clips pass. Small or distant animals (chickadee, sparrow) fail. Detailed prompts for large animals pass.
- The model sometimes draws the wrong species. Cats do not care; titles must not name a species the footage does not clearly show.
- Output is 1080p60 only. 4K and upscaling are out of scope.

## Cross-Stage Checks

- **After idea:** the user has watched the sample, including the sound.
- **After assets:** approved clips ≥ loop length ÷ 5 s, measured. If fewer, generate more before moving on.
- **After compose:** the loop's end flows into its start with no click or jump.
- **After audit:** status is `pass` or `warn` with each warning explained. `fail` goes back to the stage that caused it; `incomplete` is told to the user.

## Forbidden

- Footage or sound taken from other creators' channels.
- A sound bed whose licence does not allow reuse in monetised videos.
- Passing off the video as real footage: the publish stage says it is AI-generated.
- More than one hour in one video (PLAN-05 limit).
