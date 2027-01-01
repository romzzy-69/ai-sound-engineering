# 2. Desktop app

**Decision:** Electron with React and TypeScript for the app. The Python engine runs as a separate program that the app starts and stops.

**Why not Tauri?** Its main advantage is a small installer, but the audio engine alone is over 250 MB, so most of that advantage is lost. Tauri also needs Rust and the Visual C++ build tools, which is a lot to ask of contributors. The interface is ordinary web code, so the shell can be replaced later.

**How the parts talk.** One JSON object per line over the engine's standard input and output. No network port is opened. Every request is validated, long jobs run one at a time and can be cancelled, and the engine exits when the app closes its end.

**The order of the screens.** Choosing recordings opens the timeline at once, because the song has to be in place before anything else makes sense. The sound (style, loudness, a request) is the second step, and the mix starts from there. The timeline has no EQ, effects or faders: those are the engine's work, and two places to set them would contradict each other. Mute and solo on it are only for listening. A finished song opens in the same timeline to make a new version.

**Light and dark.** The colours are CSS variables with a second set for `prefers-color-scheme: dark`. The app follows Windows until the user chooses, and keeps the choice in `%APPDATA%\AI Sound Engineering\look.json`.

**Playback.** The app streams every track from disk in one-second pieces and schedules them on the sound card's clock. An automated test renders a multitrack through the player and compares it with the finished mix: the difference is below one millionth of full scale.

**Safety.**
- The interface has no direct access to files or Node. It can only call a fixed list of functions.
- Audio is served only from WAV files inside projects the user has opened, and from the recordings of the song being set up. FLAC and AIFF files get a temporary WAV copy in `%APPDATA%\AI Sound Engineering\preview`, deleted when the app closes.
- All web requests are blocked, permission requests are refused, and the page cannot navigate away.
