# Agent integration

Use the hosted FastAPI service for HTTP callers. For MCP, run one stdio bridge on the machine that holds the images. Only the server needs provider settings. The desktop launcher does not expose these endpoints.

## Dedicated instance

Copy the [example configuration](../.env.example) to .env. Set STYLECARD_API_ONLY=1 and a private STYLECARD_API_TOKEN. Optionally set a different STYLECARD_PALETTE_TOKEN for agents that only measure pixels. Start with docker compose up -d --build. Keep the existing loopback binding or use the [private hosting instructions](hosting.md). The workspace and internal routes are disabled in this mode. Health and OpenAPI remain readable. Use the offline token for routine analysis, even when a model is configured.

| Operation | Request | Access |
| --- | --- | --- |
| GET /v1/capabilities | No body | Either token |
| POST /v1/palette | Raw image, optional query box=0,0,100,100 and detail=true | Either |
| POST /v1/batch | JSON, 1–4 images in order | Either |
| POST /v1/extract | Raw image | Full, sends image to provider |
| POST /v1/joint | JSON, 2–4 images | Full, sends separate previews to provider |

Check model_ready before requesting a model. It reports availability for the caller, without testing the upstream connection or multi-image support. Model calls can incur charges. Avoid automatic retries after timeouts. The server may already have sent the request.

## HTTP example

Export the selected caller token as STYLECARD_API_TOKEN in the client environment. Run from the repository root with the agent extra installed.

```python
import base64, os
from pathlib import Path
import httpx

base = os.getenv("STYLECARD_SERVER", "http://127.0.0.1:8000")
headers = {"Authorization": "Bearer " + os.environ["STYLECARD_API_TOKEN"]}
with httpx.Client(base_url=base, headers=headers, timeout=60) as client:
    info = client.get("/v1/capabilities").raise_for_status().json()
    images = [{"id": name, "data": base64.b64encode(Path("docs", name).read_bytes()).decode()}
              for name in ["sunset.png", "tidal-light.png"]]
    body = {"images": images, "language": "zh", "detail": True, "count": 5}
    result = client.post("/v1/batch", json=body).raise_for_status().json()
    for row in result["results"]:
        print(row["id"], row["palette"] if row["ok"] else row["error"])
```

Use unique string IDs and plain base64. No URLs or server paths. Each image allows 20 MiB and 24 million pixels. The complete JSON body including base64 allows 28 MiB. Count accepts auto or integers 1–8. Languages are zh, en and bilingual. Set compact to false for raw statistics and candidates. Batch HTTP 200 can contain errors. Inspect failed and each row's ok flag. Retry just the failed inputs after correcting them.

Joint accepts the same images and an optional description up to 1,000 characters. Invalid images stop the whole request before inference. The response contains ids, card, palette, prompt and model metadata. Color shares reflect visible grid area, not equal votes per image. See [joint extraction](../README.md#joint-extraction).

## MCP stdio

Install with python -m pip install ".[agent]" on the client. Configure the MCP host to run the installed coco-stylecard-mcp executable without arguments. Supply environment variables through the host's secret settings.

- STYLECARD_IMAGE_ROOT points to a dedicated local directory of shareable images. Tool paths are relative to this directory.
- STYLECARD_SERVER defaults to http://127.0.0.1:8000. Set it to the private HTTPS origin for a remote service.
- STYLECARD_API_TOKEN holds the caller token, preferably the offline one.
- STYLECARD_ALLOW_MODEL=1 explicitly enables the extract tool. It needs the full token on a dedicated instance.

Start with capabilities, then palettes with {"paths":["first.png","second.jpg"]}. IDs start at "1". Use region_palette with {"path":"first.png","box":[0,0,100,100]} for precise crops. The bridge reads up to 20 MiB total per set. Missing or unreadable local files stop the call before upload. The optional extract tool accepts paths, language, detail and description. It selects joint extraction for multiple paths.

Run python -m tests.mcp_smoke with both server and agent extras installed to verify the stdio exchange against a temporary loopback service.

## Spatial measurements (visual schema 1)

GET /v1/capabilities advertises visual_schema. Read visual[0] on a single result or each batch row. Joint results have one profile per input in the same order, after removing transparent grid padding. For joint images, the palette is shared but positions are local to each tile. Older archived cards may have no profile.

- size gives the analysis width and height, at most 384 pixels on the long side. visible is the fraction passing the alpha threshold of 128 after area reduction. Very thin lines may disappear. Missing measurements are null. If no samples survive, only size, schema, visible and optional colorCells are available.
- grid has nine cells in reading order. luma uses gamma-encoded RGB weights 0.2126, 0.7152 and 0.0722. detail is the average absolute luma difference to visible horizontal and vertical neighbors. Both range from zero to one. These are separate from global OKLab measurements.
- activityCenter, brightCenter, darkCenter and chromaCenter are normalized [x,y] weighted centers from the upper left. Bright and dark weights use luma deviations more than 0.05 above or below the median. Chroma uses RGB channel range exceeding its median by 0.06. Activity sums the local differences at three scales. A centered result can also come from balanced activity at opposite edges.
- quietFraction counts pixels with neighbors and summed activity below 0.045. Quiet areas can include smooth parts of a subject. texture lists mean absolute luma differences at offsets 1, 4 and 16. Compare at similar analysis sizes. These measures alone cannot identify material, focus distance, lens parameters or lighting direction.
- edges.edgeDensity is the fraction of adjacent valid pairs differing by at least 0.08. strongFraction is the share of these reaching 0.22. horizontalFraction counts the share detected across rows, so a horizontal stripe scores high. Diagonal edges contribute to both directions.
- colorCells maps each matched candidate HEX to nine fractions in reading order. Each visible sample on a separate nearest-pixel grid (long side at most 192) votes for its closest candidate within 0.05 OKLab distance. Each color sums to approximately one independently. Use palette share for global coverage. A tiny accent can be absent from this smaller grid. Treat positions as estimates and check the reference before assigning a subject or role.

For example, if a swatch has a share of 0.01 and its third colorCells entry is 1, it represents about 1% of the overall image and all its matched position samples are in the upper right.

## Style evidence

Check `style_evidence` in capabilities. Read `styleEvidence` in analysis or extraction JSON, including each successful batch row.

- `regionHints` contains one entry per reference. Cell numbers run from 1 at top left to 9 at bottom right. Quiet cells have mean adjacent luma change at most 0.015. Detail peaks reach 85% of the maximum when the range is at least 0.01. Bright and dark cells use luma cutoffs of 0.75 and 0.25. These cues describe appearance. Use the model's optional `card.zones` for foreground, background and subject roles.
- `palette` inside the evidence is the filtered recommendation. The top-level palette of an offline measurement still includes all eligible measured colors. An extraction returns the model's validated selection at top level.
- `base` is the dominant recommended HEX. Each entry in `pairs` measures another recommended color relative to that base. Deltas subtract the base in OKLab lightness and chroma. Distance is Euclidean OKLab. Area ratio divides cluster shares. Hue gap is in degrees. A pair is neutral if either chroma is below 0.025 (no hue gap), analogous up to 40°, opposing from 150°, otherwise distinct.
- `suspectedMarks` is a heuristic for small saturated colors concentrated in at least two corners. In a set, a matching interior color in another image keeps the candidate. This is not OCR. One-corner labels may be missed and repeated lights may be flagged. Model-reported overlay colors are listed separately in `modelExcluded` when present. Candidate filtering does not erase pixels or change global measurements.
- Use `card.colorStrategy` and `card.preserve` when adapting a style. Review `card.replace`, `card.artifacts` and `card.zones` for reference-specific content. Avoid concatenating those fields to a generation prompt. Older cards and incomplete model replies can omit these fields.

To omit pixels from measurement and the model preview, pass the query parameter `exclude=0,0,50,20;300,200,320,240` to /v1/palette or /v1/extract (URL-encode as needed). MCP region_palette accepts `"exclude":[[0,0,50,20],[300,200,320,240]]`. Each rectangle is left, top, right, bottom in oriented source pixels, with exclusive right and bottom. The server receives the source file before masking. Pre-mask locally if the server must not receive those pixels.

## Visual saliency

Check `saliency` in capabilities. Every `visual` entry includes `attention`. This is an image processing heuristic on a nearest-pixel grid up to 192 px on the long side. Inputs with too few samples can have missing or null metrics. Tiny details may be missed.

- `peaks` contains up to five high-contrast locations in decreasing score order. Each `xy` is normalized from the top left within its own image. For joint grids, `sheetBox` maps the visible tile back to the sheet in pixels. The score combines OKLab center-surround differences at several scales. It is not a probability. `fineContrast` summarizes neighboring detail. `highlight` indicates a bright peak against a darker surround.
- `mirrorX` correlates lightness with the horizontal reflection, from −1 to 1. A horizontal gradient can be negatively correlated. A high value alone cannot prove intentional symmetry.
- `edgeAngles` describes relative edge strength at 0, 45, 90 and 135 degrees clockwise from horizontal. `axes` lists up to three supported straight-edge directions. Each `span` counts occupied projected pixels in a run relative to the longer image dimension. Check the image before calling a line a compositional guide.
- `brightGlints` is the fraction of visible samples with OKLab L above 0.85 and over 0.12 brighter than the local surround. `microContrast` is mean contrast against a 3×3 neighborhood. Both are appearance cues, not material labels.
- Set `detail=true` to rank measured colors with spatial evidence. In full candidate output, `saliency` is the upper quartile of contrast at nearby color samples, and `focus` measures their concentration around the first three peaks with a floor of 12 samples in the denominator. Both default to zero when unavailable. Joint analysis takes each maximum across tiles. Palette shares still measure color clusters, independent of these scores.

### Portrait measurements

Check `portrait` on the capabilities endpoint and send `detail=true`. Each `visual[i].portrait` is optional. It describes one candidate face, preferring larger detections at the first successful scale. Tight crops, profiles and occlusion can produce missing or inaccurate landmarks. Absence does not imply no person.

- `box` uses normalized left, top, right, bottom within that image. `eyeLine` contains estimated image-left and image-right points. `score` is the detector score.
- `faceTones` gives actual analysis pixels at the 10th, 50th and 90th brightness percentiles inside a central ellipse. Use them for the tonal progression, not as skin labels.
- `cheeks`, `eyeRegions` and `sideRegions` are image-left/right pairs. `mouthRegion` and `belowFace` are single patches. Each valid patch gives median-brightness pixel hex, normalized luma and P90 minus P10 luma contrast. Missing samples are null. Hair, hands or clothing can cover a patch.
- Preserve the lighting relationship and local accents when transferring style. Never infer identity or assume the side samples are pure background.

### Optional person segmentation

Check `person_regions` in capabilities and request `detail=true`. Read `visual[i].personRegions` independently of `portrait`. Each optional key (`hair`, `faceSkin`, `bodySkin`, `clothes`, `background`) provides `tones` at luma P10/P50/P90 on the 256×256 analysis grid, normalized centroid `center` and `share` of the entire grid. Transparent, uncertain, small and other regions are omitted, so shares may sum to less than one. Regions can span multiple people. Treat them as estimates and preserve the separate global palette.

### Visual study (1.7)

Request `detail=true` or MCP `palettes(detail=true)`. Check capabilities `visual_study` (OpenCV), `person_regions` (Selfie Multiclass) and `pose` (also needs the Pose Lite landmark file). Read optional `visual[i].study` per reference. Coordinates are normalized to that image, including each tile of a joint request. A missing field means insufficient evidence. These measurements do not change the global palette.

- Check `warnings` first. `noSegmentation` means face-only measurements, `unseparated` pools people, and `partialOverlap` means the pose mask excluded more than 20% of the semantic foreground. This may remove other people or crop the main subject. `faceMaskOnly` lacks confirmed landmarks. `faceMaskConflict` means less than 10% of the face box matches confident face pixels.
- `primaryRegions` intersects foreground classes with the accepted pose mask. Its background remains the original background. Compare with the original `personRegions`. `excludedFraction` is measured against all confident hair, skin and clothing pixels.
- `wardrobe` reports `overall`, optional `upper/lower` along the torso or image vertical, `centerPanel/outerPanel` across it and up to three `patches` from separate color bins. Each has a representative pixel, fraction of analyzed clothing and centroid. A split can be lighting or a pattern. Check the reference before naming an outer layer.
- `light` gives normalized luma differences for subject vs background, left vs right and the P85 rim vs core. `clipped` counts subject luma above .97. `sharedTintRGB` is a signed 8-bit channel offset when bright, moderately neutral samples agree in direction. It cannot recover intrinsic color or white balance. `faceLight` gives P90–P10 range, P95 smoothed gradient and optional boundary angle clockwise from horizontal. Check bright edges and shadow transitions before describing side light, backlight, flash or a hard shadow.
- `accents` samples locally colorful patches with hex and xy, including available eye, mouth and wrist areas. Check for adjacent hair, jewelry, nails or props before attributing color to makeup. Wrist A/B are model indices 15/16.
- Compare `frame`, `subject` and `background` on the same analysis grid (long edge up to 640). `sharpness` measures absolute Laplacian response and `fineResidual` measures high frequencies in low-gradient areas. `blurRetentionXY` compares gradient magnitudes after smoothing to the original per axis. Strong retention can indicate already soft detail. Use `horizontalEdgeShare` among strong edges for orientation. Grain, compression, motion and repeated stripes can look similar.
- `flatShare`, `inkShare` and `hardEdgeShare` measure flat pixels, narrow dark strokes and strong gradients. Use together with actual contours, paint texture and color transitions to assess line work, flat fills, watercolor or opaque paint. These are not medium classifiers.
- `pose` includes model score, shoulder midpoint and optional hip midpoint, wrist estimates and torso lean in degrees from upright (positive to image right). `convergence` estimates the intersection of repeated diagonals and can fall outside the frame. Verify foreshortening and camera angle visually. A cropped figure can have unreliable joints.

### Portrait direction

When a face or person region is available, `styleEvidence.portraitDirection` offers an optional bilingual creative preset. Its presence says nothing about age, gender, intent, ethnicity or medical history. Use it only for an explicitly adult female portrait target. Select `zh` or `en` and keep `expression` and `figure` separate from `avoid`. Omit invisible details and keep the original gaze, pose and individual build. Preserve neutral observations in `zones`. Never append these preferences to a general style prefix.
