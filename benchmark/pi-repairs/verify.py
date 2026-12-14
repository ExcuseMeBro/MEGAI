"""Check a repair on stdin. Never execute model output; require exact restoration."""
import inspect
import sys

from cases import fixture, inputs


def outcome(fn, args, kwargs):
    try:
        return ("return", fn(*args, **kwargs))
    except Exception as exc:
        return ("raise", type(exc))


def check(index, answer):
    ref, broken, _ = fixture(index)
    clean = inspect.getsource(ref)
    if answer != clean.encode():
        raise ValueError("not the byte-exact repair")

    def build(source):
        namespace = dict(vars(inspect.getmodule(ref)))
        exec(compile(source, "<trusted fixture>", "exec"), namespace)
        return namespace[ref.__name__]

    mutant, repaired = build(broken), build(clean)
    fails = count = 0
    for args, kwargs in inputs(index):
        expected = outcome(ref, args, kwargs)
        count += 1
        fails += outcome(mutant, args, kwargs) != expected
        if outcome(repaired, args, kwargs) != expected:
            raise ValueError("repaired behavior differs")
    if not fails:
        raise ValueError("undetected mutation")
    return fails, count


if __name__ == "__main__":
    print(*check(int(sys.argv[1]), sys.stdin.buffer.read(2049)))
