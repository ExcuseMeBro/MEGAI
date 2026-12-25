"""Deterministic local mutations of CPython 3.9.6. No source downloads or model calls."""
import importlib
import inspect
import itertools


# name, original fragment, injected regression, symptom and behavior required
CASES = [
    ("calendar.isleap", "year % 400 == 0", "year % 400 != 0",
     "Gregorian century years are misclassified. 1900 is not a leap year, 2000 is."),
    ("colorsys.rgb_to_hsv", "h = 2.0+rc-bc", "h = 2.0+bc-rc",
     "Green-dominant shades shift hue in the wrong direction. Restore RGB to HSV conversion."),
    ("colorsys.hsv_to_rgb", "i = i%6", "i = i%5",
     "The last hue sector and hue 1.0 render incorrect colors. Restore hue wraparound."),
    ("difflib.get_close_matches", "s.ratio() >= cutoff", "s.ratio() > cutoff",
     "An exact match disappears at cutoff 1.0. The score threshold must be inclusive."),
    ("fnmatch.filter", "if match(name):", "if match(name.lower()):",
     "On POSIX, filenames must match with original case. Keep platform-specific behavior."),
    ("heapq.nsmallest", "if k < top:", "if k > top:",
     "With a custom key and more than n items, later small items can be discarded. Preserve stable ties."),
    ("ipaddress._count_righthand_zero_bits", "min(bits,", "max(bits,",
     "Trailing-zero counts exceed the actual count or bit limit. Keep the zero input convention."),
    ("ntpath.splitdrive", "index2 = len(p)", "index2 = index",
     "For a UNC share root without a trailing slash the drive should include the share, not just the server."),
    ("posixpath.normpath", "initial_slashes = 2", "initial_slashes = 1",
     "Preserve exactly two initial slashes, while collapsing three or more. Support bytes too."),
    ("shlex.join", "quote(arg)", "arg",
     "Joined arguments containing spaces, quotes or empty strings must round-trip through shlex.split."),
    ("statistics.median", "data[i - 1] + data[i]", "data[i] + data[i]",
     "Even samples currently return the upper middle value. Compute the conventional arithmetic median."),
    ("statistics.quantiles", "m = ld - 1", "m = ld + 1",
     "Inclusive quantiles overshoot the data. Treat min and max as the endpoints, keeping exclusive behavior."),
    ("textwrap.indent", "text.splitlines(True)", "text.splitlines(False)",
     "Indenting multiple lines drops their original line endings, including CRLF. Keep predicate semantics."),
    ("urllib.parse.unquote_plus", "string.replace('+', ' ')", "string.replace('+', '')",
     "Form decoding loses spaces. A raw plus means a space but a percent-encoded plus must remain a plus."),
    ("codecs.make_encoding_map", "m[v] = None", "m[v] = k",
     "Duplicate decoding targets must produce an undefined encoding, even for three or more collisions."),
    ("inspect.cleandoc", "for line in lines[1:]:", "for line in lines:",
     "An unindented title prevents removal of the common margin on subsequent docstring lines."),
    ("plistlib._escape", 'text.replace("&", "&amp;")', 'text.replace("&", "&")',
     "Ampersands in plist text break XML. Escape them without double escaping newly created angle entities."),
    ("email.utils.unquote", "str.startswith('<') and", "str.startswith('<') or",
     "Malformed unpaired angle brackets should not strip characters. Preserve quoted-string behavior."),
    ("string.capwords", "s.split(sep)", "s.split()",
     "An explicit separator is ignored when splitting words. Keep repeated separators and default whitespace rules."),
    ("textwrap.dedent", "margin = margin[:i]", "margin = margin[:i+1]",
     "Mixed tabs and spaces at the first differing position must not be stripped as common indentation."),
]

PROMPT = ("Repair the regression in target.py with a minimal edit. This is a copy of {name} "
          "in its original module namespace; imports and globals are supplied by the test harness. "
          "{symptom} Use the current source if attached; otherwise read it. Use edit on target.py only. "
          "Keep the signature, avoid unrelated changes. Independent tests run after your edit. Reply only DONE.")


def fixture(index):
    name, old, new, symptom = CASES[index]
    module, attr = name.rsplit(".", 1)
    reference = getattr(importlib.import_module(module), attr)
    clean = inspect.getsource(reference)
    if clean.count(old) != 1:
        raise ValueError("source mismatch: " + name)
    return reference, clean.replace(old, new), PROMPT.format(name=name, symptom=symptom)


def inputs(index):
    """Yield (positional, keyword) arguments for differential checks."""
    samples = ["", "a", " ", "\n", "a\n  b\n", "\t\n", " x\r\n  y\r\n", "a\n\tb\n\tc",
               "  x\n \ty\n", "  \tz\n   y", "\tx\n    y", "\n x\n   y\n", "αβ\n  δ"]
    paths = ["", ".", "..", "/", "//", "///", "//a", "//a/b", "//a/b/c", "//a/b/",
             r"\\host\share", r"\\host\share\rest", "C:", "C:/a", "///a", "a/../../b", "//a/b/.."]
    nums = [[], [1], [3, 2], [-7, 9, 1, 3], list(range(11)), [1, 1, 2, 1], [0.1, 0.9]]
    grid = [0, .1, .25, .5, .75, .9, 1]
    if index == 0:
        values = range(1596, 2405)
    elif index in (1, 2):
        for args in itertools.product(grid, repeat=3):
            yield args, {}
        return
    elif index == 3:
        for word, n, score in itertools.product(["a", "code", "cod", ""], [0, 1, 3], [-1, 0, .5, .75, 1, 2]):
            yield (word, ["a", "code", "cod", "co", "", "coda"], n, score), {}
        return
    elif index == 4:
        for pat in ["A*", "a*", "*B", "?.py", "b.*", "[A-Z]", ""]:
            yield (["AB", "a", "B", "b.PY", "B.py", "b.py", "ab", ""], pat), {}
        return
    elif index == 5:
        for n, data, key in itertools.product(range(7), nums + [[8, -6, 3, -3, 1, -1]], [None, abs, str]):
            yield (n, data), {"key": key}
        return
    elif index == 6:
        for x, width in itertools.product(range(65), [0, 1, 4, 8, 32]):
            yield (x, width), {}
        return
    elif index in (7, 8):
        values = paths + [p.encode() for p in paths]
    elif index == 9:
        values = [[], ["a", "b"], ["a b"], [""], ["a'b", "x"], ["\n", "δ"], ["a", "", "a b"]]
    elif index == 10:
        values = nums
    elif index == 11:
        for data, n, method in itertools.product(nums, [0, 1, 2, 4, 10], ["exclusive", "inclusive", "invalid"]):
            yield (data,), {"n": n, "method": method}
        return
    elif index == 12:
        for s, pred in itertools.product(samples, [None, bool, str.isspace]):
            yield (s, ">>", pred), {}
        return
    elif index == 13:
        values = ["", "+", "%2b", "a+%2B+b", "a%20b", "a++b", "%FF+", "%E2%82%AC", "α+β"]
    elif index == 14:
        values = [{}, {1: 2}, {0: 1, 2: 1}, {1: 2, 2: 2, 3: 2}, {0: None, 2: 1, 3: None}]
    elif index in (15, 19):
        values = samples
    elif index == 16:
        values = samples + ["&", "&amp;", "<>&", "a & b", "\x01", "\r\n<&>"]
    elif index == 17:
        values = ["", "x", "<", ">", "<x", "x>", "<a>", "<>", '"abc"', '"a\\"b"', "<foo]", "abc>"]
    elif index == 18:
        for s, sep in itertools.product(samples + ["hello-WORLD", "xx--Y", "a,B,C"], [None, "-", ",", " "]):
            yield (s, sep), {}
        return
    else:
        raise IndexError(index)
    for value in values:
        yield (value,), {}
