<p align="center"><img src="docs/images/banner.png" alt="AI Sound Engineering. Your recorded tracks in, a mix and a master out, all on your own computer. By Shevin Sheron." width="100%"></p>

<p align="center">
  <img alt="Version 0.0.2" src="https://img.shields.io/badge/version-0.0.2-c43d2c">
  <img alt="For Windows" src="https://img.shields.io/badge/Windows-64--bit-2a62b8">
  <img alt="Works offline" src="https://img.shields.io/badge/works-offline-2c8658">
  <a href="LICENSE"><img alt="Licence: GPL 3.0 or later" src="https://img.shields.io/badge/licence-GPL--3.0--or--later-b27a00"></a>
</p>

<p align="center">
  <b><a href="../../releases">Download for Windows</a></b> &nbsp;&nbsp;
  <a href="#how-to-use-it">How to use it</a> &nbsp;&nbsp;
  <a href="#how-it-works">How it works</a> &nbsp;&nbsp;
  <a href="#build-it-yourself">Build it yourself</a>
</p>

**AI Sound Engineering** is a free, open-source Windows app that mixes and masters real recorded music. Give it the tracks you exported from Cubase, Reaper, Pro Tools or any other DAW. Line them up on a simple timeline, pick a style, and it makes a mix and a master. Then tell it what to change, in plain words.

Your recordings never leave your computer. There is no account and no subscription.

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="docs/images/timeline-dark.png">
  <img alt="The timeline, with full-length tracks and short parts in their places" src="docs/images/timeline-light.png">
</picture>

## Why it exists

Plenty of people can record a good song. Getting it mixed and mastered is where many of them get stuck: it takes years to learn, costs money to hand over, and most online tools want you to upload your music first.

This app is meant to be the safe and easy way through that last step:

- **Safe.** Your files are only read, never changed. Every result is a new version, so nothing is lost.
- **Easy.** Three steps, no plugins to learn, and no EQ or effects to set by hand.
- **Yours.** It never generates, retunes or replaces anything you played. It only uses ordinary studio processing, and it tells you what it did and why.

## How to use it

### 1. Put your tracks in place

Choose or drop a folder, or single WAV, FLAC or AIFF files. They open on a timeline like the one in your DAW.

Did you export a 2-second fill or a 10-second harmony on its own? That is fine. If your DAW stored the position in the WAV file, the part goes there by itself. If not, drag it into place or type the exact time. You can also move, trim, split, copy and delete clips, and listen while you do it.

### 2. Choose the sound

<p align="center"><img src="docs/images/sound.png" alt="Choosing a style, a loudness and a first request" width="85%"></p>

Pick a style and how loud the result should be. If you already know what you want, say so here.

### 3. Listen, ask for changes, export

<p align="center"><img src="docs/images/results.png" alt="A finished song, with its versions and a box to ask for changes" width="85%"></p>

Compare the master, the mix and your original recordings in sync and at the same loudness. Want something different? Write it down, and you get a new version. Then export it.

**You get** a master, a mix without mastering, every processed track at equal length, and the reverb on its own. Exports can be 16-bit, 24-bit or 32-bit float, from 44.1 to 96 kHz.

## Ask for changes in plain words

- `sax a little louder`
- `too much reverb`
- `the rhythm guitar is muddy; clean up the low mids but keep its body`
- `make the lead more present without making it harsh`
- `the mix feels too compressed, give it more breathing room`
- `put the guitar slightly left`

If a request is unclear or could mean two things, the app asks you instead of guessing.

## Two ways to work

| | Automatic | Gemini, with your own key |
|---|---|---|
| **Understands** | A fixed vocabulary, like the examples above | Your own way of saying it |
| **Needs** | Nothing. It works without internet | Internet and a Google Gemini key, free or paid |
| **Who makes the sound** | Your computer | Your computer. Gemini only suggests settings |
| **What is sent** | Nothing | Your words, the style, instrument names, settings and measurements. Never recordings, file names or the song's name |

With Gemini, the app shows you the exact text before the first request, checks every suggestion against hard limits, and mixes nothing until you agree. If a free key reaches its limit, it tells you when it works again. With a free key, Google says it uses what you send to improve its products.

## How it works

```mermaid
flowchart TD
    A[Your recordings on the timeline] --> B[Measure every recording]
    W[Your style and words] --> C[Plan the settings]
    B --> C
    C --> D[Check against hard limits]
    D --> E[Mix]
    E --> F[Master]
    F -. ask for a change .-> W
```

1. **Measure.** The engine listens to every recording: loudness, tone, dynamics, and which microphones recorded the same instrument.
2. **Plan.** Rules turn those measurements and your wishes into settings for EQ, compression, panning, levels and reverb. There are starting settings for 33 instruments.
3. **Check.** The plan may only use a fixed list of operations, each with hard limits. Anything else is refused.
4. **Mix.** Mud and harshness are reduced where they are found. Vocals are evened out, sharp s sounds are softened, and the lead gets room in front of the band.
5. **Master.** The overall tone moves part of the way towards finished records. The loudness is set close to what streaming services play at, or louder if you choose.

Every change is worked out again from your original recordings, so edits never pile up and wear the sound down. The same song with the same settings gives the same result.

More detail: [how the engine decides](docs/audio-engine/how-it-decides.md), [how the app is built](docs/decisions/0002-desktop-app.md), [how the two modes work](docs/decisions/0003-two-mixing-modes.md).

## Install

1. Open [Releases](../../releases) and download the file called **AI Sound Engineering Setup**.
2. Run it. The app is not signed yet, so Windows may say "Windows protected your PC". If you trust this download, choose **More info**, then **Run anyway**.
3. Open **AI Sound Engineering** from the Start menu.

It needs 64-bit Windows and about 600 MB of disk space, plus room for your songs. Mixing uses a lot of memory: an eleven-track song of three minutes took up to 5.6 GB, so 16 GB is a good idea for bigger songs.

## Timeline shortcuts

| Keys | What they do |
|---|---|
| Space | Play or pause |
| S | Split the selected clip at the playhead |
| C | Metronome on or off. It clicks at the tempo you type, and is never in your mix |
| Ctrl+C, Ctrl+X, Ctrl+V | Copy, cut, paste at the playhead |
| Ctrl+D | Duplicate |
| Delete | Delete the selected clips |
| Ctrl+Z, Ctrl+Y | Undo, redo |
| Left and right arrows | Nudge the selected clip by 0.01 s, or 0.1 s with Shift |
| Ctrl+mouse wheel | Zoom |
| Hold Alt while dragging | Move without snapping |
| Home | Back to the start |

## What to expect from this first version

This is the first version. It has been run from start to finish on two real recordings, a six-track duo and an eleven-track live band, and the automated checks show that the files are correct and that requests move the sound in the right direction. **They cannot show that a mix sounds good.** That needs ears, so please listen and report what you hear.

Not possible yet:

- Opening Cubase, Reaper or other DAW projects. Export your tracks as audio files instead
- Crossfades, time-stretching, or finding the tempo by itself
- Styles other than jazz, rock and neutral
- Matching the sound of a reference song
- Gates and a drum bus, or removing other instruments that leaked into a microphone
- Amp simulation. Electric guitars need their amp sound already
- Saving a song before its first mix. The app warns you before you leave
- AI providers other than Gemini, automatic updates, and macOS or Linux

## Where your songs are kept

In `AI Sound Engineering` in your user folder, one folder for each song:

```
My song/
  Originals/                 exact copies of your recordings
  v001/
    Master.wav
    Mix (unmastered).wav
    Processed tracks/        every track, without the shared reverb
    Effect returns/          the reverb. Added to the tracks, it gives the mix
    Blind test/              open "Start blind test.html" to compare fairly
    report.md                what was done, and why
```

They are not in Documents, because Windows often copies that folder to OneDrive. A Gemini key is encrypted by Windows and kept in `%APPDATA%\AI Sound Engineering`, but other programs running under your Windows account could still read it. Uninstalling the app keeps your songs.

## Build it yourself

You need 64-bit Python 3.12 or newer and Node 22 or newer. In PowerShell, in the project's folder:

```powershell
py -m venv audio-engine\.venv
audio-engine\.venv\Scripts\python.exe -m pip install -e "audio-engine[dev,package]"
npm --prefix apps\desktop install
npm --prefix apps\desktop exec install-electron
npm --prefix apps\desktop start
```

To make the installer, which ends up in `apps/desktop/release`:

```powershell
npm --prefix apps\desktop run dist
```

<details>
<summary><b>What is in each folder</b></summary>

| Folder | What it holds |
|---|---|
| `apps/desktop` | The app: Electron, React and TypeScript |
| `audio-engine` | The audio engine: Python, NumPy, SciPy and Numba. It has no network code |
| `profiles` | Styles, loudness targets and instruments, as plain JSON you can read and change |
| `docs` | How things work and why they were decided |

</details>

<details>
<summary><b>Run the tests</b></summary>

```powershell
audio-engine\.venv\Scripts\python.exe -m pytest audio-engine
npm --prefix apps\desktop test
npm --prefix apps\desktop run e2e
```

The last one drives the real app. Its Gemini test talks to a stand-in on your own computer, never to Google. Two tests need real recordings, which are not part of this project, and are skipped without them. Set `AIMIX_SONG` to a folder of your own recordings to run one of them.

</details>

<details>
<summary><b>Use the engine without the app</b></summary>

```powershell
audio-engine\.venv\Scripts\aimix.exe inspect "recordings\my song"
audio-engine\.venv\Scripts\aimix.exe mix "recordings\my song" --style jazz --out "sessions\my song"
audio-engine\.venv\Scripts\aimix.exe revise "sessions\my song" "sax a little louder, less reverb"
```

</details>

## Help make it better

The most useful thing you can send is an opinion from real listening: what you recorded, what the app did, and what sounded wrong. Open an [issue](../../issues) for that, for bugs and for ideas. Please only share recordings you have the right to share.

## Who made it

Created by **Shevin Sheron**.

Free software under the [GNU General Public Licence, version 3 or later](LICENSE). You may use it, share it and change it. If you share a changed version, share its source code under the same licence. It also uses [other people's open-source work](docs/third-party-licences.md).

The pictures on this page show a demo song made from computer-generated sounds.
