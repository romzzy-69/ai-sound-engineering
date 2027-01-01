# How the engine decides

`brief -> measure -> plan -> validate -> render -> measure`

The **brief** holds what the user wants: instruments, which files belong to them, style, and adjustments. The **plan** is worked out from the brief and the measurements, and is the only way to change audio. It allows a fixed list of operations with hard limits and rejects everything else.

A plain-language request changes the brief and nothing more. AI-assisted mode [does the same](../decisions/0003-two-mixing-modes.md). The whole plan is then worked out again from the original recordings, so changes never pile up as extra processing.

1. **Which files belong together.** Recordings of one performance share detail that different takes do not, even at different distances. The engine measures this as coherence. On the real test song, mics on the same instrument scored 0.20 to 0.82 and different instruments 0.01. The limit is 0.15.

   In a live band every mic hears everyone, so file names count too. Names that say different instruments keep recordings apart, whatever they share. Names that say the same instrument need less proof (0.08; 0.3 for voices), which matters for a bass recorded by cable and by microphone (0.15 on the second real song). Toms, cymbals and percussion are never joined, and neither are files named left and right. Long songs are compared on evenly spaced moments.
2. **Mic blend.** One close mic carries the sound. Others sit below it, by an amount set by the style. Distant mics lose their low end. If a mic still cancels part of the main one, it is lowered and the report says so. Polarity is never flipped unless the user asks.
3. **Clean-up.** All mics of an instrument get the same EQ and share one compressor, so their blend stays intact. High-pass below the lowest real playing. A broad cut only when the low mids (180-450 Hz) or upper mids (2.5-5.5 kHz) are louder than the octaves on *both* sides. Compression only when playing is uneven, with the threshold set from measured gain reduction. Rare sharp hits are caught separately.

   Voices get three more things. Their microphone goes down 12 dB between phrases, but only when it is clear when the singer sings: the engine predicts what leaks in from the other microphones and looks for what stands at least 8 dB above that. If it is not clear, or two people sing at once, the microphone stays open. Quiet and loud phrases are brought closer together slowly, within 3.5 dB. Sharp s sounds are softened by up to 5 dB. All of this is measured on the singing alone.
4. **Balance.** By loudness, using the style's difference between the front and the backing, and a fixed difference for some instruments (a hi-hat sits lower than a guitar). The front is then set against the band during the moments when it is heard. Voices that mostly sing along with a busier one sit below it. A part that plays only for a moment does not turn the others down.
5. **Space for the front.** If it does not clear the backing from 1.5 to 4 kHz, the backing is eased. Only half the lost loudness is made up, otherwise the space would be undone. Upper-mid cuts are capped at 4 dB in total. If the front is still covered, it gets a small wide lift near 2.8 kHz.
6. **Placement.** One rhythm and one lead sit slightly apart. Doubled takes go wide. Bass, kick, snare and a single lead voice stay in the middle. Files named left and right go to those sides. Stereo files keep their image.
7. **Room.** One shared reverb, set by loudness below the dry mix. It is an invented room made of dense, decaying noise, always the same one.
8. **Headroom.** One gain for everything, so the exported parts still add up to the mix. The mix peaks at -6 dBTP.
9. **Master.** Four broad filters move the tone part of the way towards finished records: about 5 dB less per octave from 100 Hz to 4 kHz, then steeper ([Pestana et al., 2013](https://joshreiss.github.io/documents/2013/Pestana%20Ma%20Reiss%20-%20AES135.pdf)). Styles that are usually darker aim darker, lows are only lifted when a low instrument plays, and each filter may only correct its own region. The sharpest hits are caught, then a gentle compressor, then the limiter. The target is -14 LUFS for Natural and -10 for Loud. As loud as the target allows, unless that needs more limiting than the profile permits. Then it stops early and says so.

## Policies

- **Timing:** the engine never trims or moves anything by itself. The user can, on the timeline: a track is then read as a list of clips (`at_s`, `from_s`, `to_s`, and `source` when the clip comes from another recording), with 5 ms fades where it was cut, and clips that still join up play on without a seam. Recordings that share a track are converted to the highest sample rate among them, and to stereo if any of them is.
- **Where short parts go:** a WAV file can hold its position in the project it was exported from (the `bext` time reference). When the files of a song hold different positions, the timeline starts with each one there, counted from the earliest. Only positions from the program that wrote most of the music are used, and they are ignored when they would make a song longer than 30 minutes. The user sees a notice and can put everything back at the start. Without positions, every file starts at zero. All exported files run from the session start to the end of the longest track plus a 3-second reverb tail (no tail when dry).
- **Sample rate:** the highest rate among the recordings.
- **Dither:** TPDF, 16-bit only, with a fixed seed.
- **Converted exports:** a converted master is lowered if needed, so it keeps the original's true-peak ceiling.
- **Solo and mute:** the reverb is shared, so the app silences it while any instrument is soloed or muted.

## Instruments

`profiles/instruments.json` lists every instrument: its names in files and in requests, and what is special about it. Anything it leaves out comes from the closest instrument the style describes (`like`), so a banjo in `jazz` still behaves like jazz. To add one, add it there and to `Role` in `plan.py`.

## Not yet calibrated

The thresholds in `profiles/` are engineering judgement, checked against two real songs by measurement only. They need blind listening tests on varied recordings. The main close mic is simply the first one, not the best-sounding one.
