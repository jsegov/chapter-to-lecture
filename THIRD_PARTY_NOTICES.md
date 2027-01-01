# Third-Party Notices

Code, templates, and documentation in `chapter-to-lecture` are licensed under the [MIT License](LICENSE).

## Bundled Static TrueType Fonts (`assets/fonts/`)

The 25 bundled static TrueType font files in `assets/fonts/` (zero variable `fvar` fonts) are licensed under the **SIL Open Font License 1.1 (OFL-1.1)**. Complete upstream license texts are included alongside the font files:

- **Computer Modern Unicode Serif** (`cmunrm.ttf`, `cmunbx.ttf`, `cmunti.ttf`, `cmunbi.ttf`) — [assets/fonts/OFL-CMU.txt](assets/fonts/OFL-CMU.txt)
- **Inter** (`Inter-Regular.ttf`, `Inter-Medium.ttf`, `Inter-SemiBold.ttf`, `Inter-Bold.ttf`, `Inter-Black.ttf`, `Inter-Italic.ttf`) — [assets/fonts/OFL-Inter.txt](assets/fonts/OFL-Inter.txt)
- **JetBrains Mono NL** (`JetBrainsMonoNL-Regular.ttf`, `JetBrainsMonoNL-Medium.ttf`, `JetBrainsMonoNL-Bold.ttf`, `JetBrainsMonoNL-Italic.ttf`) — [assets/fonts/OFL-JetBrainsMono.txt](assets/fonts/OFL-JetBrainsMono.txt)
- **Source Serif 4** (`SourceSerif4-Regular.ttf`, `SourceSerif4-SemiBold.ttf`, `SourceSerif4-Bold.ttf`, `SourceSerif4-Italic.ttf`) — Copyright 2014–2023 Adobe — [assets/fonts/OFL-SourceSerif4.txt](assets/fonts/OFL-SourceSerif4.txt)
- **IBM Plex Sans** (`IBMPlexSans-Regular.ttf`, `IBMPlexSans-Medium.ttf`, `IBMPlexSans-SemiBold.ttf`, `IBMPlexSans-Bold.ttf`) — Copyright © 2017 IBM Corp. — [assets/fonts/OFL-IBMPlex.txt](assets/fonts/OFL-IBMPlex.txt)
- **IBM Plex Mono** (`IBMPlexMono-Regular.ttf`, `IBMPlexMono-Medium.ttf`, `IBMPlexMono-Bold.ttf`) — Copyright © 2017 IBM Corp. — [assets/fonts/OFL-IBMPlex.txt](assets/fonts/OFL-IBMPlex.txt)

## Bundled Vector Icon Paths (`assets/icons/`)

The curated stroke-only vector icon path definitions in `assets/icons/lucide_paths.json` are derived from **Lucide Icons** and are distributed under the **ISC License** (Copyright (c) 2026 Lucide Icons and Contributors; portions derived from Feather, Copyright (c) 2013-present Cole Bemis, under the MIT License). The complete upstream license text is included alongside the icon bundle:

- **Lucide Icons** (`assets/icons/lucide_paths.json`) — [assets/icons/LICENSE-Lucide-ISC.txt](assets/icons/LICENSE-Lucide-ISC.txt)

## Bundled Ambient Canvases & Procedural Micro-SFX (`assets/backgrounds/`, `assets/sfx/`)

All 12 themed ambient mood backdrops (`assets/backgrounds/{warm_chalkboard,engineering_vellum,editorial_broadsheet}_{curiosity,build,derivation,resolution}.png`) and all 8 D-minor procedural micro-SFX audio cues (`assets/sfx/*.wav`) are original assets deterministically synthesized by `skills/chapter-to-lecture/scripts/build_tier1_assets.py` and released under this repository's [MIT License](LICENSE).

## Bundled Offline WebScene Runtime Libraries (`skills/chapter-to-lecture/assets/vendor/`)

The bundled offline browser runtime libraries in `skills/chapter-to-lecture/assets/vendor/` are strictly OSI-approved **MIT** and **ISC** packages (zero non-OSI libraries such as GSAP, zero CDN requests, and zero Node.js required at user runtime). Complete upstream license texts and SHA-256 checksums are verified via [`skills/chapter-to-lecture/assets/vendor/manifest.json`](skills/chapter-to-lecture/assets/vendor/manifest.json):

- **D3** (`d3` `7.9.2`, `d3/d3.min.js`) — **ISC License** — [skills/chapter-to-lecture/assets/vendor/d3/LICENSE.txt](skills/chapter-to-lecture/assets/vendor/d3/LICENSE.txt)
- **Observable Plot** (`@observablehq/plot` `0.6.19`, `observable-plot/plot.umd.min.js`) — **ISC License** — [skills/chapter-to-lecture/assets/vendor/observable-plot/LICENSE.txt](skills/chapter-to-lecture/assets/vendor/observable-plot/LICENSE.txt)
- **Flubber** (`flubber` `0.4.2`, `flubber/flubber.min.js`) — **MIT License** — [skills/chapter-to-lecture/assets/vendor/flubber/LICENSE.txt](skills/chapter-to-lecture/assets/vendor/flubber/LICENSE.txt)
- **KaTeX** (`katex` `0.19.6`, `katex/katex.min.js`, `katex/katex.min.css`, `katex/fonts/*.woff2`) — **MIT License** — [skills/chapter-to-lecture/assets/vendor/katex/LICENSE.txt](skills/chapter-to-lecture/assets/vendor/katex/LICENSE.txt)
- **Rough.js** (`roughjs` `4.6.6`, `roughjs/rough.js`) — **MIT License** — [skills/chapter-to-lecture/assets/vendor/roughjs/LICENSE.txt](skills/chapter-to-lecture/assets/vendor/roughjs/LICENSE.txt)
- **xterm.js** (`@xterm/xterm` `6.0.0`, `xterm/xterm.js`, `xterm/xterm.css`) — **MIT License** — [skills/chapter-to-lecture/assets/vendor/xterm/LICENSE.txt](skills/chapter-to-lecture/assets/vendor/xterm/LICENSE.txt)
- **Three.js** (`three` `0.188.0`, self-contained ESM bundle `three/three.module.js`) — **MIT License** — [skills/chapter-to-lecture/assets/vendor/three/LICENSE.txt](skills/chapter-to-lecture/assets/vendor/three/LICENSE.txt)
- **WebLectureKit** (`ctl/web_lecture_kit.js`) — first-party deterministic WebScene runtime released under this repository's [MIT License](LICENSE) ([skills/chapter-to-lecture/assets/vendor/ctl/LICENSE.txt](skills/chapter-to-lecture/assets/vendor/ctl/LICENSE.txt))

## Runtime Dependencies

Python dependencies declared in `pyproject.toml` are installed at runtime via `uv` under their respective open-source licenses. No third-party background music or AGPL dependencies are bundled or required.
