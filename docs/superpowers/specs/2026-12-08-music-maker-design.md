# Music Maker: design

Date: 2026-12-08 · Status: draft for approval

## Intent

Creators using Reelwright need music for their shorts. Today they can only upload one finished file per clip, and it
always plays from 0:00. They want a **Music** tab in Reelwright's main menu where they can **make full tracks**, with AI
helping to design them, and then use those tracks, or tracks made by their own music producer, in shorts as
background music, and (stage 2) as intros or outros. The tool works alongside the clip editor; it is not a separate app.

## Goals

- A Music page (`#/music`, sidebar entry "Music") with a song editor: drum grid, piano roll, arrangement with named
  sections, a mixer, built-in synths and drum kits, live playback, and export to the media library.
- AI assist in the page: the creator describes what they want ("dark trap, 140 BPM, build to a drop at 0:12") and gets
  **notes** (drum patterns, chords, bass, melody, structure) written into the editor to edit. It can also explain
  genre technique. It runs only when asked.
- Every song exported from the Music page lands in the media library, so the clip editor can use it as music.
- The clip editor can pick a track from the library and choose **which part** of it plays (a snippet), by hand on a
  waveform or with "fit to clip", which lines a section (for example the drop) up with the clip's peak.
- Stage 2: reusable intro and outro bumpers, chosen per account, per category or per clip.
- Stage 3: importing the producer's stems as sample tracks (tempo-matched, chopped), plus automation.

## Non-goals

- VST/AU plugins, recording vocals or live instruments, a mastering suite, distributing music to streaming services.
- Hardware MIDI input (possible later via Web MIDI; not in these stages).
- Any reference material taken from other artists' recordings.

## Anti-goals (failure even if it "works")

- Anything that copies another artist's melody, lyrics or recording, which would get shorts copyright-claimed.
  When the creator names an artist, the AI describes and applies **traits** (tempo, drum feel, harmony, sound
  palette, arrangement habits), never reproduces their songs. This is in the system prompt and the UI copy.
- The AI overwriting the creator's work without asking: AI output is a proposal (Apply / Try again) and Apply is
  undoable.
- Spending without the creator: AI calls use the existing Claude key and run only on an explicit click. Without a
  key, the offline genre templates still work.
- Weakening any guard in CLAUDE.md "Must never" (local server guards, token on `/api/*` and `/files/*`, the real
  library untouched by tests, LGPL-only ffmpeg).

## Constraints (from the project)

- Vanilla JS UI, no new dependencies, no build step. Scripts are plain `<script>` tags in `static/index.html`.
- The desktop window is pywebview on Windows (WebView2/Chromium), so the Web Audio API is available. CSP is
  `connect-src 'self'`, `media-src 'self' data: blob:`, `worker-src 'self' blob:`. Use native audio nodes only: no
  AudioWorklet module and no remote samples.
- Storage is the SQLite JSON store (`store.py`). Media files go through `assets.py` (checksums, size caps, waveform
  pictures, licence field). A clip's render only accepts music under the project's `music/` folder
  (`pipeline.py:926`, `longform.py:463`).
- `scripts/verify.py` syntax-checks only `app.js` today, so a new UI file must be added to that check.
- Done means: failing test first, verify passes, `gfy edits` is read, the `.exe` is rebuilt, and the
  reelwright-reviewer agent has reviewed the change (CLAUDE.md Project contract).

## Approaches considered

1. **The audio engine runs in the app window (Web Audio). Chosen.** Instant playback while editing, nothing to
   install. The server stores songs, talks to the AI and files exports.
2. Python server synthesises audio. Rejected: every edit needs a render before you can hear it, which is wrong for
   making music.
3. An outside JS music library (Tone.js or similar). Rejected: a dependency to vendor, update and licence-check for
   things the native API already does.

Stages run one after another (the creator's choice): v1 Music Maker + library + clip snippets, then v2
intros/outros, then v3 stems + automation. Each stage gets its own plan and review.

## Stage 1 design

### Song document (`store` kind `song`)

```
{ id, name, bpm (40-240), key ("A"), scale ("minor"|"major"|…), steps_per_bar 16, bars,
  sections: [{ name, bar, bars }],                      # Intro / Build / Drop / Outro …
  tracks: [{ id, name, kind: "drums"|"synth", instrument (preset id), vol 0-1.5, pan -1..1, mute, solo,
             fx: { reverb 0-1, delay 0-1, cutoff 0-1 },
             patterns: { <pid>: { steps, notes: [{ s (step), p (MIDI pitch or drum lane), l (steps), v (0-1) }] } } }],
  arrangement: [{ track, pattern, bar, bars }],
  exports: [asset_id], updated }
```
The server validates and clamps every field on save, because the AI and the UI both write this shape.

### Audio engine (`static/music.js`)

- **Instruments:** synth presets (bass, sub/808, lead, pluck, pad, keys) made from oscillators, a filter and an
  envelope. Drum kits (kick, snare, clap, closed/open hat, tom, rim, 808) synthesised the same way that
  `assets.BUILTIN_SFX` synthesises effects: no sample files and nothing copyrighted.
- **Transport:** a look-ahead scheduler (timer every ~25 ms, schedules ~100 ms ahead on the audio clock), loop
  region, metronome, playhead.
- **Mixer:** per-track gain, pan, mute and solo. Send effects: a convolution reverb with a generated impulse, and a
  feedback delay. A master limiter (DynamicsCompressor).
- **Export:** render the same graph in an `OfflineAudioContext`, encode as 16-bit 48 kHz WAV in JS, and upload it.
- The pure parts (step-to-time maths, the WAV encoder, pattern operations, scale and chord helpers) are plain
  functions that can be tested with `node`, without a browser.

### Page (`#/music`)

Song list (new, duplicate, delete) → editor: header (name, BPM, key and scale, play/stop/loop, export), arrangement
lanes with the section ruler, a bottom editor that switches between drum grid and piano roll for the selected pattern,
the mixer, and the AI panel. Keyboard: space plays, arrows and delete work in the grids, and Ctrl+Z / Ctrl+Y use the
existing `undo.js`. Empty, loading and error states as on the other pages. Controls carry labels for accessibility.

### Server (`routes_music.py`, included like the other routers)

- `GET/POST /api/music/songs`, `GET/PATCH/DELETE /api/music/songs/{id}`, `POST …/{id}/duplicate`.
- `POST /api/music/songs/{id}/export`: WAV upload → `assets` sound doc with `source.provider = "reelwright-music"`,
  `source.licence = "own"` (a new code in `assets.LICENCES`: no attribution, not restricted), plus `music` metadata:
  `{ song_id, bpm, sections: [{ name, t, d }] }` in seconds. Re-exporting replaces the song's library export.
  *(Call made: a clip's copy is frozen when picked, so a re-export never changes a clip that already uses the song,
  and there is no "in use" check.)*
- `POST /api/music/songs/{id}/assist {instruction, scope}`: `ai.music_assist`, a structured-output call through
  the existing `_ask`, returning a validated song patch and an explanation. `scope` is whole song, one track or one
  pattern. Without a key it returns 400 with the same wording as the other AI features.
- `GET /api/music/templates`: offline genre starters (trap, lo-fi, house, drill, pop, cinematic, phonk …): BPM,
  drums, a chord progression and a bassline written by us. Used without a key and as the AI's few-shot shape.

### Clip editor integration

- The Studio's Audio tab gets "From music library". It lists sound assets, with Music Maker exports first and their
  BPM and sections shown. Picking one copies the file into the project's `music/` folder (keeping the render's path
  rule).
- New edit keys: `music_in` (seconds into the track, default 0) and `music_meta` (`{ asset_id, bpm, sections }`,
  copied from the library track when it is picked, so the clip keeps its sections without depending on the library
  later). `media.render` seeks the music input to `music_in`, and `longform` does the same, because they share the
  edit dict. Neither key is added to `learn.py`.
- **When the music runs out** before the clip ends *(call made)*: no loop back to 0:00 mid-clip. The music fades out
  over its last second, and the snippet picker shows the shortfall. A clip with no `music_in` set keeps today's loop
  exactly as it is.
- Snippet picker: the track's waveform with a draggable window as long as the clip and section markers. "Fit to clip"
  sets `music_in` so the chosen section starts at the clip's peak.
  - **Which section** *(call made)*: the drop, else the loudest section. A track without sections (a producer's
    upload) uses the loudest window of the clip's length, found from its waveform. Section detection is out of
    scope.
  - **The clip's peak** *(call made)*: the strongest loudness/hype signal the project already computes
    (`audio_signals`) inside the clip, mapped onto the clip's own timeline after cuts and speed. With no signal there,
    the section starts at 0.

## Stage 2 design (intros and outros), outline; detailed in its own plan

- `bumper` docs: `{ name, kind: "intro"|"outro", visual: asset (video/image) or colour card + text, d (s), sound:
  asset or song export }`.
- Rules: a default per account and per category, overridable per clip (none / pick). **Outro on by default, intro
  off.** An intro is capped at 1.5 s, with a note that intros cost Shorts retention. It can also be an overlay on the
  first second instead of a separate segment.
- Joined at render time, so the published file already contains it. It must keep the aspect, fps and loudness pass
  of the clip.

## Stage 3 design, outline

- Sample tracks: import producer stems or loops (audio assets), tempo-match by playback rate with an optional
  pitch-keeping server pass through ffmpeg `atempo`, chop into slices on transients, and trigger slices from the grid.
- Automation lanes for volume, cutoff and send amounts per track.

## Left to the builder

File split inside `music.js`, exact preset sounds, the visual style (follow `styles.css`), the template set's contents,
the WAV upload transport (multipart like the other audio uploads), and test layout (pytest for the server, a `node`
script for the pure JS functions, Playwright under `verify --full` for the page).
