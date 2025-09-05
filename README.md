# Usage

```sh
python determine_siso.py path/to/target.py --inputs "input1" "input2" --timeout 1
```

- `--inputs ...` : List of test input strings (optional; if omitted, auto-generated inputs are used)
- `--timeout ...` : Timeout in seconds per input (default: 1.0)

---

## Example Programs

**halts.py** (SISO):
```python
def main(s: str) -> str:
    return "OK"
```

**loops.py** (not SISO):
```python
def main(s: str) -> str:
    while True:
        pass
```

---

# Example Commands and Output

```sh
$ python determine_siso.py halts.py --inputs "a" "b" --timeout 1
SISO-LIKELY on tested inputs ✅
Tested inputs: 2

$ python determine_siso.py loops.py --inputs "a" --timeout 1
NOT-SISO-LIKELY on tested inputs ❌
Tested inputs: 1
First few failures:
  input='a' reason=timeout stdout=''

$ python determine_siso.py loops.py --inputs "a" --timeout 10
NOT-SISO-LIKELY on tested inputs ❌
Tested inputs: 1
First few failures:
  input='a' reason=timeout stdout=''
```
