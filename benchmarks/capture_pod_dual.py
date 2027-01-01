"""Re-test the private Reading Pod kit on Windows, with or without WSL NeMo.

The Windows process owns matching and book feedback. A local Linux worker
decodes each WAV twice, independently, using the existing GPU installation.
Use replay_pod_dual for a fast comparison of previously captured decisions.
"""
import argparse
import base64
import csv
import hashlib
import json
import os
from pathlib import Path
import subprocess
import sys
import wave


ROOT = Path(__file__).resolve().parents[1]
MODEL = Path("model-cache/nemotron-nemo/nemotron-speech-streaming-en-0.6b.nemo")
PACKET = 1280
RATE = 16000
PREFIX = "POD_CAPTURE "


def pcm_bytes(root, job):
    path = (root / job["path"]).resolve()
    if not path.is_relative_to(root.resolve()):
        raise ValueError("Audio path outside the private kit")
    with wave.open(str(path), "rb") as wav:
        if (wav.getnchannels(), wav.getsampwidth(), wav.getframerate()) != (1, 2, RATE):
            raise ValueError("Expected mono 16 kHz PCM16 audio")
        pcm = wav.readframes(wav.getnframes())
        if len(pcm) != 2 * wav.getnframes() or len(pcm) / (2 * RATE) != job["seconds"]:
            raise ValueError("Audio duration mismatch")
    if hashlib.sha256(pcm).hexdigest() != job["sha"]:
        raise ValueError("PCM checksum mismatch")
    return pcm


def setup(job):
    from books_to_life.context.book_context import BookContext
    from books_to_life.matching.checkpoint_matcher import normalize_text
    from books_to_life.matching.timely_matcher import TimelyEvidenceMatcher

    checkpoints = []
    offset = 0
    for i, text in enumerate(job["sentences"], 1):
        cue = normalize_text(text)
        stop = offset + len(cue.split())
        checkpoints.append(dict(id=str(i), book_id=job["id"], page=1, checkpoint_position=i,
                                checkpoint_text=cue, word_start=offset, word_end=stop, effect={}))
        offset = stop
    matcher = TimelyEvidenceMatcher(dict(
        book_id=job["id"], pages=[dict(page=1, text=" ".join(job["sentences"]))],
        checkpoints=checkpoints, threshold=82, stability=2, min_coverage=.8))
    matcher.explain_matches = True
    return matcher, BookContext(matcher, lookahead=2, prompt_words=64, phrase_only=True)


def track(job, short, decode):
    """Drive the tracker once. Each update supplies hints for subsequent audio only."""
    from benchmarks.pod_asr_hints import short_hints

    matcher, context = setup(job)

    def phrases(hotwords):
        return short_hints(hotwords) if short else hotwords

    hints = [[0, phrases(context.hints.hotwords)]]
    events, fired = [], []

    def process(t, text, final):
        events.append([t, text, final])
        update = matcher.process(text, [dict(start=0, end=t, text=text, completed=final)])
        if update.triggered:
            fired.append([int(update.checkpoint_id), t, final])
        change = None if final else context.refresh()
        if change:
            words = phrases(change.hotwords)
            if words != hints[-1][1]:
                hints.append([t, words])
                return [words]
        return []

    decode(hints[0][1], process)
    if not events or not events[-1][2] or events[-1][0] != job["seconds"]:
        raise ValueError("Incomplete decoder stream")
    return dict(events=events, fired=fired, hints=hints)


def send(pipe, data):
    pipe.write(json.dumps(data, ensure_ascii=True) + "\n")
    pipe.flush()


def worker():
    # Executed only in the WSL environment, with the repo as working directory.
    os.environ.update(HF_HUB_OFFLINE="1", TRANSFORMERS_OFFLINE="1", HF_HUB_DISABLE_TELEMETRY="1",
                      NEMO_TELEMETRY_ENABLED="false", WANDB_MODE="disabled")
    import numpy as np
    import torch
    from books_to_life.runtime.nemotron import NemotronSession, load_model

    torch.set_num_threads(2)
    model = load_model(ROOT / MODEL, chunk_ms=160, enable_hints=True)
    for request in sys.stdin:
        data = json.loads(request)
        raw = base64.b64decode(data["pcm"], validate=True)
        samples = np.frombuffer(raw, dtype="<i2").astype(np.float32) / 32768.
        session = NemotronSession(model, chunk_ms=160, boost=data["boost"], phrases=data["hints"])
        try:
            for start in range(0, len(samples), PACKET):
                block = samples[start:start+PACKET]
                for text in session.feed(block):
                    update = [(start + len(block)) / RATE, text, False]
                    print(PREFIX + json.dumps(update), flush=True)
                    change = json.loads(sys.stdin.readline())
                    if change:
                        session.set_hints(change[0])
            final = [len(samples) / RATE, session.finish(), True]
            print(PREFIX + json.dumps(final), flush=True)
        finally:
            session.close()


def capture(proc, pcm, job, short):
    def decode(initial, process):
        send(proc.stdin, dict(boost=1.0 if short else 1.3, hints=initial,
                              pcm=base64.b64encode(pcm).decode("ascii")))
        for line in proc.stdout:
            if not line.startswith(PREFIX):
                continue
            t, text, final = json.loads(line[len(PREFIX):])
            change = process(t, text, final)
            if final:
                return
            send(proc.stdin, change)
        raise RuntimeError("NeMo stopped before completing the recording. Check WSL and the model.")

    return track(job, short, decode)


def verify_stream(job, short, expected):
    def decode(initial, process):
        for update in expected["events"]:
            process(*update)

    actual = track(job, short, decode)
    for field in ("fired", "hints"):
        if actual[field] != expected[field]:
            raise ValueError(f"Saved tracker {field} changed for {job['id']} (short={short})")


def verify_panel(job, full, short):
    """Exercise live pairing, delayed effects and independent hint feedback on saved ASR."""
    from benchmarks.pod_asr_hints import corroborated_hits
    from books_to_life.matching.dual_reading import DualReading

    matcher, context = setup(job)
    # Historical comparison has no activity packets. Use replay_short_opening for the PCM check.
    reading = DualReading(matcher, context, short_opening=False)
    hints = ([[0, context.hints.hotwords]], [[0, reading.short_hotwords]])
    packets = {}
    for side, stream in enumerate((full, short)):
        for t, text, final in stream["events"]:
            if not final:
                packets.setdefault(t, {})[side] = text

    hits = []
    previous = ["", ""]
    for t, packet in sorted(packets.items()):
        changed = [i in packet for i in range(2)]
        for i, text in packet.items():
            previous[i] = text
        parts = [[dict(start=0, end=t, text=text, completed=False)] for text in previous]
        update = reading.process(*parts, changed)
        if update.triggered:
            hits.append((int(update.checkpoint_id), t, update.confirmation_source))
        if reading.refresh():
            for history, words in zip(hints, (context.hints.hotwords, reading.short_hotwords)):
                if history[-1][1] != words:
                    history.append([t, words])

    expected = list(corroborated_hits(full, short, job["sentences"], recover=True))
    if hits != expected:
        raise ValueError(f"Live dual triggers changed for {job['id']}")
    if hints != (full["hints"], short["hints"]):
        raise ValueError(f"Live dual hint windows changed for {job['id']}")


def compare(job, streams, reviewed):
    from benchmarks.replay_pod_dual import compare_hits

    hits = compare_hits(job["sentences"], *streams)
    for i in range(1, len(job["sentences"]) + 1):
        prior = reviewed[job["id"], i]
        row = dict(recording=job["id"], line=i, collection=prior["collection"])
        for mode, times in hits.items():
            value, via = times.get(i, (None, ""))
            saved = prior[mode + "_s"]
            old = float(saved) if saved else None
            row[mode + "_s"] = value
            row[mode + "_via"] = via
            row[mode + "_changed"] = old != value
            # A new time always needs a new judgement, even on the same line.
            row[mode + "_flag"] = (prior[mode + "_flag"] if old == value
                                   else "unreviewed" if value is not None else "")
        yield row


def run(args):
    from benchmarks.replay_pod_dual import MODES, replay

    dual = args.root / "output/dual-219"
    original = []
    summary = replay(args.root, rows_out=original)["All"]
    if (summary["recordings"], summary["n"]) != (219, 1853):
        raise ValueError("Expected the complete 219-recording kit")
    jobs = json.loads((dual / "jobs.json").read_text(encoding="utf-8-sig"))
    if args.ids:
        jobs = [j for j in jobs if j["id"] in args.ids]
        if len(jobs) != len(set(args.ids)):
            raise ValueError("Unknown recording ID")
    reviewed = {(r["recording"], int(r["line"])): r for r in original}
    if args.verify_only:
        for number, job in enumerate(jobs, 1):
            pcm_bytes(args.root, job)
            streams = []
            for short, folder, boost in [(False, dual.parent / "boost-4", "1.3"), (True, dual, "1.0")]:
                file = folder / "streams" / (job["id"] + ".json")
                stream = json.loads(file.read_text(encoding="utf-8-sig"))[boost]
                verify_stream(job, short, stream)
                streams.append(stream)
            verify_panel(job, *streams)
            if number % 20 == 0:
                print(f"Checked {number}/{len(jobs)}", flush=True)
        print(f"Verified PCM, individual trackers, paired panel decisions and hint updates for {len(jobs)} recordings.")
        return
    if not (ROOT / MODEL).is_file():
        raise FileNotFoundError(f"Install the stock model at {MODEL} with Setup-Reading-Pod.ps1")
    args.out.mkdir(parents=True, exist_ok=False)
    command = ["wsl.exe", "-d", args.distro, "--", "bash", "-lc",
               "exec ~/.venvs/books-to-life-nemo/bin/python -B -m benchmarks.capture_pod_dual --worker"]
    rows = []
    with subprocess.Popen(command, cwd=ROOT, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                          encoding="utf-8", errors="replace") as proc:
        try:
            for number, job in enumerate(jobs, 1):
                raw = pcm_bytes(args.root, job)
                streams = [capture(proc, raw, job, short) for short in (False, True)]
                result = dict(sha=job["sha"], full=streams[0], short=streams[1])
                (args.out / (job["id"] + ".json")).write_text(json.dumps(result), encoding="utf-8")
                rows.extend(compare(job, streams, reviewed))
                print(f"Decoded {number}/{len(jobs)}", flush=True)
        finally:
            proc.stdin.close()
        # NeMo can print shutdown diagnostics after the last result.
        for _ in proc.stdout:
            pass
        if proc.wait():
            raise RuntimeError("NeMo worker failed")
    with (args.out / "checkpoints.csv").open("w", encoding="utf-8-sig", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=list(rows[0]))
        writer.writeheader()
        writer.writerows(rows)
    for mode in MODES:
        count = sum(r[mode + "_s"] is not None for r in rows)
        changed = sum(r[mode + "_changed"] for r in rows)
        early = sum(r[mode + "_flag"] == "early" for r in rows)
        pending = sum(r[mode + "_flag"] == "unreviewed" for r in rows)
        print(f"{mode}  {count}/{len(rows)} hits, {changed} changed, {early} flagged early, "
              f"{pending} to review")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", type=Path, required=True, help="Extracted private kit")
    parser.add_argument("--distro", default="Ubuntu", help="WSL Linux distribution")
    parser.add_argument("--ids", nargs="+", help="Only these recordings, e.g. 16 17 18")
    action = parser.add_mutually_exclusive_group(required=True)
    action.add_argument("--verify-only", action="store_true", help="Check WAVs and replay trackers on CPU")
    action.add_argument("--out", type=Path, help="Decode fresh WAVs with CUDA into a new folder")
    args = parser.parse_args()
    run(args)


if __name__ == "__main__":
    if sys.argv[1:] == ["--worker"]:
        worker()
    else:
        main()
