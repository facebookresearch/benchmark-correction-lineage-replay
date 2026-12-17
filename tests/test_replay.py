# Copyright (c) Meta Platforms, Inc. and affiliates.
#
# This source code is licensed under the MIT license found in the
# LICENSE file in the root directory of this source tree.

"""Exercise replay and integrity checks from a clean extracted reader."""

from __future__ import annotations

import errno
import json
import os
import tempfile
import unittest
from pathlib import Path
from typing import ClassVar, TYPE_CHECKING
from unittest.mock import patch

if TYPE_CHECKING or __package__:
    from .. import replay
else:
    import replay


class ReplayTest(unittest.TestCase):
    packaged_root: ClassVar[Path | None] = None

    def setUp(self) -> None:
        home = self.packaged_root or Path(__file__).absolute().parents[1]
        self.manifest = (home / replay.MANIFEST).read_bytes()
        self.pin = replay.digest(self.manifest)
        self.blobs = replay.snapshot(home, self.pin)
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.root.chmod(0o755)
        for name, blob in {**self.blobs, replay.MANIFEST: self.manifest}.items():
            path = self.root / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(blob)
            path.chmod(0o644)
        for name in replay.DIRECTORIES:
            (self.root / name).chmod(0o755)

    def set_manifest(self, manifest: object) -> str:
        data = replay.canonical(manifest)
        (self.root / replay.MANIFEST).write_bytes(data)
        return replay.digest(data)

    def repin(self, name: str, data: object) -> str:
        blob = replay.canonical(data)
        (self.root / name).write_bytes(blob)
        manifest = json.loads(self.manifest)
        for row in manifest["files"]:
            if row["path"] == name:
                row.update(size=len(blob), sha256=replay.digest(blob))
        return self.set_manifest(manifest)

    def test_clean_replay_repeats(self) -> None:
        expected = json.loads(self.blobs["reference.json"])["claims"]
        self.assertEqual(replay.replay(self.root, self.pin), expected)
        self.assertEqual(replay.replay(self.root, self.pin), expected)
        self.assertEqual(replay.snapshot(self.root, self.pin), self.blobs)

    def test_repinned_changed_aggregate_fails_comparison(self) -> None:
        data = json.loads(self.blobs["aggregates.json"])
        data["rows"][0]["removed_pass"] -= 1
        pin = self.repin("aggregates.json", data)
        verified = replay.snapshot(self.root, pin)
        self.assertEqual(
            replay.produce(verified["aggregates.json"])["removed_pass_max"], 5
        )
        with self.assertRaisesRegex(replay.Rejected, "recorded claims do not match"):
            replay.replay(self.root, pin)

    def test_reference_is_not_producer_input(self) -> None:
        expected = replay.produce(self.blobs["aggregates.json"])
        reference = json.loads(self.blobs["reference.json"])
        reference["claims"]["largest_gain_centi_pp"] += 1
        pin = self.repin("reference.json", reference)
        verified = replay.snapshot(self.root, pin)
        self.assertEqual(replay.produce(verified["aggregates.json"]), expected)
        with self.assertRaisesRegex(replay.Rejected, "recorded claims do not match"):
            replay.replay(self.root, pin)

    def test_reference_rejects_unexpected_claim(self) -> None:
        reference = json.loads(self.blobs["reference.json"])
        reference["claims"]["invented_metric"] = 0
        pin = self.repin("reference.json", reference)
        with self.assertRaisesRegex(replay.Rejected, "unexpected object fields"):
            replay.replay(self.root, pin)

    def test_invalid_denominator_and_count_type(self) -> None:
        data = json.loads(self.blobs["aggregates.json"])
        data["census"]["before"] += 1
        with self.assertRaisesRegex(replay.Rejected, "denominator does not match"):
            replay.produce(replay.canonical(data))
        data["census"]["before"] -= 1
        data["rows"][0]["removed_pass"] = True
        with self.assertRaisesRegex(replay.Rejected, "invalid integer: removed_pass"):
            replay.produce(replay.canonical(data))
        data["rows"][0]["removed_pass"] = 6
        data["rows"][0]["unchanged_disagreements"] = 1
        with self.assertRaisesRegex(
            replay.Rejected, "invalid integer: unchanged disagreements"
        ):
            replay.produce(replay.canonical(data))

    def test_missing_extra_duplicate_aggregate_rows(self) -> None:
        data = json.loads(self.blobs["aggregates.json"])
        row = data["rows"].pop()
        with self.assertRaisesRegex(replay.Rejected, "incorrect aggregate row count"):
            replay.produce(replay.canonical(data))
        data["rows"].extend([row, row.copy()])
        with self.assertRaisesRegex(replay.Rejected, "incorrect aggregate row count"):
            replay.produce(replay.canonical(data))
        data["rows"].pop(0)
        with self.assertRaisesRegex(
            replay.Rejected, "duplicate aggregate row identity"
        ):
            replay.produce(replay.canonical(data))

    def test_wrong_pin_size_and_hash(self) -> None:
        with self.assertRaisesRegex(replay.Rejected, "manifest pin mismatch"):
            replay.snapshot(self.root, "0" * 64)
        path = self.root / "aggregates.json"
        path.write_bytes(b"{}")
        with self.assertRaisesRegex(replay.Rejected, "member size mismatch"):
            replay.snapshot(self.root, self.pin)
        path.write_bytes(self.blobs["aggregates.json"].replace(b"399", b"398", 1))
        with self.assertRaisesRegex(replay.Rejected, "member hash mismatch"):
            replay.snapshot(self.root, self.pin)

    def test_missing_extra_cache_and_undeclared_directory(self) -> None:
        path = self.root / ".github/workflows/extra.yml"
        path.touch()
        with self.assertRaisesRegex(replay.Rejected, "unexpected directory inventory"):
            replay.snapshot(self.root, self.pin)
        path.unlink()
        cache = self.root / "__pycache__"
        cache.mkdir()
        (cache / "replay.cpython-312.pyc").touch()
        with self.assertRaisesRegex(replay.Rejected, "unexpected directory inventory"):
            replay.snapshot(self.root, self.pin)
        (cache / "replay.cpython-312.pyc").unlink()
        cache.rmdir()
        (self.root / "reference.json").unlink()
        with self.assertRaisesRegex(replay.Rejected, "unexpected directory inventory"):
            replay.snapshot(self.root, self.pin)

    def test_missing_community_file(self) -> None:
        for name in ("CODE_OF_CONDUCT.md", "CONTRIBUTING.md"):
            with self.subTest(name=name):
                path = self.root / name
                path.unlink()
                with self.assertRaisesRegex(
                    replay.Rejected, "unexpected directory inventory"
                ):
                    replay.snapshot(self.root, self.pin)
                path.write_bytes(self.blobs[name])
                path.chmod(0o644)
        self.assertEqual(replay.snapshot(self.root, self.pin), self.blobs)

    def test_bad_mode_symlink_hardlink_and_fifo(self) -> None:
        path = self.root / "aggregates.json"
        path.chmod(0o755)
        with self.assertRaisesRegex(
            replay.Rejected, "bad member type, mode or link count"
        ):
            replay.snapshot(self.root, self.pin)
        path.chmod(0o644)
        target = Path(self.enterContext(tempfile.TemporaryDirectory())) / "alias"
        os.link(path, target)
        with self.assertRaisesRegex(
            replay.Rejected, "bad member type, mode or link count"
        ):
            replay.snapshot(self.root, self.pin)
        path.unlink()
        path.symlink_to(target)
        with self.assertRaises(OSError) as caught:
            replay.snapshot(self.root, self.pin)
        self.assertEqual(caught.exception.errno, errno.ELOOP)
        path.unlink()
        os.mkfifo(path, 0o644)
        with self.assertRaisesRegex(
            replay.Rejected, "bad member type, mode or link count"
        ):
            replay.snapshot(self.root, self.pin)

    def test_manifest_duplicate_keys_paths_empty_and_traversal(self) -> None:
        raw = self.manifest.replace(b'"schema": 1', b'"schema": 1, "schema": 1')
        (self.root / replay.MANIFEST).write_bytes(raw)
        with self.assertRaisesRegex(replay.Rejected, "duplicate JSON key"):
            replay.snapshot(self.root, replay.digest(raw))
        manifest = json.loads(self.manifest)
        manifest["files"].append(manifest["files"][0].copy())
        with self.assertRaisesRegex(replay.Rejected, "duplicated or out of order"):
            replay.snapshot(self.root, self.set_manifest(manifest))
        manifest["files"][0]["path"] = "../aggregates.json"
        with self.assertRaisesRegex(replay.Rejected, "unexpected manifest path"):
            replay.snapshot(self.root, self.set_manifest(manifest))
        manifest["files"] = []
        with self.assertRaisesRegex(
            replay.Rejected, "empty or invalid manifest inventory"
        ):
            replay.snapshot(self.root, self.set_manifest(manifest))

    def test_changed_counts_use_each_release(self) -> None:
        data = json.loads(self.blobs["aggregates.json"])
        data["rows"][0]["changed_after_pass"] = 4
        result = replay.produce(replay.canonical(data))
        # The old rate stays at 268/399; the new rate becomes 263/378.
        self.assertEqual(result["smallest_gain_centi_pp"], 241)

    def test_replay_uses_verified_bytes(self) -> None:
        take_snapshot = replay.snapshot

        def replace_after_verification(root: Path, pin: str) -> dict[str, bytes]:
            verified = take_snapshot(root, pin)
            (root / "aggregates.json").write_bytes(b"{}")
            (root / "reference.json").write_bytes(b"{}")
            return verified

        with patch.object(replay, "snapshot", side_effect=replace_after_verification):
            result = replay.replay(self.root, self.pin)
        self.assertEqual(result, json.loads(self.blobs["reference.json"])["claims"])
