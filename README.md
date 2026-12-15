# Coco StyleCard

Turn a reference image into a color palette, an editable style card and a prompt you can reuse with a different subject.

**No sign-in, model or API key is needed to get started.** Coco StyleCard measures colors from image pixels. You can write the style description yourself or ask a vision model to describe the light, texture and technique.

[Quick start](#quick-start) · [Docker and API](#personal-server-and-api) · [Command line](#command-line) · [How it works](#how-it-works) · [License](#license)

You can use your results commercially. Selling the software, charging for access or integrating it into a commercial offering requires [written permission](#license).

## Demo

![Coco StyleCard walkthrough: open a sample, change the palette size, inspect pixels, write a style and export a card](docs/demo.gif)

Choose **Try a sample image** to follow along. The five swatches come from the illustration; the style notes in this demo were entered by hand. No model was called.

[Reference image](docs/sunset.png) · [Exported PNG](docs/tidal-light.png) · [Exported JSON](docs/tidal-light.json) · [Full-size desktop screenshot](docs/screenshot.png)

## Features

- **Measured swatches.** Each automatic HEX value comes from a sampled pixel. OKLab clustering estimates how much of the image it represents.
- **Image measurements.** See brightness, contrast, saturation, warm/cool balance and tonal distribution alongside your palette.
- **Editable cards.** Pick colors with the eyedropper, drag to reorder, rename roles and save cards in browser history. While a model is running, editing pauses. Choose **Cancel** to resume editing the current card.
- **Optional AI.** Give your vision model the measured palette and image statistics. The app checks its color choices against the image.
- **English and Chinese.** Switch the interface without reloading. Choose the model output language separately, including a bilingual prompt option.
- **Multiple formats.** Copy prompt text or CSS variables, download PNG and JSON, or process a folder from the CLI.

## Palettes from public-domain paintings

These are automatic palettes from the local Python analyzer. Look for the warm accent in Monet's *Impression, Sunrise*: the sun accounts for roughly 0.2% of the sampled image. The selected swatches are representative, so their percentages need not add up to 100%.

![Palettes extracted from four public-domain paintings](docs/palettes.png)

## Quick start

For the desktop app, install Python 3.10 or newer and download or clone this repository. For a server, skip to [Docker and API](#personal-server-and-api).

- **Windows:** double-click `start.bat`.
- **macOS / Linux:** run `./start.sh`.

On first run the launcher creates a `.venv`, installs NumPy, Pillow and headless OpenCV, and opens the workspace at <http://127.0.0.1:5178> (or the next free port). Drop in an image, paste it from the clipboard or try the built-in sample.

The interface follows your browser language on first use. The globe button in the top bar switches between English and Simplified Chinese and remembers your preference in this browser.

To set it up by hand:

```bash
git clone https://github.com/cocojojo5213/coco-stylecard.git
cd coco-stylecard
python -m venv .venv
source .venv/bin/activate        # Windows: .venv\Scripts\activate
pip install -r requirements.txt
python -m stylecard              # starts the web UI and opens the browser
```

Run `python -m pip install .` to install the `coco-stylecard` command. The `stylecard` command, Python module, saved settings and browser history keep their original names for compatibility.

> On Windows, if `python` opens the Microsoft Store, use the Python launcher `py` instead (`py -m venv .venv`). You can also turn off the `python.exe` and `python3.exe` entries under *Settings → Apps → Advanced app settings → App execution aliases*.

## Personal server and API

See [Agent integration](docs/agents.md) for a dedicated API-only instance, offline-only tokens, batch and joint requests, and the optional MCP bridge.

Run this from the repository root with Docker Compose v2. No `.env` file, password or token is required by default.

```bash
docker compose up -d --build
```

Open <http://127.0.0.1:8000> on the Docker host, or send the included sample to the API without opening a browser:

```bash
curl -H "Content-Type: image/png" --data-binary "@docs/sunset.png" \
  "http://127.0.0.1:8000/v1/palette?count=5&language=en"
```

`POST /v1/palette` measures colors without a model. `POST /v1/extract` calls the server's vision model. Both return JSON by default or a PNG with `format=png`. The **API** button offers copyable examples and the OpenAPI schema.

**Keep the workspace private.** Compose publishes to loopback only. Anyone who can reach the web UI can use the configured model. The optional `STYLECARD_API_TOKEN` protects only `/v1/*`, not the workspace.

[Remote access, API examples and limits](docs/hosting.md)

## Configure a vision model

To use **Extract style**, choose a model that accepts images. On desktop, open **Settings** to select a provider, enter the base URL and API key if needed, then choose **List models** or enter a model ID. In hosted mode, configure these options [on the server](docs/hosting.md#optional-settings).

```bash
coco-stylecard config --lang en          # show settings with the key masked
coco-stylecard config --help             # available provider options
```

| Service | `--provider` | Base URL |
| --- | --- | --- |
| OpenAI | `openai` | `https://api.openai.com/v1` (default) |
| Any OpenAI-compatible API | `openai` | the service's API root (bare hosts get `/v1` automatically; custom paths are preserved) |
| Ollama on this machine | `openai` | `http://127.0.0.1:11434/v1` (no key needed) |
| Anthropic | `anthropic` | `https://api.anthropic.com` (default) |
| Google Gemini | `gemini` | `https://generativelanguage.googleapis.com` (default) |

Desktop settings are stored in `%APPDATA%\stylecard\config.json` on Windows and in `~/.config/stylecard/config.json` elsewhere. The environment variables `STYLECARD_PROVIDER`, `STYLECARD_BASE_URL`, `STYLECARD_API_KEY` and `STYLECARD_MODEL` override the saved values. `HTTPS_PROXY` and the Windows system proxy are respected.

If a model rejects the `temperature` parameter, Coco StyleCard retries once without it. It also retries a transient HTTP 502, 503 or 504 once.

## Command line

If you did not install the command, replace `coco-stylecard` with `python -m stylecard`.

```bash
coco-stylecard palette docs/sunset.png -l en             # offline palette and measurements
coco-stylecard palette refs/ -l en --card out/           # export a folder of palette PNGs
coco-stylecard palette photo.jpg -n 5 -l en --json       # five colors if available, as JSON
coco-stylecard extract photo.jpg -l en                   # style card from your vision model
coco-stylecard extract refs/ -l bilingual -o out/        # batch: write JSON and PNG
coco-stylecard extract photo.jpg -l en -d "focus on the lighting"
coco-stylecard serve --port 5178                         # local web UI without opening a browser
```

Run `coco-stylecard <command> -h` to see every option. With `--card` or `--out` and no directory, outputs go next to the input. Names shared by several images in one batch get numbered suffixes. A bad image is reported on stderr without stopping the rest of the batch; the exit code is 1 if any image failed.

Folder scans skip names ending in `.palette.png` and `.stylecard.png`, including in subfolders. Pass a card's path explicitly to analyze it. Text and JSON palette requests skip preview generation unless you also request a PNG.

## Fine accents and regions

Enable **Fine accents** before opening a file or selecting an area. Use **Select area** and drag to create a new PNG reference from the displayed pixels. Save edits first. **Full image** reloads the original. For a reproducible crop, use the CLI or API with coordinates after EXIF rotation, excluding the right and bottom edges.

```bash
coco-stylecard palette docs/sunset.png --detail --box 10 10 1100 800 --json
```

Both CLI commands accept these flags. Both /v1 endpoints accept `?detail=true&box=10,10,1100,800`. Detail mode samples up to 518,400 pixels with 28 initial clusters. Vivid or bright clusters can qualify from 0.03% area. Detail mode weights chromatic differences more heavily, retains up to 28 candidates and uses local contrast to rank accents and highlights. A second concentrated hue can appear as a focal swatch. Standard mode keeps its previous palette selection. Detection depends on sampling and contrast. Summary JSON also includes center and border colors and five bands per axis from a 128×128 nearest-pixel grid. Empty bands are null. The gradient buttons interpolate these bands for CSS.

## Output

The **Copy prompt** action combines the style prefix and palette. Here is the result from the [demo card](docs/tidal-light.json):

```text
Layered screen print, crisp silhouettes, broad shapes in muted teal and warm ivory, one vermilion accent, fine paper grain
Color palette: main #F4E7C7, secondary #568486, secondary 2 #ADC5B8, shadow #183948, accent #DE7041
```

The exported JSON contains these fields when available:

| Field | Meaning |
| --- | --- |
| `name` | Short style name |
| `category` | Photography, 2D illustration and animation, 3D / CG or mixed media |
| `subcategory` | Technique or genre |
| `descriptor` | What in the image supports the description |
| `suitableFor` | Subjects that suit the style |
| `variation` | One variation that keeps the core of the style |
| `prefix` | Comma-separated prompt phrases (`prefix_en` holds the English version in bilingual mode) |
| `palette` | `[{ "role", "hex", "share" }]`, where `share` estimates the fraction of visible pixels represented by that color, not the frequency of that exact HEX |

In the web UI, **Output language** selects the language for the next extraction. On the CLI and API, `zh` is the default, `en` selects English, and `bilingual` for style extraction requests Chinese text plus an English prefix. Changing the interface language does not translate text you entered.

If the bilingual reply omits the English prefix, Coco StyleCard asks the model to repair the response once. An incomplete second response produces an error.

When you enter or sample a candidate's exact HEX, the card shows the same cluster share as the automatic palette. For other colors the estimate includes sampled histogram bins within 0.05 OKLab distance. These estimates can overlap.

## Portrait measurements

Check **Fine accents + portrait** before loading a photo, then open **Composition and detail**. The cyan box and eye estimates are independent of numbered contrast peaks. Compare the face’s shadow, midtone and highlight samples with the cheek, eye, mouth and surrounding regions. The global palette stays separate.

Desktop launchers and server installs include OpenCV. For the standalone CLI use `pip install ".[portrait]"` and `--detail`. The bundled [YuNet weights](https://github.com/opencv/opencv_zoo/tree/main/models/face_detection_yunet) are [MIT licensed](stylecard/models/LICENSE). Detection runs locally without network access. The optional vision provider still receives the reference when you request model-based extraction.

### Optional person segmentation

On platforms with LiteRT wheels, run `pip install ".[segmentation]"` (include the server extra for hosting), then `python -m stylecard.segmentation` once to download and verify the 16 MB MediaPipe Selfie Multiclass model. Restart the app. Analysis runs offline. For containers, mount the file read-only and set `STYLECARD_SEGMENT_MODEL` to its path. Without this setup, fine mode retains the existing face detector when OpenCV is installed.

Fine mode estimates background, hair, face skin, body skin and clothing separately, even when no face box is available. It can reject a face candidate on background when it finds face pixels elsewhere. These estimates can mix people, clothing and props, especially on illustrations and small subjects.

### Visual study and optional pose (1.7)

After installing segmentation, run `python -m stylecard.pose` once and restart to enable the [MediaPipe Pose Lite](https://storage.googleapis.com/mediapipe-models/pose_landmarker/pose_landmarker_lite/float16/1/pose_landmarker_lite.task) landmark model. The installer verifies the archive and extracted file. For containers, mount the extracted file and set `STYLECARD_POSE_MODEL` to its path. Neither model is fetched during analysis.

Load a new reference with **Fine accents + portrait** enabled. Open **Composition and detail** to compare regional accents, tonal separation, sharpness and clothing panels. With both models available, a candidate subject mask can separate companions from the main figure. Masks can omit limbs or include nearby objects. Check the review messages before reusing a reading. See [agent field definitions](docs/agents.md#visual-study-17) for the optional JSON measurements and fallback behavior.

## Composition and detail

Open **Composition and detail** under image measurements to inspect a nine-cell map of brightness and local contrast. It also shows where highlights, shadows, vivid colors and detail concentrate. A color gets a location label when at least half of its matching samples fall in one cell. Spread means no cell reaches half.

These [spatial measurements](docs/agents.md#spatial-measurements-visual-schema-1) appear in JSON as visual, including in CLI palette output. They also accompany the image when you request style extraction. Use them as evidence alongside the image. A low-contrast region might be empty sky or a smooth surface.

### Finding small focal details

Expand **Composition and detail** for a numbered overlay of up to five local contrast peaks. Each image in a joint analysis has its own map. Look for small light sources, eye reflections or edges interrupting an otherwise quiet area. The position marks indicate contrast, not semantic importance. A perfectly flat image has no marks.

Use **Fine accents** before opening the reference to let these signals influence automatic color selection. The mirror correlation and line angles are composition cues. Microcontrast and local bright spots provide evidence for texture and reflection descriptions. No particular material is inferred from these numbers alone.

## Reusing a style without copying the subject

**Color relationships** compares the suggested colors with the dominant swatch. For instance, a small warm accent against a gray field can transfer to a new subject even when the original sun or lamp is gone. The measured palette stays available. If a vivid color appears almost exclusively in several corners, review the warning before choosing **Apply filtered palette**. Real decorative details can trigger the warning too.

For a single watermark, border or caption, save any edits first. Choose **Exclude area** and drag across it. Repeat for additional marks. This creates a new transparent PNG reference. **Full image** reloads the original. Masks do not alter the source file. JPEG previews sent for extraction show excluded areas in white.

```bash
coco-stylecard palette docs/sunset.png --exclude 0 0 120 60 --exclude 1200 840 1320 900 --json
```

Coordinates refer to the oriented original before cropping. Both single-image commands accept repeated exclusions. For the HTTP and MCP formats see [agent integration](docs/agents.md#style-evidence).

In **Style breakdown**, review region roles, possible overlays, color strategy, what to preserve and which elements belong only to the reference. These fields depend on the vision model and can also be edited by hand. The detailed prompt adds the color strategy and preservation guidance. Source-only observations stay in the card for review.

## Joint extraction

Choose **Combine 2–4 images** or run `coco-stylecard extract first.jpg second.jpg --joint --json`. Each image fits inside a 768 px square. The palette measures visible pixels across the grid, so larger filled areas have more weight. Extract style sends separate padded JPEGs in one model request. Use a provider that supports multiple images. The prompt asks for shared traits in the prefix and per-image differences in `differences`.

The editable **Style breakdown** includes composition, lighting, texture, technique, perspective and transfer guidance when supplied by the model. JSON exports keep these fields.

## Card library

Use ◐ to switch themes. In History, search by name, tags, category, prompt or HEX. Star favorites and choose Compare on up to three cards. Favorites follow the same 30-entry retention limit. Use Save a copy before editing a saved version. Apply JSON opens an exported card as a new draft on the current reference and recalculates coverage. Save unsaved edits first.

Use **Apply** in History to reuse a saved style on the open image. **Export matching cards** saves the current search results as a portable JSON collection without image data. Open a reference and use **Apply JSON** to choose one of those cards. Choose style only, style with palette or detailed text in the prompt panel. Detailed text includes the original notes in their saved language.

Use **Save reference** to keep the exact PNG generated by a crop or joint analysis. Reattach that file to resume the same analysis after a reload.

## Restoring a saved card

History keeps up to 30 cards, their measurements, thumbnails and a SHA-256 fingerprint of each original in this browser. The open tab also keeps up to 64 MiB of original files in memory. Reloading the page releases those files.

When only the thumbnail is available, you can still edit the card and export it. PNG exports use the thumbnail with the saved measurements. Choose **Attach original** to restore the full image for pixel sampling, palette resets and model extraction without losing your edits. New cards require the same file bytes. For older cards without a fingerprint, the app checks the saved candidate colors and their shares.

## How it works

1. **Sampling.** Pixels with alpha below 128 are excluded first. Up to 129,600 unblended pixels are sampled deterministically across the image, so a fine black-and-white pattern is not averaged into gray. The pixels go into a 15-bit histogram (5 bits per channel).
2. **Clustering.** Weighted k-means runs in OKLab. It is seeded with k-means++ on the square root of each bin's count, so small but distinct regions get a cluster of their own. Clusters closer than ΔE 0.04 are then merged. Each bin retains a real sample near its mean; the final swatch uses the nearest such sample in the cluster.
3. **Accents.** For a small saturated cluster, the most saturated 40% of its pixels guide the choice of swatch, because small bright spots are perceived at their peak color.
4. **Roles.** Roles are assigned in priority order: main, secondary, accent, shadow, highlight. A color qualifies as an accent through high chroma or through clear hue contrast with the image's dominant tint. In auto mode, extra colors are added one at a time, each chosen to reduce the area-weighted ΔE between the image and the palette as much as possible. Adding stops once the palette represents the image well.
5. **Measurements.**
   - Brightness is the mean OKLab L.
   - Contrast is the spread of L between the 5th and 95th percentiles.
   - Saturation is the mean chroma.
   - Warm/cool is the hue balance weighted by chroma.
   - The tonal distribution gives the shares of shadows, midtones and highlights.
6. **Style card.**
   - **Input:** the model receives a JPEG of at most 1536 px, the measurements, and candidate colors labeled C1…Cn. It has to pick its palette from these candidates.
   - **Parsing:** replies are parsed tolerantly. An unusable reply is sent back to the model once for repair.
   - **Color check:** each color is mapped to an exact candidate HEX, a candidate ID, the nearest candidate within ΔE 0.1, or an observed color in the histogram. Unmatched colors and duplicates are dropped. If a fixed count was requested, missing slots are filled from measured candidates, never invented.

## Privacy and security

- The local launcher binds to `127.0.0.1` and rejects foreign hosts and origins. Local palette analysis stays on your computer.
- In hosted mode, images go to your own server for analysis. The service does not write uploads to disk or read the desktop configuration. The model key stays on the server.
- Only an explicit style extraction sends an image to the configured model. History does not persist full original files. See [Restoring a saved card](#restoring-a-saved-card).

## Development

```bash
python -m pip install ".[server,test]"
python -m unittest discover -s tests -t .
```

Local mode needs only NumPy and Pillow. The optional server extra adds FastAPI and Uvicorn. The web UI is plain HTML, CSS and JavaScript without a build step. Tests use a local simulated model provider.

To run the optional browser tests, install Playwright and Chromium. If you already have a compatible browser, set `STYLECARD_TEST_BROWSER` to its executable path and skip the Chromium download.

```bash
python -m pip install playwright
python -m playwright install chromium
python -m tests.browser
```

## Credits

The sample images are public-domain works from Wikimedia Commons:

- [*The Great Wave off Kanagawa*](https://commons.wikimedia.org/wiki/File:Tsunami_by_hokusai_19th_century.jpg), Katsushika Hokusai, c. 1831
- [*Impression, Sunrise*](https://commons.wikimedia.org/wiki/File:Claude_Monet,_Impression,_soleil_levant.jpg), Claude Monet, 1872
- [*Girl with a Pearl Earring*](https://commons.wikimedia.org/wiki/File:1665_Girl_with_a_Pearl_Earring.jpg), Johannes Vermeer, c. 1665
- [*Sudden Shower over Shin-Ōhashi Bridge and Atake*](https://commons.wikimedia.org/wiki/File:Hiroshige,_Sudden_shower_over_Shin-%C5%8Chashi_bridge_and_Atake,_1857.jpg), Utagawa Hiroshige, 1857

## License

Starting with version 0.2.0, Coco StyleCard is **source-available** under the [Coco StyleCard Source-Available License 1.0](LICENSE).

| Example | Permission |
| --- | --- |
| Study, modify or self-host the tool for yourself or your team's internal workflow | Free |
| Share a noncommercial fork at no charge | Include the license and copyright notices |
| Charge a client for a design or use exported palettes, prompts, CSS or cards in a commercial product | Allowed without fees or credit to Coco StyleCard |
| Sell a renamed copy, run a paid website or API, or integrate the software into a commercial app or service | Prior written permission required |

For example, you can sell a brand palette you designed with Coco StyleCard. To sell customers access to the palette generator itself, [contact cocojojo5213 about a commercial license](https://github.com/cocojojo5213/coco-stylecard/issues/new?title=Commercial%20licensing%20inquiry). GitHub issues are public, so leave out confidential information.

Rights in third-party images and model provider terms still apply. The new license does not revoke MIT permissions for earlier versions through 0.1.0.

## Acknowledgments

Thank you to the [Linux.do](https://linux.do/) community for your support.
