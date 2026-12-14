#!/usr/bin/python3 -I
"""Prepare local source handoffs in any language or read Python definitions. Never run the target."""
import argparse
import ast
from contextlib import ExitStack
import hashlib
import json
import os
import re
import stat
import sys
import warnings


MAX_SOURCE = 1024 * 1024
MAX_OUTPUT = 32 * 1024
MAX_REPAIR = 2048
MAX_SCAN = 64 * 1024 * 1024
MAX_LINES = 1_000_000
# A backstop for common mistakes, not a substitute for source approval.
SENSITIVE = re.compile(
    r"(?:^|[./_-])(?:credentials?|secrets?|passwords?|tokens?|id_(?:rsa|dsa|ecdsa|ed25519))"
    r"(?:$|[./_-])|\.(?:pem|key|p12|pfx|jks|kdbx|env)$", re.I)


def open_source(path):
    # Walk from the checkout with pinned directory descriptors, including on macOS.
    parts = path.split("/")
    if (len(path) > 1024 or not path.isprintable()
            or any(not p or p.startswith(".") for p in parts)):
        raise ValueError("use a relative non-hidden path")
    flags = os.O_RDONLY | os.O_NOFOLLOW
    parent = os.open(".", flags | os.O_DIRECTORY)
    try:
        for part in parts[:-1]:
            child = os.open(part, flags | os.O_DIRECTORY, dir_fd=parent)
            os.close(parent)
            parent = child
        return os.fdopen(os.open(parts[-1], flags | os.O_NONBLOCK, dir_fd=parent), "rb")
    finally:
        os.close(parent)


def version(info):
    return info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns, info.st_ctime_ns


def source_bytes(path, limit=MAX_SOURCE):
    with open_source(path) as stream:
        info = os.fstat(stream.fileno())
        if not stat.S_ISREG(info.st_mode) or info.st_size > limit:
            raise ValueError("not a small regular file")
        data = stream.read(limit + 1)
        # An atomic save can replace any directory or leaf, leaving the old fd intact.
        with open_source(path) as current:
            if len(data) != info.st_size or version(os.fstat(current.fileno())) != version(info):
                raise ValueError("changed during read")
        return data


def repair_packet(path):
    # Keep the Pi attachment shape, but don't expose absolute host paths.
    if not re.fullmatch(r"[a-zA-Z0-9_./+-]+", path) or SENSITIVE.search(path):
        raise ValueError("ambiguous attachment path")
    source = source_bytes(path, MAX_REPAIR).decode("utf-8")
    if (not source.strip() or re.search(r"</?file\b", source, re.I)
            or any(not c.isprintable() and c not in "\t\n" for c in source)):
        raise ValueError("ambiguous attachment content")
    return f'<file name="{path}">\n{source}\n</file>\n'


def selections(specs):
    if not 1 <= len(specs) <= 32:
        raise ValueError("expected 1-32 ranges")
    files = {}
    for spec in specs:
        match = re.fullmatch(r"([^:\\]+):([1-9][0-9]{0,6})-([1-9][0-9]{0,6})", spec)
        if not match or SENSITIVE.search(match[1]):
            raise ValueError("invalid range path")
        path, first, last = match[1], int(match[2]), int(match[3])
        if not first <= last <= MAX_LINES:
            raise ValueError("invalid line numbers")
        files.setdefault(path, []).append((first, last))
    if sum(max(end for _, end in ranges) for ranges in files.values()) > MAX_LINES:
        raise ValueError("too many lines to scan")
    for path, ranges in files.items():
        merged = []
        for first, last in sorted(ranges):
            if merged and first <= merged[-1][1] + 1:
                merged[-1] = (merged[-1][0], max(last, merged[-1][1]))
            else:
                merged.append((first, last))
        yield path, merged


def range_packet(specs):
    # Scan each prefix once. Keep only selected bytes; never read an entire long line.
    remaining, available = MAX_SCAN, MAX_OUTPUT
    records, versions = [], {}
    # Pin every input before reading any source. A save of the last file while
    # scanning the first must invalidate the entire handoff, in either order.
    with ExitStack() as stack:
        inputs = []
        for path, ranges in selections(specs):
            stream = stack.enter_context(open_source(path))
            info = os.fstat(stream.fileno())
            if not stat.S_ISREG(info.st_mode):
                raise ValueError("not a regular file")
            versions[path] = version(info)
            inputs.append((path, ranges, stream))
        for path, ranges, stream in inputs:
            number = 0
            for first, last in ranges:
                selected = bytearray()
                while number < last:
                    line = stream.readline(min(remaining, MAX_SOURCE) + 1)
                    remaining -= len(line)
                    if not line or remaining < 0 or len(line) > MAX_SOURCE or b"\0" in line:
                        raise ValueError("missing, binary or oversized line")
                    # A bare CR in skipped text can shift the requested line number.
                    if b"\r" in line.removesuffix(b"\r\n"):
                        raise ValueError("unsupported line ending")
                    line.decode("utf-8")
                    number += 1
                    if number >= first:
                        available -= len(line)
                        if available < 0:
                            raise ValueError("oversized selection")
                        selected.extend(line)
                source = selected.decode("utf-8")
                if any(not c.isprintable() and c not in "\t\n" for c in source.replace("\r\n", "\n")):
                    raise ValueError("nonprinting selection")
                records.append(dict(path=path, start=first, end=last, text=source))
    result = json.dumps(records, ensure_ascii=False, separators=(",", ":")) + "\n"
    if len(result.encode()) > MAX_OUTPUT:
        raise ValueError("oversized output")
    # Later reads can race a save of an earlier file. Reopen every path before emitting.
    for path, expected in versions.items():
        with open_source(path) as current:
            if version(os.fstat(current.fileno())) != expected:
                raise ValueError("changed during read")
    return result


def bounds(tree, name, lines):
    node = tree
    for part in name.split("."):
        matches = [item for item in node.body
                   if isinstance(item, (ast.ClassDef, ast.FunctionDef, ast.AsyncFunctionDef))
                   and item.name == part]
        if len(matches) != 1:
            raise ValueError("missing or ambiguous definition")
        node = matches[0]
    first = node.lineno
    if node.decorator_list:
        # The AST points at the expression, not necessarily the opening @(... .
        first = node.decorator_list[0].lineno
        while first and not lines[first - 1].lstrip().startswith("@"):
            first -= 1
        if not first:
            raise ValueError("missing decorator")
    return first, node.end_lineno


def packet(path, symbols, known):
    if not path.endswith(".py"):
        raise ValueError("expected Python source")
    if not 1 <= len(symbols) <= 32 or any(
            len(s) > 256 or not all(p.isidentifier() for p in s.split(".")) for s in symbols):
        raise ValueError("invalid selection")
    names = sorted(set(symbols))
    raw = source_bytes(path)
    # A caller-held receipt, not a shared cache. Invalidate on *any* file edit.
    scope = "\0".join(["v1", os.getcwd(), path, *names, ""]).encode()
    stamp = hashlib.sha256(scope + raw).hexdigest()
    if stamp == known:
        return "unchanged\n"
    source = raw.decode("utf-8-sig").replace("\r\n", "\n").replace("\r", "\n")
    with warnings.catch_warnings():
        warnings.simplefilter("ignore")
        tree = ast.parse(source)
    lines = source.split("\n")
    output = [f"stamp {stamp}\n"]
    end = 0
    for first, last in sorted((bounds(tree, name, lines) for name in names), key=lambda r: (r[0], -r[1])):
        if last <= end:
            continue
        output.append(f"{path}:{first}-{last}\n")
        output.append("\n".join(lines[first - 1:last]) + "\n")
        end = last
    result = "".join(output)
    if len(result.encode()) > MAX_OUTPUT or any(not c.isprintable() and c not in "\t\n" for c in result):
        raise ValueError("oversized or nonprinting output")
    return result


def main():
    parser = argparse.ArgumentParser(
        description=__doc__, allow_abbrev=False,
        epilog="Or: %(prog)s --repair FILE (one approved UTF-8 LF attachment <=2 KiB); "
               "%(prog)s --ranges PATH:START-END [...] (1-32 inclusive UTF-8 excerpts, <=32 KiB JSON). "
               "Local only; no redaction or upload.")
    # Whole-file access must be explicit, never a symbol reinterpreted after '--'.
    if sys.argv[1:2] in (["--repair"], ["--ranges"]):
        repair = sys.argv[1] == "--repair"
        if repair and len(sys.argv) != 3:
            parser.error("--repair takes one file only")
        try:
            result = repair_packet(sys.argv[2]) if repair else range_packet(sys.argv[2:])
            sys.stdout.buffer.write(result.encode())
        except (OSError, ValueError):
            print("megai-context: unsuitable file or selection; use direct read", file=sys.stderr)
            return 1
        return 0
    parser.add_argument("file", help="regular UTF-8 .py file below cwd, <=1 MiB")
    parser.add_argument("symbols", nargs="+", help="1–32 direct names, e.g. parse Report.render")
    parser.add_argument("--known", help="previous stamp for text still in context; skip identical input")
    args = parser.parse_args()
    if args.known is not None and not re.fullmatch("[0-9a-f]{64}", args.known):
        parser.error("expected a full stamp")
    try:
        sys.stdout.buffer.write(packet(args.file, args.symbols, args.known).encode())
    except (OSError, SyntaxError, ValueError, OverflowError, RecursionError, MemoryError):
        print("megai-context: check file, syntax, unique names and 32 KiB output limit; use direct read",
              file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
