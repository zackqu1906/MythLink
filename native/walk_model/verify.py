"""Compare the host C build or Cortex-M33 ELF to the production walking model."""
import argparse
import ctypes
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
from zipfile import ZipFile

import numpy as np
import torch

HERE = Path(__file__).resolve().parent


def synthetic():
    t = np.arange(250)
    rng = np.random.default_rng(42)
    return np.stack([
        np.zeros((250, 3)), np.tile([123, -422, 1963], (250, 1)),
        np.full((250, 3), -32768), np.full((250, 3), 32767),
        np.tile(np.where(t % 2, 32767, -32768)[:, None], (1, 3)),
        np.column_stack((np.zeros(250), np.zeros(250), 2048 + (t == 20))),
        np.column_stack((150 * np.sin(t / 4), 200 * np.cos(t / 4), 2048 + 500 * np.sin(t / 4))),
        rng.integers(-32768, 32768, (250, 3)),
    ]).astype(np.int16)


def held_out_windows(project, archives, split):
    """Replay the original participant split and window selection."""
    sys.path[:0] = [str(project), str(project / "optimization")]
    from dataset import decode_spans, read_sessions, split_people
    from compare_windows import paired_windows

    meta = json.loads((project / "prepared/windows.json").read_text())
    sessions, _ = read_sessions(archives)
    assignment = split_people(sessions, meta["seed"])
    for session in sessions:
        if assignment[session.person] != split:
            continue
        with ZipFile(session.path) as archive:
            spans = decode_spans(archive.read(session.sensor_member))
        yield paired_windows(spans, meta["stride_samples"], meta["max_windows_per_session"],
                             round(meta["trim_seconds"] * meta["sample_rate_hz"]))


def compare(label, batches, score, reference, rounded_reference):
    errors, positives, disagreements, near = [], 0, 0, 0
    port_errors = []
    for batch in batches:
        if len(batch) == 0:
            continue
        raw = np.ascontiguousarray(batch)
        assert raw.dtype == np.int16 and raw.shape[1:] == (250, 3)
        actual = np.array([score(window) for window in raw])
        with torch.inference_mode():
            inputs = torch.from_numpy(raw)
            expected = reference(inputs).numpy().astype(np.float64)
            rounded = rounded_reference(inputs).numpy().astype(np.float64)
        errors.extend(np.abs(expected - actual))
        port_errors.extend(np.abs(rounded - actual))
        positives += int(np.sum(expected >= 0.83))
        near += int(np.sum(np.abs(expected - 0.83) <= 0.01))
        disagreements += int(np.sum((actual >= 0.83) != (expected >= 0.83)))
    error = np.asarray(errors)
    if not error.size:
        raise SystemExit(f"{label}: no windows")
    print(f"{label}: n={len(error)} positive={positives} within_0.01_of_threshold={near} "
          f"max_abs={error.max():.8g} mean_abs={error.mean():.8g} mismatches={disagreements} "
          f"rounded_ref_max_abs={np.max(port_errors):.8g}", flush=True)
    # Check the C implementation against the same weights at the original port
    # tolerance. Check all threshold decisions separately against the FP32 model.
    if not np.isfinite(error).all() or not np.all(np.asarray(port_errors) <= 1e-4) or disagreements:
        raise SystemExit(f"{label}: parity failed")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--model", type=Path, default=HERE.parents[1] / "src/proximic_ring/assets/walk-5s.model")
    parser.add_argument("--training-project", type=Path, help="also replay the original held-out recordings")
    parser.add_argument("--archives", type=Path, help="override the sibling Mythlink-Labeled-Data folder")
    parser.add_argument("--arm-elf", type=Path, help="run the Cortex-M33 ELF with Unicorn instead of the host build")
    args = parser.parse_args()
    torch.set_num_threads(2)
    reference = torch.jit.load(str(args.model), map_location="cpu").eval()
    rounded_reference = torch.jit.load(str(args.model), map_location="cpu").eval()
    with torch.no_grad():
        for param in rounded_reference.parameters():
            if param.ndim == 2:
                param.copy_(param.half().float())

    def verify(score):
        compare("synthetic", [synthetic()], score, reference, rounded_reference)
        if args.training_project:
            archives = args.archives or args.training_project.parent / "Mythlink-Labeled-Data"
            for split in ("val", "test"):
                batches = held_out_windows(args.training_project, archives, split)
                compare(split, batches, score, reference, rounded_reference)

    if args.arm_elf:
        from check_arm import load_probe, score_window
        cpu, entry = load_probe(args.arm_elf)
        verify(lambda window: score_window(cpu, entry, window.astype("<i2", copy=False).tobytes()))
        return
    with tempfile.TemporaryDirectory() as tmp:
        wrapper = Path(tmp) / "wrapper.c"
        wrapper.write_text('#include "walk_model.h"\n'
                           'float run(const int16_t raw[][3]) {\n'
                           '    static walk_workspace scratch;\n'
                           '    return walk_score(&scratch, raw);\n}\n')
        library = Path(tmp) / "walk.so"
        subprocess.run([os.environ.get("CC", "cc"), "-std=c99", "-O2", "-ffp-contract=off",
                        "-Wall", "-Wextra", "-Werror", "-shared", "-fPIC", "-I", str(HERE),
                        str(HERE / "walk_model.c"), str(wrapper), "-lm", "-o", str(library)], check=True)
        module = ctypes.CDLL(str(library))
        module.run.argtypes = [ctypes.c_void_p]
        module.run.restype = ctypes.c_float
        verify(lambda window: module.run(window.ctypes.data))


if __name__ == "__main__":
    main()
