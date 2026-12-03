# Face

A low-poly wireframe head for a wall tablet. It follows what he is doing in a room (listening,
thinking, speaking) and moves its mouth with his voice as it plays. It is a built-in extension, Face,
off until you switch it on ([plan](plan.md), signature features).

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="images/face-dark.png">
  <img src="images/face-light.png" alt="The face page: a wireframe head, full screen, mid-sentence" width="720">
</picture>

## Turn it on

1. Open Extensions, then Face, and switch on Use Face, then Save. The first start downloads the mouth
   model (about 400 MB) into `data/state/extensions/face/model/`. A notice on every page shows how far
   ("Downloading the mouth model, 180 of 404 MB" and a bar), then "Face is ready" with Open.
2. Its page then offers Open Face and Show on the wall display.
3. For a tablet: in Ways to talk, on the Wall display row, pick the room and Face under the room, then
   Open or Copy link (`/wall?room=kitchen&show=face`). The wall display shows the face in place of his
   logo: tap it to talk, and his voice plays from the tablet, as with the logo.

The wall display shows his logo again while Face is off or still getting ready.

On its own, the face is at `/ext/face/?room=<room>`, with the room's name as on Rooms
(`?room=living_room` and `?room=Living room` are the same). It only watches: until he speaks there it
says how to make him (a room box, or the wall display). Without `?room=` it follows whichever room he
speaks in. With it, it follows that room alone, so the living room's face never mouths a reply the
kitchen box is giving.

| In the address | What it does |
| --- | --- |
| `room` | The room it follows |
| `facets` | `fewer`, `medium` (the default) or `more`: a head of 160, 260 or 420 triangles |
| `eyes` | `plain`: no irises |
| `theme` | `light` or `dark`; else the system's. The wall display passes its own |

Its background is the web UI's, so on the wall display it has no edge. Switched off, it downloads nothing, uses no processor, and its page is not served.

## Settings

| Setting | Default | What it does |
| --- | --- | --- |
| Mouth delay | 0 ms | Moves the mouth later (or earlier, below 0) until it matches his voice as you hear it |

## What moves it

| Part | Driven by |
| --- | --- |
| Mouth | His reply's audio as it plays: wav2arkit_cpu turns it into the 52 ARKit face shapes, 30 a second, on the processor |
| Brows and nods while he speaks | The reply's pitch and loudness: pitch 1.5 semitones above his usual lifts the brows, loudness peaks dip the head |
| His state | The room's state: an expression, a head pose, where he looks |
| Mood | Words in the reply: warm, concerned, dry, or none, held faintly under the mouth |
| Sounds | `[laugh]`, `[sigh]`, `[cough]` and `[clears throat]` in the reply start a matching gesture with their sentence. Only Breeze makes these sounds |
| Always | Head drift, breathing, blinks, a breath in before he speaks, and glances: the eyes jump to a target, the head follows part of the way |

## How it works

His voice reaches the extension through the `voice` permission ([extensions](extensions.md#permissions)):
each piece of speech with the time it will play, and the sentence it starts. The extension bakes up to
0.6 s at a time, with 0.5 s of the speech before it as context, and sends the curves to its open pages
timed to when the audio plays. His voice never waits for it. The mouth starts a little late at the
start of a reply, while the first piece is baked.

Measured on this desktop's processor (2026-12-03): about 70 ms to bake a piece, 570 MB of memory with
the model loaded. Baked in pieces, the jaw matches a bake of the whole line at r 0.94. The model opens
the jaw about 100 ms before the sound, as a mouth does.

## The head

`face_page/face.json` holds the three heads, built by `services/face/head.mjs` from three.js's
`examples/models/gltf/facecap.glb`. It keeps the 52 shapes on every kept point, and the points the
mouth and lids need.

```
cd services/face && npm install && node head.mjs path/to/facecap.glb ../../src/winston/extensions/face_page/face.json
```

The head is three.js's credit to Face Cap by Bannaflak; Aldin cleared its use (2026-12-03). The mouth
model is [wav2arkit_cpu](https://huggingface.co/myned-ai/wav2arkit_cpu) (Apache-2.0, from LAM
Audio2Expression). three.js r147 (MIT) ships beside the page.

## Tuning the look

Constants near the top of the script in `face_page/index.html`:

| Name | Default | What it does |
| --- | --- | --- |
| `IRIS` | 0.5 | The iris's radius, against the eye's height |
| `LID` | 0.1 | How far the upper lids rest lowered, with irises |
| `RAISE` | 0.22 | How high the iris sits; the white shows below it |
| `FOLLOW` | 0.3 | Of a look, how much the head turns; the eyes do the rest |
| `EYE_RANGE` | 0.5 | Radians of look at the iris's full reach |
| `BLINK_GAP` | per state | The least gap between blinks and the average extra |
| `BROW`, `NOD` | 0.45, 0.045 | How far the voice's emphasis lifts the brows and dips the head |
| `STATES`, `MOODS`, `GESTURES` | | The expressions, head poses and timed sounds |
