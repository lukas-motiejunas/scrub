"""The pixel lane of `scrub media` (`[media] pixel = "reencode" | "wmr"`) and scrub's cache.

settings.py  the [reencode] and [wmr] tables
pipeline.py  one image through the configured steps, with its checks
reencode.py  Pillow: decode, optional resize and noise, save again
wr.py        the vendored watermarks-remover (AI/C2PA metadata), called as code
raiw.py      remove-ai-watermarks (the scrub[wmr] extra): visible marks, `identify`
gwr.py       the pinned gwr release binary: visible marks, SynthID regeneration, `detect`
cache.py     `scrub cache list | fetch | clear` (~/.scrub/cache)
"""
