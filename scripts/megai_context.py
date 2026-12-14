#!/usr/bin/python3 -I
"""Read Python definitions or prepare a local repair handoff. Never import the target."""
import argparse
import ast
import hashlib
import os
import re
import stat
import sys
import warnings


MAX_SOURCE = 1024 * 1024
MAX_OUTPUT = 32 * 1024
MAX_REPAIR = 2048


def open_source(path):
    # Walk from the checkout with pinned directory descriptors, including on macOS.
    parts = path.split("/")
    if (not path.endswith(".py") or len(path) > 1024 or not path.isprintable()
            or any(not p or p.startswith(".") for p in parts)):
        raise ValueError("use a relative non-hidden .py path")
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
    if not re.fullmatch(r"[a-zA-Z0-9_./-]+", path):
        raise ValueError("ambiguous attachment path")
    source = source_bytes(path, MAX_REPAIR).decode("utf-8")
    if (not source.strip() or re.search(r"</?file\b", source, re.I)
            or any(not c.isprintable() and c not in "\t\n" for c in source)):
        raise ValueError("ambiguous attachment content")
    return f'<file name="{path}">\n{source}\n</file>\n'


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
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    parser.add_argument("file", help="regular UTF-8 .py file below cwd, <=1 MiB")
    parser.add_argument("--repair", action="store_true",
                        help="print one approved complete .py attachment (UTF-8 LF, <=2 KiB); no upload")
    parser.add_argument("symbols", nargs="*", help="1–32 direct names, e.g. parse Report.render")
    parser.add_argument("--known", help="previous stamp for text still in context; skip identical input")
    args = parser.parse_intermixed_args()
    if args.repair:
        if args.symbols or args.known is not None:
            parser.error("--repair takes one file only")
        try:
            sys.stdout.buffer.write(repair_packet(args.file).encode())
        except (OSError, ValueError):
            print("megai-context: unsuitable repair file; use direct read", file=sys.stderr)
            return 1
        return 0
    if not args.symbols:
        parser.error("provide symbols or explicitly request --repair")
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
