# Benchmark Correction Lineage: recorded coverage replay

A newer benchmark version can yield a higher pass rate even when performance on unchanged tasks does not move. This reader checks one recorded example of task composition across benchmark versions. It reconstructs the version-level pass rates from recorded counts; it does not run the benchmark.

## Run offline

Use Linux and CPython 3.12; there are no third-party runtime dependencies. Run in an isolated network namespace or an equivalent offline sandbox. Start with a fresh extraction with 0755 directories and 0644 files, without VCS metadata or local caches inside it. Take the SHA-256 of `TREE.json` from the independently pinned source revision or export receipt, not from the extraction being checked. Use that value as `pin` below:

```sh
python3.12 -I -B replay.py verify --manifest-sha256 "$pin"
python3.12 -I -B replay.py replay --manifest-sha256 "$pin"
python3.12 -B -s -m unittest discover -s tests -p test_replay.py -v
python3.12 -I -B replay.py verify --manifest-sha256 "$pin"
```

`verify` checks the exact inventory plus file hashes, sizes, types and modes. `replay` checks that inventory, then derives the claims from `aggregates.json` without consulting `reference.json`; only the comparator receives the reference. Success writes JSON to stdout and exits zero. Integrity, schema and claim mismatches exit nonzero. There is no output path or persistent output state. The workflow takes its manifest pin from the checked-out Git commit and runs the checks in a new Linux user and network namespace against a clean archive of that commit. The runner must support unprivileged namespaces; if it cannot start one, verification stops. Checkout and interpreter setup happen before that isolated step. A manifest does not authenticate a hostile replacement commit.

## What the comparison covers

The older release contains 399 tasks and the newer release contains 378. The two releases share 373 unchanged tasks and five tasks with changed tests; the older release also has 21 removed tasks. For each of six anonymous model records, the reader adds the passes in the applicable task groups, divides by that release's task count, and rounds the difference to the nearest hundredth of a percentage point (ties to even). It compares the endpoints of those six gains and the number of passes on the 21 removed tasks, together with the three group sizes and the number of models. These eight scalars encode seven registered claim records; the removed-pass range contributes two endpoints.

The input contains task counts and per-model pass counts, not task identities, model identities, examples or predictions. The reference is a separate translation of the corresponding entries in the corrected claim registry. This checks the arithmetic and agreement between those records. It does not establish upstream measurement validity, agreement on individual changed tasks, or that the observation generalizes. The agent-security case, operational benchmark materials, human work, and the rest of the paper are outside this replay. See `NOTICE.md` for release status.

## License

The reader code uses the MIT license in [LICENSE](LICENSE).
