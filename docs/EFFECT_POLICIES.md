# Reading progress and effect permission

The current **split** CLI mode uses `TimelyEvidenceMatcher`. It now makes two
separate decisions: whether reading progress has reached a scene, and whether
that scene's effect has enough recent anchor support to be emitted.

The original `alignment`, `evidence`, and `fuzzy` modes remain comparison
baselines. They do not implement this new effect-permission layer. Use explicit
`--matching_mode split` for the guarded pilot.

The default forward search is 6% of the loaded book's word count, rounded to
the nearest word and bounded between 12 and 60 words. Missed updates preserve
this cap. A manifest can explicitly set `alignment.window_words` to use a
different starting window with wider recovery after repeated misses.

Split mode moves forward automatically. Rereading an earlier page leaves the
tracker in place and cannot reactivate a skipped cue. For a forward jump,
it looks for an exact run of at least five distinct words and waits for a
fresh update that extends the same match. If two places in the book remain
plausible, the tracker waits for more text. Adjacent recognition repeats can be
ignored when locating the reader.

There is one additional way to locate the reader at the start of a stream.
Before any progress or manual page selection, a complete opening line of
7–24 recognized words can identify a later checkpoint. It must account for
every non-article word on both sides, have at least five distinct exact words,
and end with the exact last three words. The phrase must score at least 92%
and pass the ordinary landing cue check. A competing reading blocks this
shortcut. As with a forward jump, earlier checkpoints stay silent.

When an alignment would move the position just one word onto the next page
before its cue, the words on both sides of the page break must match. This
keeps an unrelated word at the end of a reread from turning the page.

Checkpoints passed during a jump stay silent. The checkpoint at the new position
can fire if the reader actually reads its phrase and meets the confirmation
requirements.

**Start on page** and **Jump to page** open a fresh recognition stream at
the selected page. The panel remembers played cues across manual jumps.
Skipped cues can play if the operator returns to their page and the reader
reads them. Selecting a page by itself never plays a cue. With the default
five-word minimum, a unique four-word page can supply the first match only
when the whole page is one checkpoint and all four words match exactly.
The configured confirmation and effect checks still apply.

## One-shot effects: conservative default

An alignment reaching a later position no longer automatically grants a
one-shot effect. The guard requires ordered support for the local checkpoint
phrase, a recognizably similar endpoint, and any essential words declared by
the book author.

```json
{
  "id": "hibernate",
  "checkpoint_text": "bears hibernate from October to April",
  "effect_policy": "one_shot",
  "required_words": ["hibernate"],
  "effect": {"effect_id": "hibernation_animation"}
}
```

This is a checkpoint fragment; normal book ID, position, page/range, and manifest
fields are still required. `required_words` contains single words from the
checkpoint phrase. It declares effect meaning, not an ASR correction or a
dictionary of replacements. Without this declaration, a generic similarity
guard cannot know which internal word is essential to the effect.

### Short sentences after a recognized line

Once the previous checkpoint has fired and progress is inside the adjoining
4–7 word cue, the final word of that previous line can supply one exact word
of context. It must still be present directly before the new line. The new
line needs at least four spoken words, an exact first word, two distinct exact
words and a complete ending. It can omit one internal article and contain up
to two spelling or sound substitutions. A changed ending must retain the
last two sounds and earn at least three quarters of a word. A weaker internal
sound match can earn half credit. The score includes the exact context word.
This rule cannot locate a reader or select a later checkpoint.

Both new rules require separate updates for the last two words of the same
utterance. The final word must extend the previous transcript on newer audio
within two seconds. Required words must match exactly. Neither rule changes
the transcript, the book text or the settings for other matching paths.

The pilot policy file is `benchmarks/pilot_effect_policy.json`. It requires
`hibernate` for the hibernation one-shot. The additional-reader importer now
applies that authored policy; existing local manifests were versioned with their
pre-policy copies under `history/before-effect-policy-2026-11-02/`. Original
provider passages, recordings, and frozen earlier evaluation inputs are preserved.

The guard uses the checkpoint's coverage setting (default 0.8). Each recognized
word can support at most one anchor word, in order. Ordinary singular/plural
forms and limited spelling similarity remain supported. Required words use a
stricter similarity threshold than ordinary anchor words. There is no word
substitution in the ASR transcript.

The tracker checks which words arrived or changed in this recognition update.
An ending can occur anywhere in that update within the recognition buffer
(32 words by default). Correcting an earlier word to complete an exact cue
also counts. A unique, complete next cue can match even when conversation
follows it in the same update. The tracker still selects at most one checkpoint
per update, so a large batch crossing multiple checkpoints can skip a scene.

When a cue needs more than one confirmation, an overlapping alignment or the
finalization of the same hypothesis can confirm it. An older packet, a timestamp
change alone or a later disjoint passage cannot revive an old cue. A fresh reread
of a withheld cue can still qualify under the retry rules below.

If a unique cue ends an update exactly and earns its first confirmation, one
unmatched word immediately after it can interrupt the alignment. The tracker
keeps that occurrence for the next update only. The next alignment must
overlap the unchanged cue and advance to a matching book word within two
seconds of the first confirmation. This applies to the expected cue or the
one immediately after it, with the usual minimum word count. The unmatched
word adds no confirmation and a skipped cue stays silent.

## Hesitation, repetition and unfinished words

Two additional ways to confirm a one-shot cue use separate observations
within a single recognition segment. Both require a unique cue on the
current page and a stability setting of two. The transcript stays intact.

**Repeated words.** For a five-word cue, the tracker can use the last six
recognized words when a reader repeats a word more times than printed.
The ordinary cue check must support at least four words in order, including
three distinct exact matches, the penultimate word and an exact final word.
The six tokens must come from at least four updates. The penultimate and
final words must arrive in successive updates, at most two seconds apart.
This permits a local score of 80% with the usual 82% threshold. A higher
configured threshold, coverage over 80%, a negation in the candidate, a
missing required word or a competing checkpoint prevents this exception.

The expected cue is eligible. Once a checkpoint has played, the tracker
can also consider the next cue if the reader missed one. For example,
“see built built the whittle nest” can finish “She built the little nest”
on “nest”. The skipped effect stays silent.

**Finishing an exact cue.** Once reading progress is inside a cue of at
least five words, the tracker can remember an exact prefix up to the last
word if it contains at least three distinct words across at least three
updates. A partial spelling of the final word can appear in between.
For example, “the horse can run” followed by “the horse can run f” and then
“the horse can run fast” can fire on “fast”. The partial spelling alone
adds no confirmation. The full ending must arrive within three updates and
three seconds of the prefix. Replacing the prefix or inserting unrelated
words discards the extra evidence.

## Completing an imperfect reading

The expected one-shot cue can use extra evidence once the tracker has
confirmed a position inside it, one to three words from the end. The next
part of the same utterance must retain that prefix, including two exact
words at the confirmed position. It must append the remaining number of
words within two seconds and four recognition updates. An operator page
selection alone supplies no evidence.

* With six or more exact words before the ending and at least four distinct
  words in that prefix, the last word may differ by one final consonant.
  The dictionary pronunciations must agree up to the last sound. Both
  endings must be stops or both must be fricatives. For example, `bag`
  can finish a line ending in `bat`. A different ending for the same
  prefix elsewhere in the book rules out this shortcut.
* For cues of at least 12 words, at least ten words and 60% of the cue
  must match exactly in order. Five consecutive matches must identify a
  unique passage in the book. A full alignment covering the cue can score
  as low as 78% here. The last word must be exact or have the final
  consonant change above. A changed consonant requires confirmed progress
  to the immediately preceding word.

These checks retain the measured alignment score and the transcript.
The alignment still has to meet word coverage and ambiguity checks. The
extra evidence cannot replace a required word or an omitted negation.
Raising coverage above 80%, the score threshold above 82%, or stability
above two disables this recovery. A real substitution can sound close
enough to play an effect before a reader corrects it.

## Recovery at a sentence boundary

Two additional checks can recover cues when recognition loses the opening
of a sentence. Neither establishes the initial reading position.

**Distinct endings.** If the preceding checkpoint fired and the next cue
starts immediately after it, normal alignment must first reach the word
before the ending and then confirm the endpoint. The tracker can accept a
unique ending of four distinct words. The first three must already have
matched exactly in the preceding update. The final word must arrive within
two seconds in the same utterance and match exactly or omit a final plural
`s` from a word of at least five letters.

This fallback applies to one-shot cues of six or more words. It allows two
lost opening words, then at most one substitution before the final four
words. The remaining cue must meet the configured coverage. Coverage above
80% disables this fallback. Required words and printed negations cannot be
dropped. The original transcript stays visible.

**Short cues.** A unique short cue that has one exact observation can
receive its second confirmation from the next sentence. The tracker must
already be within one word of the cue's start. Within two seconds and four
updates, the same utterance must retain the original cue and supply one
misheard opening word followed by three distinct, exact words that occur
together only once in the book. The next cue must be adjacent, on the
same page and at least five words long.

The next cue still needs its own ending on fresh audio. The tracker can
use the preceding short cue as context if the remainder matches exactly
and the ordinary score, coverage and required-word checks pass. Closely
spaced cues can trigger on consecutive updates.

## Interruptions and speaker prompts

If the tracker is waiting for a reader to finish a cue after an interruption,
five distinct consecutive words that identify a unique later passage let
normal tracking resume. The unfinished cue still needs its own evidence.

There is no filter on words before a cue. A parent saying “don't say” or
“please repeat” followed by the cue can trigger it. The tracker does not
distinguish speakers or infer intent. Required words in the book still apply.

## Split and joined words

After the ordinary guard fails, an already acquired next checkpoint may use a
separate spacing route. It matches the **entire contiguous anchor**. One book
word can match two adjacent ASR tokens, or two book words can match one ASR
token. The grouped characters must match exactly. Other words use the ordinary
fuzzy spelling thresholds, including the stricter threshold for required words.

For example, `note book` and `notebook` can match in either direction, even if
another word in the checkpoint needs fuzzy spelling. The same update rule
applies to the ending. The tracker preserves explicit negation in the book
when grouping words and leaves the transcript as received.

The normal score, coverage, independent-confirmation and phonetic-endpoint
rules are retained. A complete spacing match can also supply a position
candidate for the already acquired next checkpoint, inside the ordinary search
bounds, provided its text is unique in the book. Exact groups receive full
credit in book-word units, and fuzzy words contribute their spelling scores.
The normal confirmation rules still apply.

## Distinguishing similar five-word cues by sound

When two or more checkpoints share their first two and last two words,
the tracker can distinguish the middle word even at the start of reading.
The four surrounding words must match exactly. The recognizer must supply
the middle word as two tokens. The previous update must already contain
everything except the last word, which must arrive alone on newer audio
in the same utterance within two seconds.

The tracker combines the two tokens' dictionary pronunciations and compares
them with each candidate's middle word. It requires the same syllable count
and final sound. A vowel change costs 0.25, a consonant differing by one
articulatory feature costs 0.5, and other edits cost 1. The total may be at
most 40% of the longer pronunciation's length. Exactly one checkpoint must
qualify, counting earlier checkpoints as competitors even after they play.

This rule can trigger the current one-shot cue or the one immediately
after it on the tracked page, within the normal forward window. It cannot
replace a required middle word or a negation. The effect still needs
permission. The four exact matches provide 80% coverage and the sound
match adds half a word of credit for a 90% score. Stronger author settings
can prevent playback. The tracker preserves the original transcript.

This tolerance can credit a different word with similar sounds. For example,
“two cherries” can support “blueberries” if only that line qualifies. Mark
the distinguishing word as required when this would change the meaning of
an effect.

## One misrecognized word inside a cue

Once spoken words have established the reader's position, the next unique
one-shot cue can tolerate one interior word being heard as one or two other
words. The cue must contain at least five words. Every other word must match
exactly in order, including the first word and a fresh ending. The recognition
update must end there. The wrong word gets no credit. Up to five matching
words immediately before the cue can count toward the alignment score, while
coverage is checked on the cue itself.

This rule cannot replace a required word or a negation. It rejects immediate
repeats even when the two transcripts differ slightly. It also rejects a
phrase that matches another passage exactly or still fits two places in the
book. Selecting a page alone supplies no spoken context. The transcript
stays unchanged.

With two confirmations configured, earlier progress covering at least two
unchanged cue words can supply the first confirmation. The exact ending must
arrive on newer audio within 12 seconds and 12 recognition updates for that
confirmation to count.

## Two adjacent words omitted inside a cue

Split mode can use the words immediately before a short one-shot cue when
two adjacent internal words are missing. The reader must have reached a
confirmed position at least two words into the cue. At least two words
must follow the gap, including the exact ending. Each new update must
extend the same utterance with newer audio. The full ending must arrive
within four seconds of the confirmed prefix. This is an expiry limit.
Playback can start as soon as the ending arrives.

This rule applies to cues of six to nine words. It checks ten exact words
against the twelve book words ending at the cue, including the surrounding
text. This gives a contextual score of 83.33%. The configured score and
coverage thresholds still apply. The two omitted words receive no credit.
The shortened cue must have at least four distinct words, a unique ending
within that phrase and no competing occurrence in the book. The rule also
requires a unique five-word run just before the gap.

The rule excludes gaps containing required words or common negations and
cues that require more than two confirmations. Mark any word essential to
the meaning of a scene in `required_words`. For example, the tracker cannot
infer from the surrounding text alone that a specific verb is essential.

## When several words arrive together

For a cue requiring two confirmations, the preceding update can provide
the first one. The tracker must have advanced at least two words into the
next cue. The final five words of that update must form a unique sequence
in the book with at least four distinct words. The cue must also be unique.

The next update must extend the same unfinished segment by at least two
exact book words within two seconds of new audio. It must keep the original
text, finish the cue and match any following words in that batch. The
tracker can then fire on the update containing the ending. It never waits
for the two seconds to elapse. Rewrites, ambiguous positions and
changes to timestamps alone cannot supply this extra confirmation. The
ordinary score, coverage and effect checks still apply.

## Slow reading across recognition updates

For a one-shot cue requiring one confirmation, a provisional transcript
ending in just the beginning of the final word can hold progress at the
preceding word. This guard applies when the cue prefix is clear and the
fragment has no independent spelling, pronunciation or phrase support.
Cues that require multiple confirmations retain the first observation.

After an exact prefix of at least three distinct words, the matcher can recognize
the rest of a unique current cue across several updates. The prefix must remain
in the transcript. The suffix needs at least two distinct non-article words,
in order, with the final word intact. An internal word can arrive in two pieces
that spell the word exactly. The reader can also repeat a word, restart it
after a fragment, or insert “um” or “uh”. This path permits up to three extra
tokens. Unrelated speech inside that suffix interrupts this form of recovery.

This check uses only audio already received. It expires after 12 updates or
45 seconds from the verified prefix, with at most 12 seconds between segments.
It introduces no timer before playback. Existing rules for an uninterrupted
exact continuation or an aside still apply independently.

## Phonetic matches for split words

For the next checkpoint after confirmed reading progress, the tracker can join
the CMU pronunciations of two adjacent transcript words and compare them with
one nonessential book word. For example, `pay seance` can support `patience`.
The pair earns 0.75 word credit. At least four other distinct checkpoint words must
match exactly, and any remaining words must pass the usual spelling checks.
The full grouped checkpoint must pass the configured score and confirmation rules.

## Contextual phonetic endpoints

After confirmed progress inside the next checkpoint's region, split mode may
compare endpoint pronunciations from the [CMU dictionary](https://github.com/cmusphinx/cmudict)
using the pinned `cmudict` client dependency. This applies to known English
words across books, with no per-word or per-checkpoint alias declarations.
The original passage, checkpoint text and recognized transcript stay unchanged.

The checkpoint matcher also compares selected Singapore English pronunciations
against the standard CMU dictionary. It can compare initial TH with T or D
(`three` → `tree`, `then` → `den`), reduced final consonant clusters
(`ask` → `ass`), and loss of R after a vowel (`sort` → `sought`).
This route applies only within the next acquired checkpoint. A single speech
recognition segment must end with the whole checkpoint and supply at least four
distinct exact words other than articles. One differing word may receive
partial credit. Authored required words, repeated checkpoints,
and wording that matches another part of the book limit when the rule can apply.
Normal score and confirmation requirements still apply.

For one-shot cues, the matcher also checks a small set of spelling variants,
including initial R or L pronounced like W, some simplified consonant clusters,
and reduced -ing endings. It excludes variants that are themselves dictionary
words. The first and last cue words must match exactly. At most two internal
words can differ, with at least one of these spelling variants and 0.75 credit
per changed word. A four-word cue allows only one internal change and requires
two exact words from the book immediately before the cue in the same segment.
For cues shorter than the minimum alignment length, this can only authorize an
effect after the larger span has already aligned.

When CMU lacks a regular un-…-ing form or a word ending in a syllabic plural
or third-person -s, the matcher can derive phones from a known base. For a
split transcript this requires exact combined sounds, exact surrounding cue
words and an internal position. These derived forms never expand the general
endpoint dictionary.

The general phonetic endpoint fallback requires the entire exact contiguous anchor prefix of at least
four words, including at least four distinct words. The same update rule
applies to the ending. The original structural route requires both
pronunciations to share their first phone and final two phones, contain at least
two consonants, and differ by at most
one consonant edit. A vowel substitution costs 0.25 and other edits cost 1;
total distance must not exceed 1.25 or 25% of the longer pronunciation. Unknown
words receive no phonetic support. The dictionary loads before audio callbacks.

A second route compares coarse articulatory features across the complete CMU
phone inventory. Pronunciations must have equal length (at least three phones),
a consonantal onset, at least two consonants, and an identical final phone.
At most two aligned phones can differ, each in exactly one feature; at most one
changed phone can be consonantal. Consonant features describe sonority, place,
manner and voicing; vowel features describe height, backness, rounding, tenseness,
rhoticity and glide destination. No phone insertion, deletion, multi-feature
change or vowel/consonant interchange is supported by this route. This is a
general lexical heuristic, not a measured ASR-confusion model or acoustic check.

Cold-start jumps, strict `required_words`, coverage and
candidate ranking retain their existing checks. For an acquired next checkpoint,
a complete phonetic anchor unique in the book can also supply a local progress
candidate. Its uncertain endpoint receives 0.75 word credit; configured score,
coverage, ambiguity and independent-confirmation rules still apply. This keeps
valid endpoint evidence from ageing out while spelling-only alignment waits for
following words. Required endpoints still need their ordinary stricter spelling
support. Existing manifests need no
new tolerance metadata. For example, scales/cells can pass the phonetic rule
in the exact phrase context, while coils has a different onset and is rejected.

This is a rule-based pronunciation tolerance, not a trained child-pronunciation
model or speaker verification. Similar-sounding intentional word substitutions
can remain indistinguishable from mispronunciation in a text-only tracker.
The [frozen synthetic adult challenge](../benchmarks/results/false-trigger-challenges-2026-11-02.json)
demonstrates this boundary: ASR retains goat, van, zeal, pin or zinc while the
book expects coat, fan, seal, pen or sink, and the default one-shot guard emits.
The previous spelling rules already accept two of these; the newer phonetic
route adds three. Required-word checks block these five short-word examples,
but can reject valid ASR substitutions and do not establish literal-word
correctness. No production policies were changed after this evaluation.
The earlier checkpoint-specific endpoint-variant experiment was removed; its
local streams remain historical artifacts and are not current validation.

## Ambience: explicit catch-up

Use `"effect_policy": "ambience"` when reaching the current scene should update
persistent ambience even after a skip. This deliberately permits position-based
catch-up. It does not make the recognition or reading position infallible.

The policy applies to the **whole checkpoint payload**. A payload containing a
one-shot sound/animation should not be labelled ambience merely to allow its
lighting/background component to catch up. Keep mixed payloads conservative
until component-level actuator policies are implemented. WAV sounds are now
played once on emitted triggers; persistent audio loops and projector control
remain unimplemented. See [sound playback](SOUND_PLAYBACK.md).

## Provisional endpoints can remain pending

A rejected one-shot can remain pending when the reader has already acquired
the next checkpoint, its full exact prefix ends at the transcript tail with
at most one unfinished/restarted token, and the endpoint is not yet supported.
The prefix needs at least two words and two distinct words. Completed utterances,
recovery jumps, ambiguity and already-passed phrase context do not
receive this aid. Reading position continues to advance independently.

At most one effect can wait. Its window is bounded by two seconds of audio and
four fresh ASR updates, checked when callbacks arrive. Another checkpoint,
ambiguity or recovery closes the pending window.
A fresh, changed hypothesis over newer audio can resolve it; final utterance
completion may also supply changed endpoint text at the same audio time. The
ordinary endpoint, ordered coverage, required-word, split-word and
phonetic permission rules must all still pass. Neither a duplicate callback nor
a timer invents a word or emits an effect. Raw ASR tokens remain unchanged.

If support never arrives, completion, expiry or leaving the local scene
finalize suppression. A new utterance cannot borrow an old incomplete prefix.
A later checkpoint can still emit on the callback that closes the old pending
effect. There are no per-word exceptions, altered spelling thresholds or new
manifest settings.

While waiting, `effect_pending_checkpoint_id` identifies the effect and the client
prints `[PENDING]`. A pending ID belongs to neither emitted nor suppressed history.
`additional_suppressed_checkpoint_ids` reports an older pending decision closed
alongside a new checkpoint event; the client and benchmark record both decisions.

## Withheld checkpoints and rereading

For a blocked one-shot:

- `triggered` is false and `effect` is `None`.
- `effect_suppressed` is true, with `effect_suppression_reason` and policy.
- Reading position and the next checkpoint advance normally.
- The ID enters `suppressed_checkpoint_ids`, not `triggered_checkpoint_ids`.
- The client prints `[SUPPRESSED]`, not `[TRIGGER]`.

The panel shows **Checkpoint withheld** while reading continues. A fresh reread
can still fire that checkpoint once. The tracker uses words recognized after the
withholding decision and checks the phrase's content words, ending, and required
words. An exact reread can fire from one fresh update. A tolerant match needs the
usual confirmation count. The retry clears when the effect fires or the reader
reaches another checkpoint. It can also clear when a page jump leaves the
withheld checkpoint's page.

`completed` indicates that reading progress reached the end and no effect is
pending. A withheld final checkpoint can still fire on a fresh reread in the
same session. `current_checkpoint` can be `None` while the final effect is pending.

## Bounded endpoint ranking

The demonstrated late case had two almost equal candidates: the winning one
ended one word short, although another already reached the checkpoint. Split
mode now prefers the reached endpoint only when:

1. It is the next checkpoint and progress has already acquired its local region.
2. The best ordinary candidate stops exactly one word before that endpoint.
3. A qualifying, overlapping endpoint candidate is within 0.5 score points.
4. Recent anchor/endpoint/required-word support is present, even for an ambience
   checkpoint.

The normal score/coverage filtering, ambiguity checks, and independent
confirmation requirements still apply. This is not a general preference for
later scenes or a relaxation of book-wide recovery thresholds.

For a short anchor, an already-acquired position and a unique exact five-word
book-context prefix from an earlier callback can supply the prior confirmation.
It must include at least two anchor words; repeated context, same-audio
revisions, and expired evidence do not qualify. This handles short phrases such
as “a bit of the wing” without counting one hypothesis twice.

## Evaluation and remaining work

The new regression tests cover omitted endpoints, essential words, progress
after suppression, ambience catch-up, wording variants, prompts, stale anchors,
and bounded near-tie ranking. Saved-callback diagnostics also check the earlier
whole-passage-hint Tom regression; that early comic-books effect is suppressed.
Diagnostic replay is kept separate from fresh audio trials.

See [the guarded pilot evaluation](../benchmarks/GUARDED_PILOT_RESULTS.md) for
both reading batches, effects withheld as well as emitted, unrelated-speech
controls, and timing limits. Human listening sign-off and a Singapore trial
through the real microphone/enclosure are still pending. This change does not
establish production readiness or make automatic word timestamps human gold.

The [Singapore microphone collection kit](pilot/singapore/README.md) is prepared
for supervised testing. It is a collection template, not Singapore performance
evidence, and its passage has not been calibrated to an age band.
