# Reading Pod ASR pilot

Run these experiments offline. The panel has no dependency on this code or on the adapters. The first trial hurt sentence coverage on the three SEA recordings. Keep the original Nemotron model for now. See [the Windows test kit guide](../docs/READING_POD_TEST_KIT.md) for replay and fresh audio tests.

## Expanded child training run

The second experiment uses 295 child clips from 46 speakers plus the same 72 Singapore English clips from nine adults. It starts from the base weights, with one pass and a lower learning rate. A difference from the first trial can reflect any of those changes. The Singapore clips are from Part 1, which [recruited people aged 18 and above](https://www.isca-archive.org/interspeech_2019/koh19_interspeech.pdf#page=2). Neither training set establishes performance with Singaporean children.

The local manifests live in `output/asr-children`. The first 84 child recordings and the 14 synthetic restart markers are unchanged. The expansion adds 98 readings at ages six and seven and 73 at ages eight and nine from SpeechOcean762, plus 40 classroom excerpts from the JIBO corpus. The extra 77 readings at ages six and seven and all 12 Plymouth clips are evaluation only. Their WAVs are excluded from the training examples, synthetic restarts and background noise. The 77 extra readings include speakers who also occur in the original test set. All test speakers from these sources are excluded from training.

```sh
~/.venvs/books-to-life-nemo/bin/python -B -m benchmarks.train_pod_asr \
    --data output/asr-children --out output/asr-children/model-new \
    --epochs 1 --lr 0.0001 \
    --evaluation-only output/asr-pilot/plymouth \
    --evaluation-only output/asr-children/new-test
```

Each additional evaluation directory contains a `test.jsonl` manifest in the same format as the main inputs. Use distinct group names and separate directories. The primary WAVs and their generated noise and restart variants appear first so comparisons with the first run use the same stimuli.

## Reproduce a training run

Use the project's GPU NeMo environment in WSL, with local model weights, PyTorch with BF16 support and a compatible `torchaudio.functional.rnnt_loss`. From the repository root, with a new output directory, run

```sh
~/.venvs/books-to-life-nemo/bin/python -B -m benchmarks.train_pod_asr --out output/asr-pilot/model-new
```

The pilot used the [NVIDIA Nemotron Speech Streaming English 0.6B checkpoint](https://huggingface.co/nvidia/nemotron-speech-streaming-en-0.6b) in `model-cache/nemotron-nemo`, a 160 ms context and 80 ms input packets. The script adapts query, value and output projections in the last six encoder blocks with rank 8 updates. The base parameters, decoder and batch statistics stay frozen. It trains two passes using RNN-T loss and then reloads the saved weights. Seed 5217 controls input selection order, noise and initialization. GPU arithmetic can vary.

The ignored local inputs are required. A fresh checkout does not include these data.

* `output/boost-4/jobs.json` holds the 219 evaluation recordings with PCM SHA-256 in `sha` and a list of `sentences` for each job. Use `--benchmark` for another manifest.
* Under `output/asr-pilot` or `--data`, each of `ocean` and `sg` contains `train.jsonl`, `test.jsonl` and the referenced WAV files. Each row has `audio_filepath` relative to that folder, `text`, `speaker`, `group` and `label_source`. Use distinct speaker codes across sources. Audio must be 16 kHz mono PCM16 up to 15 seconds long. Exact PCM and normalized prompt overlaps with the benchmark and between splits are rejected. Shared vocabulary, related prompts and unknown speakers across providers remain possible.
* `ocean/restarts.json` and `ocean/test_restarts.json` are arrays of objects with `audio_filepath`, a complete spoken `prefix` and a listening-checked cut time in `at_s`. Use empty arrays to omit restarts. Each example repeats the prefix, inserts a 0.25–1.25 second pause and plays the source clip. The repeated words are in the target.
* Half the examples in expectation receive synthetic fan noise, competing speech from a different speaker in the same split, a brief noise burst and reflections. Training uses a random 10–24 dB signal-to-noise ratio. Testing uses 12 dB. The clean, noisy and restarted tests reuse original recordings and must be reported separately.

The run writes `attention.pt`, `results.json`, `before.jsonl` and `after.jsonl`. Word error rates use final streaming transcripts with hints off. Confirm the adapter hash in the results before reuse. To test it in another benchmark process, call `merge_checkpoint(model, path)` once on a freshly loaded copy of the same base model. This mutates the in-memory model. Keep the original checkpoint.

## Compare hint strategies

Use `short_hints(hotwords)` on initial and refreshed hints for a second independent decoder at 1.0, alongside the ordinary full phrases at 1.3. Each decoder needs its own tracker and context feedback. Both receive the same audio clock. Each stream has `events` of the form `[seconds, cumulative_text, final]` and `fired` entries of the form `[one_based_sentence, seconds, final]`. Pass these to `corroborated_hits(full, short, sentences)` for each recording. It returns live checkpoint numbers, audio times and evidence sources in order.

The replay accepts short-hint hits directly. It accepts additional full-hint hits if two of the last three words agree in aligned positions and at least one of those matches a final or penultimate reference word. A pending hit may wait up to 1.28 seconds for corroboration. A newer hit supersedes it. Use `require_ending=False` to evaluate agreement alone. The replay ignores end-of-stream events. It estimates when evidence becomes available, excluding actual GPU, microphone, network and animation latency.

The 219 recordings contain 1,853 reference sentences. Counting any live trigger, the 1.3 baseline reached 1,618 with 30 flagged early, agreement reached 1,642 with 3 flagged early, and agreement with the ending check reached 1,639 with 1 flagged early. One additional dual timing remains uncertain. Both dual variants lost coverage on the three SEA readings. On 43 shared checkpoints with estimated sentence endings, all modes had a median audio offset of 180 ms.

A separate timing experiment on an RTX 4060 Laptop GPU paired all three SEA files with three MPS files containing previous early triggers. A shared encoder with two decoders and the ending check added a median 8 ms of decision processing on 41 shared hits compared with 1.3. This estimate excludes the microphone, panel and projector. The portable fresh capture command runs independent passes for reproducible accuracy checks. Its elapsed runtime cannot measure shared-encoder latency.

The 37 recordings used for development include every previously flagged early recording and seven original and SEA recordings. The separate 12-recording check was sampled from the remaining 182 with Python seed 5217. Keep those groups separate. In the local results, a flag means at least one complete word was still to come at trigger time by listening review. Missing endings, misread words and partial final syllables require judgement. A live hit can be late or mistaken.

Run the CPU tests with `python -B -m unittest discover -s tests -p test_pod_training.py`.

## Data credits

* [SpeechOcean762](https://www.openslr.org/101/) by Junbo Zhang and colleagues, 2021, [CC BY 4.0](https://creativecommons.org/licenses/by/4.0/). Selected scored prompts from children aged six and seven. Labels were normalized. Restarts and noise are synthetic. The supplied prompts can differ from actual speech.
* Contains information from Singapore's National Speech Corpus, Part 1, curated by the Infocomm Media Development Authority of Singapore. Accessed 28 December 2026 via [Recursal's reprocessed release](https://huggingface.co/datasets/recursal/reprocessed_singapore_national_speech_corpus/blob/main/README.md), under the [Singapore Open Data Licence v1.0](https://data.gov.sg/open-data-licence). Selected and decoded as WAV, with provider read-text labels. Individual ages are unknown.
* [JIBO Kids Corpus v1.0.0](https://zenodo.org/records/19604408) by balaji1312, 2026, from [Shankar and colleagues](https://doi.org/10.1121/10.0034195), and [human transcripts from DrivenData](https://platform.k12-ai-infrastructure.org/datasets/13/jibo/version/12/about/), 2026, [CC BY 4.0](https://creativecommons.org/licenses/by/4.0/). Selected child speech turns were cut at annotated boundaries with short margins, converted to mono PCM16 and checked by ear. Source archive entries were individually verified from partial downloads. The US classroom sample includes explanations and fragments. Exact individual ages are unknown.
* [Children speech recording](https://zenodo.org/records/200495) by James Kennedy and colleagues, Plymouth University, 2016, [CC BY 4.0](https://creativecommons.org/licenses/by/4.0/). Separate evaluation only. Twelve spontaneous retellings were resampled and their labels reviewed by ear. The archive download was partial. The preparation script verified each selected entry individually including its CRC.

The local source directories include detailed selection, attribution and processing notes. The existing 219 evaluation recordings never enter the training loss.
