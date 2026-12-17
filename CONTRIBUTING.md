# Contributing to Benchmark Correction Lineage

This reader checks the arithmetic of a recorded benchmark comparison. It does
not run the benchmark. Contributions should keep the replay small, offline and
independent of the original study environment.

## Pull requests

1. Read the [Code of Conduct](CODE_OF_CONDUCT.md) and [release notice](NOTICE.md).
2. Branch from `main`. Add a focused test for a behavior change and update the
   [README](README.md) if a command or requirement changes.
3. Update `TREE.json` for intentionally changed reader files. Run the offline
   checks in the README from a clean extraction with Python 3.12.

Keep `aggregates.json` as producer input and `reference.json` as a separate
comparison record. Do not change recorded counts, denominators or expected
values to make a test pass. If you find a discrepancy, describe it with a
synthetic example; do not include task identities, predictions, raw records,
private notes or operational workflows.

## Contributor License Agreement

Pull requests need a [Contributor License Agreement](https://code.facebook.com/cla).
You only need to complete it once for Meta's open-source projects.

## Reporting a problem

For replay bugs, include the reader revision, Python version, command and a
minimal synthetic example. Do not post private records or security issues in a
public issue. For security issues, use [Meta's bug bounty](https://bugbounty.meta.com/).

## License

Code contributions are licensed under the [MIT license](LICENSE). See the
[release notice](NOTICE.md) for the separate status of the recorded data.
