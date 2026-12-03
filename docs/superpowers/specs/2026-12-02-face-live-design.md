# The face, live

> **Replaced 2026-12-03:** the live face was built as the Face extension instead (see `docs/decisions.md`, 2026-12-03, and `docs/face.md`).

Design draft, 2026-12-02. Plan, signature features, step 7, its second part.

## Intent

Aldin wants a face on the wall tablet: the low-poly wireframe head from the demo (`services/face`),
moving with Winston as he works. The demo proved the look and the mouth on lines recorded ahead. This
makes it live: the head follows the room he is in (listening, thinking, speaking), the mouth moves with
the reply he is actually saying, and Breeze's sounds (`[laugh]`, `[sigh]`, `[cough]`,
`[clears throat]`) play their gestures. Aldin's earlier rules hold: no hand-drawn wireframe, the mouth
from a model of audio to face, everything on the CPU.

Success: the plan's acceptance. On the wall tablet, a spoken request shows listening, thinking and
speaking in turn, the mouth in step with the voice as heard, and a `[laugh]` in a Breeze reply laughs.
Before that, Aldin tries it on his desktop with hosted models (his live instance has no graphics card).

## Goals

- The wall display (`/wall?room=...`) shows the face in place of his mark when a setting says so.
- The face follows the room's state from the live feed, as the mark does.
- The mouth follows his reply's own audio, for both ways a room hears him: the tablet's browser voice
  and a room box.
- `[laugh]`, `[sigh]`, `[cough]` and `[clears throat]` in a reply start the matching gesture.
- The demo's life carries over: moods from the reply's words, glances, blinks, breathing, nods while
  listening, the voice's emphasis on brows and head.

## Non-goals

- The face on the Talk page. It keeps the mark.
- Home Assistant's Assist satellites and Discord. No face events from them.
- A choice per tablet. One setting for every wall display.
- Making the sounds. Breeze makes them; a hosted voice does not, and the brain is told about the tags
  only when Breeze is his voice (`_vocal_events` in `core/brain.py`).

## Anti-goals

- **His voice waits for the face.** Not by a single frame. The face catches up; the voice never holds.
- **Cost with the face off.** With the mark chosen, no model is downloaded and no CPU is spent.
- **A wall display worse than today's.** Tapping to talk, the room, the line under it, his words and
  announcements stay as they are; the face takes only the mark's place.

## Constraints

- CPU only, in the channel processes that already run on the CPU.
- The model is [wav2arkit_cpu](https://huggingface.co/myned-ai/wav2arkit_cpu) (Apache-2.0, from LAM
  Audio2Expression): raw 16 kHz audio in, the 52 ARKit shapes at 30 frames a second out, about 45 ms per
  second of audio. About 400 MB (`wav2arkit_cpu.onnx` and `wav2arkit_cpu.onnx.data`, plus
  `config.json` for the shape names). onnxruntime is already a dependency (through onnx-asr); soxr is
  already used for resampling.
- three.js from npm (MIT) as a module, replacing the demo's r147 from a CDN, as decisions (2026-11-27)
  foresaw. Re-check the current release before installing, per the rules.
- The head (`facecap.glb`, credited by three.js to Face Cap by Bannaflak) states no licence. Its
  simplified derivative (`services/face/page/face.json`) is already tracked, so it already ships in
  release tarballs; this keeps Aldin's call of 2026-11-27.
- The repo's rules: no em dashes, docs in the same commit, screenshots light and dark retaken.

## Approaches

1. **Bake on the server as his voice goes out (picked).** The live feed's observer already gets every
   piece of reply audio and knows when it plays (it schedules the level meter that way). It also runs
   the model on the new audio and sends the frames on the live feed when they are due, as the level
   goes out. One place for the browser voice and the room boxes. The cost: the mouth starts about
   0.3 s late at the start of each reply, before there is audio to bake.
2. **Bake in the tablet's browser.** Only when the tablet itself speaks, not with a box; 400 MB to each
   tablet, on its weak CPU. Dropped.
3. **Hold each sentence's audio until baked.** Perfect sync from the first syllable, but every sentence
   waits, against how fast he answers (an anti-goal). Dropped.

Aldin picked 1 (2026-12-02).

## Decided

- **The setting** (Aldin, option A of three): on the Talk page card in Ways to talk, with the Wall
  display row, "Wall display shows: His mark / His face", the mark by default. It applies to every
  wall display. It must be reachable with Talk by voice off (a household with only boxes and a tablet),
  and a change restarts the voice and room box channels (`ui(restarts=...)`), since both bake.
- **Where it bakes:** beside `LiveObserver` (`core/live.py`), in each spoken channel's process: the
  browser voice (`channels/voice.py`) and the room boxes (`channels/satellite.py`).
- **Where it shows:** the wall display (`web/src/pages/dashboard.tsx`) swaps `Presence` for the face
  inside the same button.

## The design

### Server

- **The model.** A new `core/face.py` loads it once per process: `hf_hub_download` of the three files
  into the Hugging Face cache, one onnxruntime CPU session. Loading starts in a thread when the channel
  starts with the face on, so it is ready by the first reply; until then no face frames go out. A
  failed download is logged and the face stays without curves (see the page's fallback).
- **The baker, one per pipeline.** It takes the reply's audio as the observer queues it (16-bit PCM at
  the TTS rate), resamples to 16 kHz, and whenever it is free bakes everything that has arrived since
  its last bake, with up to a second before it as context, keeping only the new frames. Because the
  TTS delivers faster than real time, bakes batch up on their own. Inference runs in a thread so the
  pipeline's loop never waits on it. The brows and nods (`emphasis()` in today's `arkit.py`) move here,
  computed on the same window, the pitch's usual taken over the reply so far.
- **Timing.** `_queue_audio` already works out when each stretch plays (`_played`, with `plays_after`
  for a box). Face frames get the same clock: a chunk goes out as one event when its first frame is
  due; frames whose time has passed by the time the bake finishes are dropped, so the page never
  plays the past. `_cut` (talked over, a new state the channel knows of) drops what is pending and
  resets the baker's context.
- **Gestures.** A tag in the text the TTS is given marks that sentence. When the sentence's first audio
  plays, a `face` event carries the gesture (`laugh`, `sigh`, `cough`, `throat`). Starting it with the
  sentence, not at the tag's word, is close enough: the brain's examples put the tag first.
- **The event.** `LiveEvent` gains type `face`: `room`, and either `shapes` (ARKit name to values at
  30 fps), `brow` and `nod` (same length), or `gesture`. Streamed, never kept, as `level` is
  (`Feed.publish`); `POST /api/live` accepts it (`POSTED_EVENTS`); the Home Assistant link ignores it.
- **Off.** With the mark chosen, no model, no baker, no `face` events.

### Page

- **A face component** (`web/src/components/face.tsx`), loaded as its own chunk only when the face is
  chosen, so three.js never reaches the other pages. Ported from the demo: the springs, the states,
  moods and gestures, the glances with the head following part way, blinks, breathing, the mouth's
  outline rebuilt each frame, the irises, `prefers-reduced-motion`. One head: the medium one (260
  triangles) with irises; the other two and Plain stay out. The demo's look, in the UI's theme colours,
  light and dark.
- **Its own room only** (builder's call, Aldin to check). The mark takes the newest state from any
  room (`presence()`) and the level from any room (`voice.level`), which is fine for a mark but wrong
  for a mouth: the living room's face would say the kitchen box's reply in step with audio nobody
  there hears. So the face takes state, frames and gestures only from events of its display's room
  (names matched as rooms are, case and spacing aside); a display with no room takes those with no
  room. The state and the mouth then always agree. `presence()` and the mark stay as they are.
- **What drives it.** The state of its room, worked out as `presence()` does. The mood from the
  current reply's words (`moodOf`, as the demo). Mouth frames from `face` events, kept outside React as
  `voice.level` is: a chunk's frame i plays at its arrival plus i / 30 s plus `FACE_LAG`, a constant to
  tune by ear (0 to start; both the audio and the event cross the same network). A gesture event starts
  its gesture at arrival.
- **The breath.** The demo breathed in for 0.4 s before each line by starting the audio late. Live, the
  voice cannot wait, so the breath in starts when the state turns to speaking; it covers the first
  frames' lateness.
- **No frames.** While the model downloads, or if it failed, the jaw follows the `level` events, as the
  mark's W does.

### The demo

`services/face/page` and `arkit.py` go: Winston bakes now, and the wall display is where the face is
seen. `head.mjs` stays, to rebuild the head. `docs/face.md` is rewritten for the live face.

## Checks

- **One test for the logic:** a recorded line fed through the baker in TTS-sized pieces gives a
  `jawOpen` curve close to baking it whole (r of 0.9 or more); with a fake model, face events go out at
  the audio's play times, past frames are dropped, and a cut stops what is pending. It needs the model,
  so it says it was skipped without it.
- **On this desktop, with hosted models**, from the repo against a copy of the live instance's data on
  another port, the live instance untouched: the wall display with the face, a spoken request through
  the browser voice, listening, thinking and speaking in turn, the mouth in step by ear, `FACE_LAG`
  set from that. A `[laugh]` through the path above by a test, since a hosted voice gets no tags.
- **Measured for the plan:** bake time per chunk on this CPU, how late the first frames of a reply are,
  the browser's CPU with the face showing.
- **The acceptance**, on the wall tablet with Breeze on the 3090, stays the plan's. A box's sync depends
  on `PLAYS_AFTER_SECS` (unmeasured, 0): set it from the box's log line then.

## Docs

`docs/face.md` (the live face, the setting), the live feed's line in `docs/architecture.md` (face
events), `docs/rooms.md` (the wall display's choice), `docs/plan.md` (status and measurements),
`docs/decisions.md` (three.js from npm; the face follows its own room; the demo removed), and the wall
display and Ways to talk screenshots, light and dark.

## Left to the builder

The bake step and context length; where in the pipeline the tag is read; how the head is stored in the
web UI; the setting's exact key and how it renders with Talk by voice off; the test's shape; the
starting value of `FACE_LAG`.
