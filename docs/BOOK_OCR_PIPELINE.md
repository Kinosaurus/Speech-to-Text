# Reading Pod OCR and checkpoint pipeline draft

This pipeline takes an ordered set of NLB book scans, runs OCR and checkpoint generation on the school server, and turns an NLB-approved draft into a versioned Reading Pod release. The examples follow the first two pages of *Mila and the Sky Garden*. The OCR and model payloads are illustrative examples written to the script’s actual output format; they are not captured model results.

**The key handoff:** `cv_final_finn.py` outputs two local JSON files: a book analysis object and a flat array of checkpoint suggestions. The pod does not load that array. A release builder must turn reviewed page text and approved asset selections into the pod’s `checkpoints.json`.

| Part | What exists | What this draft proposes |
| --- | --- | --- |
| NLB intake | Sample UI in [the operator-panel demo](../operator-panel/src/book-intake-demo.jsx) | Authenticated upload, page-order verification, and worker job pickup |
| School processing | `cv_final_finn.py`: EasyOCR, local Ollama calls, JSON output and resume | Worker wrapper, normalized passage export, and validated upload |
| Review and publication | [The sample checkpoint manifest](../recordings/library/stories/sample/readers/demo/checkpoints.json) and [runtime matcher](../books_to_life/matching/alignment_matcher.py) | Review edits, asset resolution, a release builder, and QR lookup |

```mermaid
flowchart LR
  A["NLB uploads ordered scans"] --> B["Private S3 scans"]
  B --> C["Portal verifies scans and marks job ready"]
  C --> D["School worker claims job over HTTPS"]
  D --> E["EasyOCR and Ollama produce two JSON files"]
  E --> F["Private S3 draft; DynamoDB tracks review status"]
  F --> G["NLB corrects text and approves checkpoints and ambience"]
  G --> H["Build and verify the versioned pod release"]
  H --> I["Update DynamoDB release pointer"]
  I --> J["Generate QR for the published experience"]
```

## 1. Intake and school job pickup

NLB staff upload page images to private S3 and confirm their reading order in the portal. Use short-lived upload URLs. The portal checks that the expected objects exist, the ordinal list is complete and unique, and each file can be opened as a supported image. It must not queue a partial book. In a real intake, record or verify checksums so re-uploads cannot silently change the claimed inputs.

**Proposed verified job record** (example API response; the worker gets scoped download URLs after it claims the job):

```json
{
  "job_id": "ocr-0042",
  "experience_id": "mila-sky-garden",
  "book_id": "mila-sky-garden-demo",
  "ocr_book_id": 42,
  "source_revision": 1,
  "status": "READY",
  "expected_page_count": 2,
  "pages": [
    {"page_no": 1, "s3_key": "staging/ocr-0042/0001.jpg"},
    {"page_no": 2, "s3_key": "staging/ocr-0042/0002.jpg"}
  ]
}
```

The school worker polls the portal API over outbound HTTPS, claims the job with an expiring lease, and downloads it to a local job folder. This follows the supplied diagram; [the repo’s AWS diagram](diagrams/reading-pod-aws.drawio) instead shows direct SQS polling. The contracts below use API polling; both mechanisms are not required. Save the images under zero-padded names because the Python script sorts by filename, not by an external manifest. `ocr_book_id` is numeric because the script’s CLI expects an integer; the pod uses the separate string `book_id`.

Proposed job states: `UPLOADING → READY → PROCESSING → IN_REVIEW → APPROVED → PUBLISHED`. The portal owns the transitions. A transient worker failure can return a lease to `READY`; a scan problem returns to intake with a new source revision. A publish failure leaves the approved revision available to retry without changing any existing public release.

## 2. School GPU processing

### What the script does

1. **Read the scans.** It takes a directory of JPG, JPEG or PNG images, naturally sorts the filenames, and numbers them from 1. OCR uses autocontrasted RGB images and English EasyOCR. The reader requests GPU and falls back to CPU if GPU initialization raises an exception. It drops detections below 0.40 confidence or without an ASCII letter/digit, then reconstructs text lines from bounding boxes, top-to-bottom and left-to-right. The saved output contains reconstructed text, not those boxes or individual OCR scores.
2. **Analyze each illustration.** `qwen3.5:9b` through Ollama receives the page OCR, the previous usable story context, and the original image as a Base64 JPEG with a maximum dimension of 768 pixels. It returns illustration and lighting notes, a text summary, a mood, and an updated story-so-far. The summary is not a replacement for the transcribed book text.
3. **Suggest checkpoint phrases.** On eligible pages, `qwen3.5:4b` uses the OCR text and analysis notes to propose one or two sensory phrases and three mood words. The 2–10-word range comes from the prompt, not a strict length check. The script keeps candidates found by its normalized substring check, deduplicates by first match location, and emits in reading order. It does not disambiguate repeated phrases or check whole-word boundaries. The release builder must do that against the corrected passage. Structured calls make up to three attempts for a parse failure or unusable result; this is separate from retrying an interrupted job.
4. **Suggest effects.** For each accepted phrase, `qwen3.5:4b` suggests sound and LED-lighting tags. It cleans and joins each tag list with `|`. A missing plan or disabled effect type can yield `null`. The script does not select actual audio files, generate projection scenes, or choose opening ambience. `qwen3-embedding:0.6b` optionally compares the page mood with the **first** accepted phrase; that score is reused across that page’s checkpoint rows. It is not OCR confidence, approval, or a runtime speech-match threshold.
5. **Save and resume.** The script writes both files after each processed page, then again with the book summary at the end. Drafts written mid-run can have an empty `book_summary` and no `total_wall_sec`. The worker should wait for process completion and validate the two files together. Keep each run’s output folder scoped to its exact input revision and settings; resume only that same run because the script reuses records by page number and model names, not by input checksum. For changed inputs or settings, use a new output directory or `--fresh`.

Example invocation from the school worker’s job directory:

```bash
python cv_final_finn.py ./scans --book-id 42 --interval 1 --start 1 --out-dir ./output
```

Defaults are every page from page 1; `--interval`, `--start` and `--end` change which pages receive checkpoint suggestions, not which pages receive OCR and illustration analysis. With the folder name and default models above, the filenames are `scans__v_qwen3_5_9b__t_qwen3_5_4b_analysis.json` and `scans__v_qwen3_5_9b__t_qwen3_5_4b_checkpoints.json`.

### Script output A: Analysis JSON

The `pages` array is the source for the draft passage. Each page keeps its filename and numeric sequence. A page can retain OCR text even when illustration analysis fails or when its checkpoint is `skipped`, `no_text`, or `failed`.

```json
{
  "book_id": 42,
  "vision_model": "qwen3.5:9b",
  "text_model": "qwen3.5:4b",
  "checkpoint_interval": 1,
  "checkpoint_start": 1,
  "checkpoint_end": null,
  "pages": [
    {
      "page": "0001.jpg",
      "page_no": 1,
      "vision_model": "qwen3.5:9b",
      "text_model": "qwen3.5:4b",
      "ocr_text": "Mila found a tiny silver seed beside the old gate.\nShe carried it carefully into the quiet garden and pressed it into the warm soil.",
      "illustration_description": "Soft, cool light around an old garden gate.",
      "text_summary": "Mila finds a seed and plants it.",
      "mood": "quiet curious",
      "story_so_far": "Mila found a silver seed and planted it in the garden.",
      "checkpoint_status": "ok",
      "checkpoint_mood": ["quiet", "curious", "gentle"],
      "highlight_phrases": ["Mila found a tiny silver seed beside the old gate"],
      "sound_effects": ["soft_chime|light_breeze"],
      "lighting_cues": ["silver|soft_glow"],
      "raw_candidate_phrases": ["Mila found a tiny silver seed beside the old gate"],
      "exact_match_count": 1,
      "total_candidate_count": 1,
      "confidence": 0.641,
      "timings": {
        "vision_sec": 2.41, "vision_attempts": 1, "text_sec": 0.64,
        "sound_sec": 0.36, "lighting_sec": 0.33, "text_attempts": 1,
        "total_page_sec": 4.18
      }
    },
    {
      "page": "0002.jpg",
      "page_no": 2,
      "vision_model": "qwen3.5:9b",
      "text_model": "qwen3.5:4b",
      "ocr_text": "Soft green grass curled across the floor like a ribbon. Mila followed it as it wound between the stones and climbed towards the hill.",
      "illustration_description": "Soft green tones with light falling across the grass.",
      "text_summary": "A ribbon of grass grows and Mila follows it.",
      "mood": "gentle green",
      "story_so_far": "Mila planted the seed, then followed a ribbon of grass.",
      "checkpoint_status": "ok",
      "checkpoint_mood": ["gentle", "lush", "curious"],
      "highlight_phrases": ["Soft green grass curled across the floor like a ribbon"],
      "sound_effects": ["gentle_leaves"],
      "lighting_cues": ["green|soft"],
      "raw_candidate_phrases": ["Soft green grass curled across the floor like a ribbon"],
      "exact_match_count": 1,
      "total_candidate_count": 1,
      "confidence": 0.697,
      "timings": {
        "vision_sec": 2.32, "vision_attempts": 1, "text_sec": 0.58,
        "sound_sec": 0.37, "lighting_sec": 0.31, "text_attempts": 1,
        "total_page_sec": 4.01
      }
    }
  ],
  "book_summary": {
    "overall_genre": "fantasy",
    "secondary_genres": [],
    "plot_summary": "Mila plants a silver seed and follows a ribbon of grass.",
    "main_characters": ["Mila"],
    "settings": ["a garden"],
    "themes": ["curiosity"],
    "target_age_range": "4–7",
    "tone": "gentle and curious"
  },
  "total_wall_sec": 9.2
}
```

### Script output B: Raw checkpoint suggestions JSON

This is a **top-level array**. `checkpoint_position` is a 1-based sequence across all accepted phrases; `page` is an image filename. A raw row has no runtime checkpoint `id`, no nested `effect`, and no word offsets.

```json
[
  {
    "book_id": 42,
    "vision_model": "qwen3.5:9b",
    "text_model": "qwen3.5:4b",
    "checkpoint_position": 1,
    "page": "0001.jpg",
    "mood": ["quiet", "curious", "gentle"],
    "checkpoint_text": "Mila found a tiny silver seed beside the old gate",
    "confidence": 0.641,
    "lighting_description": "Soft, cool light around an old garden gate.",
    "text_summary": "Mila finds a seed and plants it.",
    "story_so_far": "Mila found a silver seed and planted it in the garden.",
    "sound_effect": "soft_chime|light_breeze",
    "lighting_effect": "silver|soft_glow"
  },
  {
    "book_id": 42,
    "vision_model": "qwen3.5:9b",
    "text_model": "qwen3.5:4b",
    "checkpoint_position": 2,
    "page": "0002.jpg",
    "mood": ["gentle", "lush", "curious"],
    "checkpoint_text": "Soft green grass curled across the floor like a ribbon",
    "confidence": 0.697,
    "lighting_description": "Soft green tones with light falling across the grass.",
    "text_summary": "A ribbon of grass grows and Mila follows it.",
    "story_so_far": "Mila planted the seed, then followed a ribbon of grass.",
    "sound_effect": "gentle_leaves",
    "lighting_effect": "green|soft"
  }
]
```

### Proposed draft upload

The wrapper constructs UTF-8 `passage.txt` by joining the pages’ `ocr_text` in numeric order with blank lines between pages. It keeps the structured analysis as the source for reviewing individual pages and preserves blank OCR results for triage. The script itself does not write `passage.txt` or make cloud calls. The wrapper uploads the three artifacts to a private draft prefix and notifies the portal of their locations:

```json
{
  "job_id": "ocr-0042",
  "source_revision": 1,
  "draft_revision": 1,
  "page_count": 2,
  "suggested_checkpoint_count": 2,
  "files": {
    "analysis": "drafts/ocr-0042/r1/analysis.json",
    "checkpoint_suggestions": "drafts/ocr-0042/r1/checkpoint-suggestions.json",
    "passage": "drafts/ocr-0042/r1/passage.txt"
  },
  "review_flags": []
}
```

The portal verifies file existence, JSON shapes and IDs, exact correspondence to the claimed page list, and that checkpoint rows reference known pages. Incomplete outputs are not review-ready. Blank OCR, failed page analysis, and missing effect tags are review issues rather than silently discarded pages. Distinguish a deliberately textless page from an OCR failure.

**Storage decision:** The attached diagram shows draft content going to DynamoDB. This draft uses private S3 for full text, raw JSON and release files, and DynamoDB for state and version pointers. This matches the [portal demo](../operator-panel/src/book-intake-demo.jsx) and [AWS design](diagrams/reading-pod-aws.drawio), and avoids depending on the [400 KB DynamoDB item limit](https://docs.aws.amazon.com/amazondynamodb/latest/developerguide/Constraints.html#limits-items). Keep originals or private review copies available for side-by-side OCR review. If intake staging is deleted as soon as the draft is accepted, preserve authorized review access first; never make scans public or ship them in the pod bundle.

## 3. NLB review and the runtime manifest

NLB staff compare OCR with page scans, edit page text, keep or replace checkpoint phrases, choose catalog-backed sound and projection assets, and select the opening ambience independently of the first spoken checkpoint. Suggested tags only help find assets. Store the edits against a specific draft revision so an approval cannot accidentally use a newer unreviewed edit.

**Proposed approval payload:**

```json
{
  "job_id": "ocr-0042",
  "draft_revision": 1,
  "decision": "approve",
  "page_edits": [
    {
      "page": 1,
      "text": "Mila found a tiny silver seed beside the old gate. She carried it carefully into the quiet garden and pressed it into the warm soil."
    }
  ],
  "approved_checkpoints": [
    {
      "id": "seed_found",
      "page": 1,
      "checkpoint_text": "Mila found a tiny silver seed beside the old gate",
      "sound_asset_id": "soft_chime",
      "projection_asset_id": "silver-seed-at-the-gate",
      "lighting_preset_id": "seed-shimmer"
    },
    {
      "id": "grass_grows",
      "page": 2,
      "checkpoint_text": "Soft green grass curled across the floor like a ribbon",
      "sound_asset_id": "gentle_leaves",
      "projection_asset_id": "ribbon-of-grass",
      "lighting_preset_id": "grass-grow"
    }
  ],
  "opening_ambience": {
    "sound_asset_id": "light_breeze",
    "projection_asset_id": "sunlit-garden"
  }
}
```

The builder applies page edits, uses the runtime’s normalization to find whole-token matches, and orders checkpoints by their actual location in the approved text. If a phrase repeats on a page, the reviewer selects the intended match (a proposed `occurrence` field is 1-based within that page); if a phrase disappears after a correction, it must be replaced or removed. Recompute offsets from the **whole approved book**, not the raw OCR or the page alone. `word_start` is zero-based and `word_end` is exclusive. For a confirmed wordless page, retain its scan ordinal in the review record but omit the empty row from the matcher’s `pages` array. Keep original numeric page references on text-bearing pages; the matcher accepts gaps but rejects empty text rows. The current matcher also requires a nonempty checkpoint list.

### Published `checkpoints.json`: Read by the pod

Paths below assume the builder places assets next to the manifest in a release package. The two phrases and offsets follow the repository sample. The root `threshold`, `stability`, and `min_coverage` use the sample’s defaults; they are matcher settings, not OCR or model confidence. A specific matcher may use them differently.

```json
{
  "book_id": "mila-sky-garden-demo",
  "title": "Mila and the Sky Garden",
  "threshold": 82,
  "stability": 2,
  "min_coverage": 0.8,
  "pages": [
    {
      "page": 1,
      "text": "Mila found a tiny silver seed beside the old gate. She carried it carefully into the quiet garden and pressed it into the warm soil."
    },
    {
      "page": 2,
      "text": "Soft green grass curled across the floor like a ribbon. Mila followed it as it wound between the stones and climbed towards the hill."
    }
  ],
  "checkpoints": [
    {
      "id": "seed_found",
      "book_id": "mila-sky-garden-demo",
      "checkpoint_position": 1,
      "page": 1,
      "checkpoint_text": "Mila found a tiny silver seed beside the old gate",
      "word_start": 0,
      "word_end": 10,
      "effect": {
        "effect_id": "seed_shimmer",
        "sound": "assets/sounds/soft_chime.wav",
        "sound_delay": 1000,
        "visual": "assets/scenes/silver-seed-at-the-gate.mp4",
        "visual_delay": 500,
        "lighting_colour": "#D8E6F3",
        "brightness": 0.16,
        "fade_ms": 1200
      }
    },
    {
      "id": "grass_grows",
      "book_id": "mila-sky-garden-demo",
      "checkpoint_position": 2,
      "page": 2,
      "checkpoint_text": "Soft green grass curled across the floor like a ribbon",
      "word_start": 25,
      "word_end": 35,
      "effect": {
        "effect_id": "grass_grow",
        "sound": "assets/sounds/gentle_leaves.wav",
        "sound_delay": 0,
        "visual": "assets/scenes/ribbon-of-grass.mp4",
        "visual_delay": 0,
        "lighting_colour": "#6F9B5D",
        "brightness": 0.18,
        "fade_ms": 1600
      }
    }
  ]
}
```

The sound player resolves `effect.sound` to a local WAV and takes `sound_delay` in milliseconds. The operator panel resolves a live MapMap scene through a separate story/checkpoint assignment, not by treating `effect.visual` as an OSC scene ID. The builder or pod importer must resolve the deployed MapMap project’s actual IDs. The example uses the existing demo’s IDs:

```json
{
  "version": 1,
  "assignments": {
    "sample": {"seed_found": "21", "grass_grows": "20"}
  },
  "fade_ms": 250
}
```

Here `sample` is the local operator-panel story key. It is neither the OCR numeric ID nor the public QR ID. The manifest’s visual delays and lighting fields describe the desired effects; verify their actual adapter behavior rather than assuming the matcher plays media or controls LEDs.

## 4. Publish, generate the QR, and load at the pod

The release builder writes an immutable, private S3 package containing the runtime checkpoint manifest, MapMap assignments/project assets, and audio and visual files. Validate the package before exposing it. A separate release descriptor carries startup settings because opening ambience is not a spoken checkpoint in the current matcher.

**Proposed release descriptor** (`release.json`, paths are package-relative):

```json
{
  "experience_id": "mila-sky-garden",
  "release_version": 1,
  "book_id": "mila-sky-garden-demo",
  "pod_story_key": "sample",
  "checkpoint_manifest": "checkpoints.json",
  "mapmap_assignments": "mapmap/assignments.json",
  "opening_ambience": {
    "sound": "assets/sounds/light_breeze.wav",
    "visual": "assets/scenes/sunlit-garden.mp4"
  }
}
```

The builder stages the release first, checks schema and asset presence, and only then updates the catalogue’s published pointer with a conditional write. A failed update leaves the old release live. The opening visual path is illustrative; publishing requires an approved asset at that path and a startup adapter that can play the selected ambience.

**Proposed DynamoDB catalogue item** (plain application JSON, not the low-level DynamoDB wire format):

```json
{
  "experience_id": "mila-sky-garden",
  "title": "Mila and the Sky Garden",
  "status": "PUBLISHED",
  "published_release": 1,
  "release_s3_key": "releases/mila-sky-garden/v1/release.json",
  "approved_draft": {"job_id": "ocr-0042", "draft_revision": 1}
}
```

Generate the printable QR after the published pointer is committed. The QR encodes a stable experience URL such as `https://reading-pod.example/books/mila-sky-garden`, not a private S3 URL. The launcher resolves that ID to the exact published version, downloads or reuses a verified local package, prepares MapMap and sound, and then starts opening ambience. Live speech recognition and checkpoint matching are a separate runtime path: the pod matches what the reader says against the approved `checkpoint_text`; it does not rerun OCR or call Qwen during a session.

## Failure handling and release checks

| Situation | Expected behavior |
| --- | --- |
| Missing, duplicate, unordered, or unreadable scans | Return the page-specific intake error and do not start the job. |
| Worker interruption or lease expiry | Retry the same input revision. Resume only compatible local outputs and reject completion callbacks from expired claims. |
| Script exits, has inconsistent output, or produces no usable OCR | Keep the package unpublished. Retry transient server/model faults; send bad scans back for replacement or transcription. |
| Checkpoint phrase passes the script but has no unambiguous valid range | Flag the checkpoint during review and require an explicit range or replacement before publishing it. |
| Missing audio, invalid asset path, or unmapped MapMap scene | Block publication of that release; leave the previous release live. |
| Duplicate approval or publish callback | Treat the same approved draft as one release; regenerate QR artwork from the same stable link if needed. |

Before release, load `checkpoints.json` with the project’s matcher and the matcher mode deployed on the pod; verify checkpoint ranges, asset path containment, audio decoding, and MapMap scene IDs against the deployed project. Then scan the printed QR on the target device and confirm that the approved version loads, opening ambience starts, and a spoken checkpoint phrase triggers the selected sound and projection. Those are integration checks for the proposed workflow, not functionality supplied by the OCR script.
