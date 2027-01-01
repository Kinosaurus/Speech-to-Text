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

## Recovering short sentences and partial pronunciations

The panel selects **Dual + ending + A+B** by default for Nemotron. Its two decoders share one encoder and use separate reading positions and hints. **Original 1.3** runs just the full decoder. For offline comparisons, pass `recover=True` to `corroborated_hits` or `DualConfirmation` to match the panel’s text-only A+B decisions. The short opening check below also uses audio. Omitting it preserves the historical ending-only comparison. The two extra rules require a live full-hint hit and fresh text from both decoders on the same audio packet. Neither rule can use later audio to backdate a hit, override a short-hint hit or replay a previous checkpoint.

* **A, a one-word sentence.** Both transcripts must have the same ending consisting of that word followed by two to four identical words. The original ending test already handles some shorter continuations.
* **B, a partial final pronunciation.** The full-hint transcript must end with the last four reference words. The short-hint transcript needs the same preceding three words, allowing an omitted article immediately before the final word. A dictionary pronunciation of its final token must match the start of the full word, including an initial consonant and a vowel. Only one or two final consonants may be missing. Single letters and unknown pronunciations cannot supply this evidence. If the full decoder anticipates the ending during a real false start, a plausible shorter word can still trigger too soon.

The existing private kit works with this checkout. From PowerShell, run the following with a new local CSV path. Keep the CSV private.

```powershell
$kit = Join-Path $HOME 'Pod219'
.\.venv\Scripts\python.exe -B -m benchmarks.replay_pod_dual --root $kit --json-out output\dual-comparison.json --checkpoints-out output\dual-checkpoints.csv
```

The `improved` column represents dual with the ending check and A+B. Its evidence column distinguishes `single` and `phonetic` recoveries from `short` and `both` hits. A timing flag is reusable only at a previously reviewed instant on the same recording and sentence. New or disputed times are marked `unreviewed`. Fresh capture also reports this mode and compares it to the replay. An identical audio time does not imply identical processing time.

On the 219-recording replay, A+B kept all 1,639 ending-check hits at the same audio times and recovered two more, both in the SEA development set. The new total was 1,641 hits including one flagged early, with 26 of 27 SEA hits. The additional triggers were about 1.71 s and 0.72 s after the estimated sentence endings. The other 182 recordings showed no change. Validate these rules on new readers and measure microphone-to-animation latency before public deployment.

Run the CPU tests with `python -B -m unittest discover -s tests -p test_pod_training.py`.

## Live short opening check

For the current Dual panel mode, run `python -B -m benchmarks.replay_short_opening --root . --out output/opening-800` on a checkout containing the local PCM and decoder captures. Add `--books-only` for the private 219 kit alone. The comparison replays identical cumulative transcript changes for both versions, recomputes audio activity from the original 16 kHz samples and includes the two 160 ms opportunities to check for quiet after a word change. Saved closing transcripts never generate an effect. A changed hint window would require fresh decoding.

An eligible four- or five-word opening must start at the first word of the session, including a manually selected page. It must be unique in the book and fit in the transcript buffer. The new evidence source is `opening`. Both transcripts must agree through the penultimate word and then agree on the whole cue on newer audio. A partial last word can preserve the prefix. A contradictory revision clears it. Authored stability above two and stricter word minima remain in force. The extra check needs at least three consecutive active 20 ms frames within 800 ms of agreement and eight consecutive quiet frames at release. The threshold is 26 dB below the 95th percentile of observed frame levels with a floor of −50 dBFS. This energy estimate can mistake room noise for speech.

Use the shared-checkpoint shift for matched latency comparisons. Time from the first exact pair to a recovered hit is a separate measure. The additional 145 clips lack independently reviewed sentence-end times. The 82 paused cases reuse short prompts with 1.28 seconds of silence. The 124 unfinished cases reuse cuts from 31 prompts at two cut points and two pause lengths. They are development checks. Keep these separate from the 364 distinct originals.

The 219 readings retained all 1,641 hits at the same audio times, including 26 of 27 SEA sentences. The extra 145 clips improved from 31 to 41 hits. All ten gains came from the 82 short prompts. Seven fired on the first exact agreement and three waited 160 ms. With extra silence the short prompts improved from 5 to 20. Neither version fired on the 124 unfinished controls.

## Data credits

* [SpeechOcean762](https://www.openslr.org/101/) by Junbo Zhang and colleagues, 2021, [CC BY 4.0](https://creativecommons.org/licenses/by/4.0/). Selected scored prompts from children aged six and seven. Labels were normalized. Restarts and noise are synthetic. The supplied prompts can differ from actual speech.
* Contains information from Singapore's National Speech Corpus, Part 1, curated by the Infocomm Media Development Authority of Singapore. Accessed 28 December 2026 via [Recursal's reprocessed release](https://huggingface.co/datasets/recursal/reprocessed_singapore_national_speech_corpus/blob/main/README.md), under the [Singapore Open Data Licence v1.0](https://data.gov.sg/open-data-licence). Selected and decoded as WAV, with provider read-text labels. Individual ages are unknown.
* [JIBO Kids Corpus v1.0.0](https://zenodo.org/records/19604408) by balaji1312, 2026, from [Shankar and colleagues](https://doi.org/10.1121/10.0034195), and [human transcripts from DrivenData](https://platform.k12-ai-infrastructure.org/datasets/13/jibo/version/12/about/), 2026, [CC BY 4.0](https://creativecommons.org/licenses/by/4.0/). Selected child speech turns were cut at annotated boundaries with short margins, converted to mono PCM16 and checked by ear. Source archive entries were individually verified from partial downloads. The US classroom sample includes explanations and fragments. Exact individual ages are unknown.
* [Children speech recording](https://zenodo.org/records/200495) by James Kennedy and colleagues, Plymouth University, 2016, [CC BY 4.0](https://creativecommons.org/licenses/by/4.0/). Separate evaluation only. Twelve spontaneous retellings were resampled and their labels reviewed by ear. The archive download was partial. The preparation script verified each selected entry individually including its CRC.

The local source directories include detailed selection, attribution and processing notes. The existing 219 evaluation recordings never enter the training loss.
