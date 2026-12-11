"""guillaumemeyer/watermarks-remover, vendored (MIT, see LICENSE in this folder).

Source:  https://github.com/guillaumemeyer/watermarks-remover
Commit:  c88e396a49cc95633d8c88fc94552fbb31237653 (2026-12-05)
Files:   service/scripts/image_meta.py -> image_meta.py (one import line adapted)
         service/scripts/common.py     -> common.py     (unchanged)
         LICENSE                       -> LICENSE       (unchanged)

This __init__.py is scrub's own file, not upstream's. scrub calls only the stdlib parsers
(detect_format, strip_*, inspect_*) through scrub/pixel/wr.py; the optional exiftool, c2patool,
SynthID and CtrlRegen paths in image_meta.py are never called by scrub.
Importing common.py reconfigures sys.stdin/stdout/stderr to UTF-8 (upstream behaviour);
scrub/pixel/wr.py puts the streams back as they were right after the import.
"""
