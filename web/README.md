# BeatStitch website

A static, single-page site with no build step and no third-party requests. The
demo mix, comparison audio, waveforms and screenshots all come from the app.

## Preview

Browsers block audio decoding on pages opened from disk, so serve the folder:

```sh
python3 -m http.server 8000 --directory web
```

Then open http://localhost:8000.

## Rebuild the media

From the repository root, with the app's environment (FFmpeg and Rubber Band on PATH):

```sh
.venv/bin/python web/tools/build_media.py
QT_QPA_PLATFORM=offscreen QT_SCALE_FACTOR=2 .venv/bin/python web/tools/capture_screens.py
.venv/bin/python web/tools/render_brand.py
```

`build_media.py` renders `tools/demo/demo-mix.djmix` with the real engine, builds
the "Without" comparison (original tempos and keys, hand-aligned first downbeats,
plain crossfade, level-matched), encodes the three listening examples and writes
waveform data, song colors and measured kick offsets to `data/media.js`.
It also renders the original and matched pitch samples with the desktop comparison
engine. Both samples span the same section and share a playback clock on the site.
`capture_screens.py` opens the same project in the app offscreen, using a temporary
data folder, and saves the arrangement, blend editor, Next song and course to `img/`.

The demo project is a 2:52 excerpt of a saved mix of two songs by Marco van Hylckama
Vlieg: Lose Yourself In The Latent Space into Friday Night LFG, with an 8-bar blend
and the second song raised two semitones. The songs are not in the repository, so
both scripts need them at the paths stored in the project. Pass another project to
`build_media.py` to use different songs, then update the song names in `index.html`.

## The logo

The mark is pure CSS (`.mark` in `styles.css`): two masked gradient halves with
grooves, a sheen and a bevel, and two stitch capsules. Sizes come from `--mark-size`;
inside the mark 1cqw is 1% of its width, so every size draws the same geometry, and
marks of 96px or less drop the grooves. The seam angle, gap, hole and stitch distance
are custom properties on `.mark`. The hero record is the same mark, turned by
`app.js`; in the Without version its halves move apart and the stitches let go.

`tools/brand/brand.html` shows the mark at every size when served locally.
`render_brand.py` renders it to `img/favicon.png`, `img/apple-touch-icon.png` and
`img/og.png`, since those can't be CSS.

## Before publishing

The macOS, Windows and Linux cards in the download section link to the installers on
Google Drive (search `data-os` in `index.html`). The hero button takes its label and
link from the matching desktop card. Phones, tablets and unfamiliar platforms
link to the full download list. Check the requirements on all three cards and
update the release notes, checksums, source tag and source archive links. `og:image`,
`og:url` and the canonical link name `beatstitch.ai-created.com`; change them if the domain changes.

`latest.json` tells the app which version is newest and where to download it. For a
release, update it with direct archive URLs, sizes and SHA-256 checksums, and change
the two `data-release` versions in `index.html` to match. For Google Drive, use
`https://drive.usercontent.google.com/download?id=FILE_ID&export=download&confirm=t`
in this feed; the app needs archive bytes rather than a Drive preview page. Verify
that these public links return the expected archive and size before publishing.
