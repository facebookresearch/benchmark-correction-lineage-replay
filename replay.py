# Copyright (c) Meta Platforms, Inc. and affiliates.
#
# This source code is licensed under the MIT license found in the
# LICENSE file in the root directory of this source tree.

"""Replay the recorded task-composition comparison without running a benchmark."""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import stat
import sys
from dataclasses import dataclass
from fractions import Fraction
from pathlib import Path
from typing import cast


MANIFEST: str = "TREE.json"
FILES: tuple[str, ...] = (
    ".github/workflows/reader.yml",
    "CODE_OF_CONDUCT.md",
    "CONTRIBUTING.md",
    "LICENSE",
    "NOTICE.md",
    "README.md",
    "aggregates.json",
    "reference.json",
    "replay.py",
    "tests/test_replay.py",
)
DIRECTORIES: tuple[str, ...] = (".github", ".github/workflows", "tests")
FILE_MODE: int = 0o644
DIRECTORY_MODE: int = 0o755
MAX_MEMBER_BYTES: int = 128 * 1024
MEMBER: re.Pattern[str] = re.compile(r"[a-zA-Z0-9._/-]+")
SHA256: re.Pattern[str] = re.compile(r"[0-9a-f]{64}")
ROW_IDS: tuple[str, ...] = ("r01", "r02", "r03", "r04", "r05", "r06")
CLAIMS: tuple[str, ...] = (
    "changed_tasks",
    "largest_gain_centi_pp",
    "model_count",
    "removed_pass_max",
    "removed_pass_min",
    "removed_tasks",
    "smallest_gain_centi_pp",
    "unchanged_tasks",
)


class Rejected(ValueError):
    """The reader's integrity, schema or comparison contract did not hold."""


def digest(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def canonical(value: object) -> bytes:
    return (
        json.dumps(value, indent=2, sort_keys=True, allow_nan=False) + "\n"
    ).encode()


def unique_object(pairs: list[tuple[str, object]]) -> dict[str, object]:
    result = dict(pairs)
    if len(result) != len(pairs):
        raise Rejected("duplicate JSON key")
    return result


def reject_constant(_: str) -> object:
    raise Rejected("non-finite JSON value")


def decode(data: bytes) -> object:
    return json.loads(
        data.decode(), object_pairs_hook=unique_object, parse_constant=reject_constant
    )


def fields(value: object, *keys: str) -> dict[str, object]:
    if not isinstance(value, dict) or value.keys() != set(keys):
        raise Rejected("unexpected object fields")
    return cast(dict[str, object], value)


def integer(value: object, label: str, lower: int = 0, upper: int = 1_000_000) -> int:
    if type(value) is not int or not lower <= value <= upper:
        raise Rejected(f"invalid integer: {label}")
    return value


def verify_kind_mode(info: os.stat_result, mode: int, directory: bool) -> bool:
    kind_ok = stat.S_ISDIR(info.st_mode) if directory else stat.S_ISREG(info.st_mode)
    return kind_ok and stat.S_IMODE(info.st_mode) == mode


def read_member(directory_fd: int, name: str) -> bytes:
    fd = os.open(name, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=directory_fd)
    with os.fdopen(fd, "rb") as member:
        info = os.fstat(member.fileno())
        if not verify_kind_mode(info, FILE_MODE, directory=False) or info.st_nlink != 1:
            raise Rejected("bad member type, mode or link count")
        if not 0 < info.st_size <= MAX_MEMBER_BYTES:
            raise Rejected("bad member size")
        data = member.read(info.st_size + 1)
        if len(data) != info.st_size:
            raise Rejected("member size changed during read")
        return data


def read_tree(directory_fd: int, prefix: str = "") -> dict[str, bytes]:
    if not verify_kind_mode(os.fstat(directory_fd), DIRECTORY_MODE, directory=True):
        raise Rejected("bad directory mode")
    directories = {
        name
        for name in DIRECTORIES
        if name.startswith(prefix) and "/" not in name[len(prefix) :]
    }
    files = {
        name
        for name in (*FILES, MANIFEST)
        if name.startswith(prefix) and "/" not in name[len(prefix) :]
    }
    expected = {name[len(prefix) :] for name in directories | files}
    if set(os.listdir(directory_fd)) != expected:
        raise Rejected("unexpected directory inventory")
    result = {
        name: read_member(directory_fd, name[len(prefix) :]) for name in sorted(files)
    }
    for name in sorted(directories):
        child_fd = os.open(
            name[len(prefix) :],
            os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW,
            dir_fd=directory_fd,
        )
        try:
            result.update(read_tree(child_fd, name + "/"))
        finally:
            os.close(child_fd)
    return result


def verify_manifest_member(value: object, tree: dict[str, bytes]) -> str:
    row = fields(value, "path", "kind", "mode", "size", "sha256")
    name = row["path"]
    if (
        not isinstance(name, str)
        or not MEMBER.fullmatch(name)
        or any(part in {"", ".", ".."} for part in name.split("/"))
        or name not in tree
    ):
        raise Rejected("unexpected manifest path")
    if row["kind"] != "regular" or row["mode"] != "0644":
        raise Rejected("incorrect manifest file kind or mode")
    if integer(row["size"], "member size", 1, MAX_MEMBER_BYTES) != len(tree[name]):
        raise Rejected("member size mismatch")
    if row["sha256"] != digest(tree[name]):
        raise Rejected("member hash mismatch")
    return name


def snapshot(root: Path, pin: str) -> dict[str, bytes]:
    if not SHA256.fullmatch(pin):
        raise Rejected("malformed manifest pin")
    root_fd = os.open(root, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    try:
        tree = read_tree(root_fd)
    finally:
        os.close(root_fd)
    raw = tree.pop(MANIFEST)
    if digest(raw) != pin:
        raise Rejected("manifest pin mismatch")
    manifest = fields(decode(raw), "schema", "directories", "files")
    integer(manifest["schema"], "manifest schema", 1, 1)
    if raw != canonical(manifest):
        raise Rejected("noncanonical manifest encoding")
    if manifest["directories"] != list(DIRECTORIES):
        raise Rejected("incorrect manifest directories")
    rows = manifest["files"]
    if not isinstance(rows, list) or not rows:
        raise Rejected("empty or invalid manifest inventory")
    if tuple(verify_manifest_member(value, tree) for value in rows) != FILES:
        raise Rejected("manifest inventory is missing, duplicated or out of order")
    return tree


@dataclass(frozen=True)
class Census:
    before: int
    after: int
    removed: int
    changed: int
    unchanged: int

    @classmethod
    def parse(cls, value: object) -> Census:
        names = ("before", "after", "removed", "changed", "unchanged")
        record = fields(value, *names)
        result = cls(*(integer(record[k], k, 1) for k in names))
        if (
            result.after != result.unchanged + result.changed
            or result.before != result.after + result.removed
        ):
            raise Rejected("denominator does not match disjoint task groups")
        return result


@dataclass(frozen=True)
class Row:
    id: str
    removed: int
    changed_before: int
    changed_after: int
    unchanged: int

    @classmethod
    def parse(cls, value: object, identity: str, census: Census) -> Row:
        counts = {
            "removed_pass": census.removed,
            "changed_before_pass": census.changed,
            "changed_after_pass": census.changed,
            "unchanged_pass": census.unchanged,
        }
        record = fields(value, "id", "unchanged_disagreements", *counts)
        if record["id"] != identity:
            raise Rejected("incorrect or duplicate aggregate row identity")
        integer(record["unchanged_disagreements"], "unchanged disagreements", 0, 0)
        return cls(identity, *(integer(record[k], k, 0, n) for k, n in counts.items()))

    def gain(self, census: Census) -> int:
        before = Fraction(
            self.removed + self.changed_before + self.unchanged, census.before
        )
        after = Fraction(self.changed_after + self.unchanged, census.after)
        return round(10_000 * (after - before))


def produce(data: bytes) -> dict[str, int]:
    evidence = fields(decode(data), "schema", "census", "rows")
    integer(evidence["schema"], "aggregate schema", 1, 1)
    census = Census.parse(evidence["census"])
    records = evidence["rows"]
    if not isinstance(records, list) or len(records) != len(ROW_IDS):
        raise Rejected("incorrect aggregate row count")
    rows = [
        Row.parse(value, identity, census)
        for identity, value in zip(ROW_IDS, records, strict=True)
    ]
    gains = [row.gain(census) for row in rows]
    return {
        "changed_tasks": census.changed,
        "largest_gain_centi_pp": max(gains),
        "model_count": len(rows),
        "removed_pass_max": max(row.removed for row in rows),
        "removed_pass_min": min(row.removed for row in rows),
        "removed_tasks": census.removed,
        "smallest_gain_centi_pp": min(gains),
        "unchanged_tasks": census.unchanged,
    }


def compare(result: dict[str, int], reference_data: bytes) -> None:
    reference = fields(decode(reference_data), "schema", "claims")
    integer(reference["schema"], "reference schema", 1, 1)
    claims = fields(reference["claims"], *CLAIMS)
    expected = {
        key: integer(value, key, -10_000 if key.endswith("_pp") else 0)
        for key, value in claims.items()
    }
    if result != expected:
        raise Rejected("recorded claims do not match replay")


def replay(root: Path, pin: str) -> dict[str, int]:
    verified = snapshot(root, pin)
    result = produce(verified["aggregates.json"])
    compare(result, verified["reference.json"])
    return result


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("command", choices=("verify", "replay"))
    parser.add_argument("--manifest-sha256", required=True)
    args = parser.parse_args()
    root = Path(__file__).absolute().parent
    try:
        if args.command == "replay":
            sys.stdout.write(canonical(replay(root, args.manifest_sha256)).decode())
        else:
            snapshot(root, args.manifest_sha256)
            sys.stdout.write("Reader inventory verified\n")
    except (OSError, ValueError) as error:
        sys.stderr.write(f"Reader rejected: {error}\n")
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
