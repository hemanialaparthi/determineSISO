"""
DetermineSISO: a **bounded** checker for whether a target program behaves like
SISO (Single-Input Single-Output) on a finite test set.

⚠️ Theory note (readme-in-code):
This tool is *heuristic*. In computability theory, deciding whether an
arbitrary program is SISO for **all** inputs is undecidable (Rice's Theorem /
reduction from the Halting Problem). Therefore, this implementation only gives
best-effort evidence by running the program on a finite set of inputs with
timeouts and resource limits. Passing here does **not** prove SISO in general.

Definition used here:
A program is SISO if, for every input string x \u2208 Σ*, it halts and produces
**exactly one** output string (printed once) and then terminates. Our checker
uses a configurable, finite set of test inputs.

Usage examples (CLI):
    python determine_siso.py path/to/target.py --inputs "" "a" "abc" --timeout 1.0
    python determine_siso.py path/to/target.py --autogen-inputs 10 --timeout 0.5

Target contract (two supported styles):
1) Function style: target.py exports a function `main(s: str) -> str`.
   The checker imports the module and calls `main` directly.
2) Script style: target.py is an executable script that reads a single line from
   stdin and prints exactly one line to stdout. The checker will spawn it as a
   subprocess per input.

Exit verdicts:
- SISO-LIKELY: All tested inputs halted and produced exactly one line.
- NOT-SISO-LIKELY: At least one tested input had no output, multiple lines, or timed out/crashed.
- INDETERMINATE: No inputs were provided or generated.

This file contains both the library and a CLI.
"""
from __future__ import annotations
import argparse
import importlib.util
import io
import os
import random
import runpy
import signal
import string
import subprocess
import sys
import tempfile
import textwrap
from dataclasses import dataclass
from pathlib import Path
from typing import Iterable, List, Tuple


# Input Generation


def gen_strings(max_count: int = 20, seed: int = 0) -> List[str]:
    """Generate a small but diverse set of test strings.
    Includes empty string, short ASCII, whitespace, punctuation, digits,
    and a few random samples.
    """
    rng = random.Random(seed)
    base = [
        "",  # empty
        "a", "b", "ab", "abc",
        "0", "10", "1010",
        " ", "\t", "\n",  # whitespacey
        "!@#", "Hello, world!",
        "Ω",  # a non-ascii char to catch encoding assumptions
    ]
    alphabet = string.ascii_letters + string.digits + string.punctuation + " "
    while len(base) < max_count:
        n = rng.randint(0, 8)
        s = "".join(rng.choice(alphabet) for _ in range(n))
        base.append(s)
    # dedupe while preserving order
    seen = set()
    out = []
    for s in base[:max_count]:
        if s not in seen:
            out.append(s)
            seen.add(s)
    return out


# Function-style runner


def load_module_from_path(path: Path):
    spec = importlib.util.spec_from_file_location(path.stem, path)
    if spec is None or spec.loader is None:
        raise ImportError(f"Could not load module from {path}")
    mod = importlib.util.module_from_spec(spec)
    sys.modules[path.stem] = mod
    spec.loader.exec_module(mod)
    return mod


@dataclass
class RunResult:
    input: str
    ok: bool
    reason: str
    stdout: str
    stderr: str


# Script-style runner


def run_script_once(py_path: Path, inp: str, timeout: float) -> RunResult:
    """Run `python target.py` with `inp` piped to stdin, capture exactly one line."""
    cmd = [sys.executable, str(py_path)]
    try:
        p = subprocess.run(
            cmd,
            input=(inp + "\n").encode("utf-8"),
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            timeout=timeout,
        )
    except subprocess.TimeoutExpired:
        return RunResult(inp, False, "timeout", "", "")
    except Exception as e:
        return RunResult(inp, False, f"spawn_error:{e}", "", "")

    out = p.stdout.decode("utf-8", errors="replace").splitlines()
    err = p.stderr.decode("utf-8", errors="replace")
    if p.returncode != 0:
        return RunResult(inp, False, f"nonzero_exit:{p.returncode}", "\n".join(out), err)
    if len(out) != 1:
        return RunResult(inp, False, f"not_one_line:{len(out)}", "\n".join(out), err)
    return RunResult(inp, True, "ok", out[0], err)


# Function-style runner

def run_function_once(mod, inp: str, timeout: float) -> RunResult:
    if not hasattr(mod, "main"):
        return RunResult(inp, False, "no_main_function", "", "")

    # Use a subprocess to enforce timeout and isolate prints.
    helper = textwrap.dedent(
        f"""
        import importlib, json, sys
        mod = importlib.import_module('{mod.__name__}')
        try:
            res = mod.main(sys.stdin.read())
            # If author returns bytes or non-str, coerce to str via repr
            if isinstance(res, bytes):
                res = res.decode('utf-8', errors='replace')
            if not isinstance(res, str):
                res = str(res)
            print(res)
        except Exception as e:
            print(f'__EXC__:'+repr(e), file=sys.stderr)
            sys.exit(2)
        """
    )
    try:
        p = subprocess.run(
            [sys.executable, "-c", helper],
            input=(inp).encode("utf-8"),
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            timeout=timeout,
        )
    except subprocess.TimeoutExpired:
        return RunResult(inp, False, "timeout", "", "")

    out = p.stdout.decode("utf-8", errors="replace").splitlines()
    err = p.stderr.decode("utf-8", errors="replace")
    if p.returncode != 0:
        return RunResult(inp, False, f"nonzero_exit:{p.returncode}", "\n".join(out), err)
    if len(out) != 1:
        return RunResult(inp, False, f"not_one_line:{len(out)}", "\n".join(out), err)
    return RunResult(inp, True, "ok", out[0], err)


# Core checker


def check_siso(py_path: Path, inputs: Iterable[str], timeout: float = 1.0, prefer_function: bool = True) -> Tuple[bool, List[RunResult]]:
    """Run the target on each input and require exactly one line of output per input."""
    py_path = Path(py_path)
    results: List[RunResult] = []

    mod = None
    if prefer_function:
        try:
            mod = load_module_from_path(py_path)
        except Exception:
            mod = None

    for s in inputs:
        if mod is not None:
            r = run_function_once(mod, s, timeout)
        else:
            r = run_script_once(py_path, s, timeout)
        results.append(r)

    ok = all(r.ok for r in results) if results else False
    return ok, results

# CLI


def main_cli(argv: List[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Heuristic SISO checker for Python targets.")
    ap.add_argument("target", type=str, help="Path to target .py file")
    ap.add_argument("--inputs", nargs="*", help="Explicit test inputs (strings)")
    ap.add_argument("--autogen-inputs", type=int, default=20, help="If no --inputs, generate this many test strings")
    ap.add_argument("--timeout", type=float, default=1.0, help="Per-input seconds before considering non-SISO (hang)")
    ap.add_argument("--script", action="store_true", help="Force script (stdin/stdout) mode instead of function mode")
    ap.add_argument("--seed", type=int, default=0, help="Random seed for autogenerated inputs")
    args = ap.parse_args(argv)

    target = Path(args.target)
    if not target.exists():
        print(f"Target not found: {target}", file=sys.stderr)
        return 2

    inputs = args.inputs if args.inputs is not None and len(args.inputs) > 0 else gen_strings(args.autogen_inputs, args.seed)
    if len(inputs) == 0:
        print("INDETERMINATE: no inputs provided/generated")
        return 0

    prefer_function = not args.script
    ok, results = check_siso(target, inputs, timeout=args.timeout, prefer_function=prefer_function)

    # Report
    total = len(results)
    bad = [r for r in results if not r.ok]
    if ok:
        print("SISO-LIKELY on tested inputs ✅")
    else:
        print("NOT-SISO-LIKELY on tested inputs ❌")

    print(f"Tested inputs: {total}")
    if bad:
        print("First few failures:")
        for r in bad[:5]:
            print(f"  input={r.input!r} reason={r.reason} stdout={r.stdout!r}")

    return 0


if __name__ == "__main__":
    raise SystemExit(main_cli())
