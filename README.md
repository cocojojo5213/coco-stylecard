# StyleCard

Extract a reusable visual style and a pixel-accurate color palette from any reference image, ready to paste into image-generation prompts.

![StyleCard web UI](docs/screenshot.png)

If you ask a vision model which colors are in an image, you get hex codes it guesses. StyleCard measures the colors from the pixels first. The model then does what it is good at, describing the style, and its palette is restricted to colors that actually exist in the image.

## Features

- **Pixel-accurate palettes.** Colors are clustered in the perceptual OKLab space and each one comes with its share of the image. Small accents survive, such as Monet's sun covering 0.3% of the canvas. This part runs offline and needs no model.
- **Objective measurements.** Brightness, contrast, saturation, warm/cool balance and tonal distribution are computed from the pixels.
- **Style cards from your own vision model.** The model writes a style name, category, observations, suitable subjects, a variation idea and a prompt prefix. It receives the measurements and the measured candidate colors, and every color it returns is checked against the image.
- **Bring your own model.** StyleCard works with OpenAI-compatible APIs (OpenAI, OpenRouter, Qwen, Doubao, GLM, SiliconFlow, a local Ollama or LM Studio, and others), Anthropic Claude and Google Gemini.
- **Exports.** You can export prompt text (Chinese or English), JSON, CSS variables or a palette card PNG.
- **Web UI and CLI.** The web UI has an eyedropper, an editable palette and a history. The CLI processes whole folders.
- **Local by design.** The server listens on 127.0.0.1 only. Images are sent to a model only when you ask for a style card.

## Palettes from public-domain paintings

These palettes were produced locally with `stylecard palette`, with no model involved. Note the small accents that were kept: Monet's sun, the blue turban in Vermeer's portrait and the red seal on Hiroshige's print.

![Palettes extracted from four public-domain paintings](docs/palettes.png)

## Quick start

You need Python 3.10 or newer.

- **Windows:** double-click `start.bat`.
- **macOS / Linux:** run `./start.sh`.

On the first run the launcher creates a `.venv`, installs numpy and Pillow, and then opens the web UI at <http://127.0.0.1:5178>.

To set it up by hand:

```bash
git clone https://github.com/cocojojo5213/stylecard.git
cd stylecard
python -m venv .venv
source .venv/bin/activate        # Windows: .venv\Scripts\activate
pip install -r requirements.txt
python -m stylecard              # starts the web UI and opens the browser
```

Run `pip install .` if you want a `stylecard` command on your PATH.

> On Windows, if `python` opens the Microsoft Store, use the Python launcher `py` instead (`py -m venv .venv`). You can also turn off the `python.exe` and `python3.exe` entries under *Settings → Apps → Advanced app settings → App execution aliases*.

## Configure a vision model

Palettes and measurements work without a model. To get style cards, open **设置 (Settings)** in the web UI or use the CLI:

```bash
stylecard config --provider openai --base-url https://api.openai.com/v1 --model <vision-model> --api-key <key>
stylecard config            # show the current settings (the key is masked)
```

| Service | `--provider` | Base URL |
| --- | --- | --- |
| OpenAI | `openai` | `https://api.openai.com/v1` (default) |
| Any OpenAI-compatible API | `openai` | the service's `/v1` endpoint |
| Ollama on this machine | `openai` | `http://127.0.0.1:11434/v1` (no key needed) |
| Anthropic | `anthropic` | `https://api.anthropic.com` (default) |
| Google Gemini | `gemini` | `https://generativelanguage.googleapis.com` (default) |

The model must accept image input.

Settings are stored in `%APPDATA%\stylecard\config.json` on Windows and in `~/.config/stylecard/config.json` elsewhere. The environment variables `STYLECARD_PROVIDER`, `STYLECARD_BASE_URL`, `STYLECARD_API_KEY` and `STYLECARD_MODEL` override the saved values. `HTTPS_PROXY` and the Windows system proxy are respected.

If a model rejects the `temperature` parameter, StyleCard retries once without it. Some reasoning models behave this way.

## Command line

If StyleCard is not installed as a command, use `python -m stylecard` instead of `stylecard`.

```bash
stylecard palette photo.jpg                     # palette and measurements, fully offline
stylecard palette refs/ --card out/             # palette card PNGs for a whole folder
stylecard palette photo.jpg -n 5 --json         # exactly five colors, as JSON
stylecard extract photo.jpg                     # style card from your vision model
stylecard extract refs/ -l bilingual -o out/    # batch: writes <name>.stylecard.json and .png
stylecard extract photo.jpg -d "rainy street portrait, focus on the lighting"
stylecard serve --port 5178                     # web UI without opening a browser
```

Run `stylecard <command> -h` to see every option.

## Output

The prompt to paste into an image model is the style prefix followed by the palette:

```text
<style prefix>
色卡：主色 #F6EED5、辅助色 #244160、辅助色 2 #CDD8CA、…
```

In English mode the second line is `Color palette: …`.

The exported JSON contains these fields:

| Field | Meaning |
| --- | --- |
| `name` | Short style name |
| `category` | One of `真人摄影` (photography), `2D 绘制与动画` (2D illustration and animation), `3D / CG` or `特殊与混合媒介` (special and mixed media) |
| `subcategory` | Technique or genre |
| `descriptor` | What in the image supports the description |
| `suitableFor` | Subjects that suit the style |
| `variation` | One variation that keeps the core of the style |
| `prefix` | Comma-separated prompt phrases (`prefix_en` holds the English version in bilingual mode) |
| `palette` | `[{ "role", "hex", "share" }]`, where `share` is the fraction of the image covered by that color |

Output language is set with `--lang` / 输出语言: `zh` (default), `en`, or `bilingual` (Chinese text plus an English prefix).

## How it works

1. **Sampling.** The image is downscaled to 360 px with a box filter, which averages areas and creates no new colors along edges. The pixels go into a 15-bit histogram (5 bits per channel).
2. **Clustering.** Weighted k-means runs in OKLab. It is seeded with k-means++ on the square root of each bin's count, so small but distinct regions get a cluster of their own. Clusters closer than ΔE 0.04 are then merged.
3. **Accents.** A small saturated cluster is represented by its most saturated 40% of pixels, because small bright spots are perceived at their peak color.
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
   - **Color check:** every returned color is mapped, in this order, to an exact candidate, to the nearest candidate within ΔE 0.1, or to a color found in the image's histogram. A color that matches none of these is dropped.

## Privacy and security

- The server binds to `127.0.0.1` and rejects requests with a foreign `Host` or `Origin`, so other websites cannot use your saved key.
- The API key stays in your user config directory and is never sent to the browser.
- Images leave your machine only when you request a style card, and they go only to the model you configured.

## Development

```bash
python -m unittest discover -s tests -t .
```

The runtime dependencies are numpy and Pillow. The server and the model clients use only the Python standard library. The web UI is plain HTML, CSS and JavaScript without a build step.

The web UI text is currently in Chinese. CLI help is in English.

## Credits

The sample images are public-domain works from Wikimedia Commons:

- [*The Great Wave off Kanagawa*](https://commons.wikimedia.org/wiki/File:Tsunami_by_hokusai_19th_century.jpg), Katsushika Hokusai, c. 1831
- [*Impression, Sunrise*](https://commons.wikimedia.org/wiki/File:Claude_Monet,_Impression,_soleil_levant.jpg), Claude Monet, 1872
- [*Girl with a Pearl Earring*](https://commons.wikimedia.org/wiki/File:1665_Girl_with_a_Pearl_Earring.jpg), Johannes Vermeer, c. 1665
- [*Sudden Shower over Shin-Ōhashi Bridge and Atake*](https://commons.wikimedia.org/wiki/File:Hiroshige,_Sudden_shower_over_Shin-%C5%8Chashi_bridge_and_Atake,_1857.jpg), Utagawa Hiroshige, 1857

## License

[MIT](LICENSE)
