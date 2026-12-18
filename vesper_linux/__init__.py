"""Vesper for Linux: a floating voice companion for the sessions Agent Player tracks.

The Mac app (mac/Vesper) is native Swift. This is its Linux counterpart in Python and Qt:
the same server (/api/vesper/ask answers, /api/focus and /api/back move you around), with
speech in through Deepgram or an offline Whisper model and speech out through ElevenLabs,
Deepgram Aura or espeak-ng.
"""
