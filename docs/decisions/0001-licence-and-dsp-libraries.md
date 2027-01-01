# 1. Licence and audio libraries

**Decision:** the project is GPL-3.0-or-later and does all its audio processing in its own code. (Until version 0.2 the reverb came from Pedalboard.)

- The GPL was chosen while Pedalboard (GPLv3) was shipped. That library is gone since version 0.3: `dsp/spatial.py` now makes its own room, with a dense tail that has no pitch of its own.
- EQ, compression, limiting, reverb and metering are our own code on NumPy, SciPy and Numba. Pedalboard's high-pass is 6 dB per octave, its compressor has no knee or sidechain filter, and its standard limiter adds make-up gain and clips.
- The limiter measures true peak with 4x oversampling and adds no delay.
- Essentia (AGPL, no Windows wheels), librosa (large dependency tree) and FFmpeg (not needed for WAV, FLAC or AIFF) are left out.

**If MIT matters later:** nothing in the audio code stands in the way any more. Check the remaining dependencies, libsndfile (LGPL) first.
