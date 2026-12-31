# Third-Party Notices

Code, templates, and documentation in `chapter-to-lecture` are licensed under the [MIT License](LICENSE).

## Bundled Static TrueType Fonts (`assets/fonts/`)

The bundled static TrueType font files in `assets/fonts/` are licensed under the **SIL Open Font License 1.1 (OFL-1.1)**. Complete upstream license texts are included alongside the font files:

- **Computer Modern Unicode Serif** (`cmunrm.ttf`, `cmunbx.ttf`, `cmunti.ttf`, `cmunbi.ttf`) — [assets/fonts/OFL-CMU.txt](assets/fonts/OFL-CMU.txt)
- **Inter** (`Inter-Regular.ttf`, `Inter-Medium.ttf`, `Inter-SemiBold.ttf`, `Inter-Bold.ttf`, `Inter-Italic.ttf`) — [assets/fonts/OFL-Inter.txt](assets/fonts/OFL-Inter.txt)
- **JetBrains Mono NL** (`JetBrainsMonoNL-Regular.ttf`, `JetBrainsMonoNL-Medium.ttf`, `JetBrainsMonoNL-Bold.ttf`, `JetBrainsMonoNL-Italic.ttf`) — [assets/fonts/OFL-JetBrainsMono.txt](assets/fonts/OFL-JetBrainsMono.txt)

## Bundled Vector Icon Paths (`assets/icons/`)

The curated stroke-only vector icon path definitions in `assets/icons/lucide_paths.json` are derived from **Lucide Icons** and are distributed under the **ISC License** (Copyright (c) 2026 Lucide Icons and Contributors; portions derived from Feather, Copyright (c) 2013-present Cole Bemis, under the MIT License). The complete upstream license text is included alongside the icon bundle:

- **Lucide Icons** (`assets/icons/lucide_paths.json`) — [assets/icons/LICENSE-Lucide-ISC.txt](assets/icons/LICENSE-Lucide-ISC.txt)

## Bundled Ambient Canvases & Procedural Micro-SFX (`assets/backgrounds/`, `assets/sfx/`)

All 4 obsidian ambient mood backdrops (`assets/backgrounds/obsidian_{curiosity,build,derivation,resolution}.png`) and all 8 D-minor procedural micro-SFX audio cues (`assets/sfx/*.wav`) are original assets deterministically synthesized by `skills/chapter-to-lecture/scripts/build_tier1_assets.py` and released under this repository's [MIT License](LICENSE).

## Runtime Dependencies

Python dependencies declared in `pyproject.toml` are installed at runtime via `uv` under their respective open-source licenses. No third-party background music or AGPL dependencies are bundled or required.
