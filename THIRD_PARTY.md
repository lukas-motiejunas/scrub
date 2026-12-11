# Third-party software in scrub

scrub is MIT (see [LICENSE](LICENSE)). It includes, installs or downloads the projects below.
Each keeps its own licence.

| Project | How scrub uses it | Version / commit | Licence |
| --- | --- | --- | --- |
| [guillaumemeyer/watermarks-remover](https://github.com/guillaumemeyer/watermarks-remover) | **Vendored** in `src/scrub/vendor/watermarks_remover/`: `service/scripts/image_meta.py` and `service/scripts/common.py`, called as code (the `metadata` backend of `[media] pixel = "wmr"`) | commit `c88e396a49cc95633d8c88fc94552fbb31237653` (2026-12-05) | MIT, copy in `src/scrub/vendor/watermarks_remover/LICENSE` |
| [wiltodelta/remove-ai-watermarks](https://github.com/wiltodelta/remove-ai-watermarks) | **Optional extra** `scrub[wmr]` installs `remove-ai-watermarks[visible]` from PyPI into scrub's own environment; called as a library (the `visible` backend with `visible_engine = "raiw"`, and `--verify`) | `>=0.90.0` (uv.lock pins 0.90.0) | Apache-2.0 (its licence ships inside the installed package) |
| [froggeric/gemini-watermark-and-synthid-remover](https://github.com/froggeric/gemini-watermark-and-synthid-remover) | **Downloaded on first use** (only when `[wmr]` enables it) into `~/.scrub/cache/gwr/1.17.1/<platform>/`: the prebuilt release binary, SHA256-pinned in `src/scrub/pixel/gwr.py` and verified before every run | release `v1.17.1` assets `wmr-windows-x86_64.zip`, `wmr-linux-x86_64.tar.gz` | MIT; its bundled third-party components are listed in the release's `LICENSE-THIRD-PARTY.md` |

Local changes to vendored files are marked in the code with `# scrub: local change (upstream
<file>)`. There is exactly one: the `from common import (` line of `image_meta.py` became
`from .common import (` so the module imports inside scrub's package.

The SynthID regeneration models that gwr can download (about 7.3 GB, from
huggingface.co/froggeric/wmr) are never fetched by scrub unless `[wmr] allow_model_download =
true`; otherwise every gwr call gets `--regen-no-download`.
