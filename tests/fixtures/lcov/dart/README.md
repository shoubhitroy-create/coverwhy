# Dart and Flutter LCOV evidence

Collected 2026-12-26 on Linux x86_64. Three levels of evidence, not interchangeable.

## 1. Ran the producer: Dart (`dart-*.info`)

Dart SDK 2.17.6 (July 2022) from conda-forge, `dart-sdk-2.17.6-ha770c72_2.tar.bz2`,
sha256 `40c5339ba38160732578ac81d0b3f542731c254a6afab860f7d00037680b53b3` (matches the
channel index; its recipe repackages the official zip). Newer SDKs were not available.
pub.dev is blocked, so package:coverage and its dependencies came from dart-lang GitHub
checkouts wired up with a hand-written `package_config.json`:

| package | tag | commit |
|---|---|---|
| coverage | v1.6.0 | 40c8c7ebf637ddf2f4c64c0e9468afe728ba5738 |
| args | 2.3.1 | 73e8d3b55cbedc9765f8e266f3422d8914f8e62a |
| collection | 1.16.0 | 2bbb27bff8c4e48c27160160c3a2fdb9070ae303 |
| logging | 1.1.0 | f322480fb9d9e83e677c08db6d09067059f7ff74 |
| package_config | v2.1.0 | cff98c90acc457a3b0750f0a7da0e351a35e5d0c |
| path | 1.8.2 | a559e9d6c05a65a4777722bdc7c86c28acaf33a8 |
| source_maps | 0.10.10 | 6499ee3adac8d469e2953e2e8ba4bdb4c2fbef90 |
| source_span | 1.9.1 | ff03af16474ce91c89eb3bc28182866f4cb6dfb0 |
| stack_trace | 1.10.0 (untagged) | 4f824f61a3e2b44d5fb81725b0bcd095c94dae07 |
| string_scanner | 1.1.1 | 12598070ac8f248132bd877f21f99176cb67f7e6 |
| term_glyph | 1.2.1 | 741efdedf9da62ee66a06c295d36fa28f8780e24 |
| vm_service 10.0.0 | sdk 2.19.0 | 5b42fc09c981093abd0475e3630b9448ba6aa188 |

Deviation: coverage 1.6.0 asks for vm_service ^9.4.0; 10.0.0 was used.

The program is `shapes/` (written for this test). `ARG` is `a` or `b`, two shards:

    dart --pause-isolates-on-exit --disable-service-auth-codes --enable-vm-service=8181 --branch-coverage bin/check.dart ARG
    dart coverage/bin/collect_coverage.dart --wait-paused --uri=http://127.0.0.1:8181/ -o ARG.json --resume-isolates --scope-output=shapes
    dart coverage/bin/format_coverage.dart --packages=.dart_tool/package_config.json --lcov -i ARG.json -o ARG.info

- `dart-run-a`, `dart-run-b`: as above. Only edit: the build directory became `/work/shapes/`.
- `dart-run-a-functions-branches`: collected with `--function-coverage --branch-coverage`.
- `dart-run-b-relative`: `--function-coverage`, formatted with `--base-directory`; unedited.
- `dart-merged-format-coverage`: `format_coverage` given both JSON files.
- `dart-merged-lcov-2.0`: `lcov -a a.info -a b.info` (lcov 2.0-1).
- `dart-merged-lcov-2.3.1`: lcov 2.3.1, functions/branches report plus `b`, with
  `--branch-coverage --ignore-errors inconsistent,inconsistent`. Without the last flag lcov
  itself rejects Dart's branch records.

Both lcov summaries say 10 of 18 lines.

## 2. Parsed a published report (producer inferred, not run)

Copied unmodified, both MIT (`LICENSE.published-*`):

- `published-flutter-linux-paths.info`: github.com/ztalha6/TDD-Flutter at
  `c843c78c6366ac555d6f759375a8f4ea8e8efd31`, `coverage/lcov.info`.
- `published-dart-windows-paths.info`: github.com/srogers909/tactics-fc-engine at
  `8adcaf8a9236e308453c0de074f35991f18c4439`, `coverage/lcov.info`. A Dart (not Flutter)
  package; real `D:\...` paths, LF newlines.

Parsed but not copied (no licence, GPL, or redundant). `awk` and `lcov.py` agreed on all of
them. Each is `coverage/lcov.info` at the commit shown:

| repository | commit | files | lines | paths |
|---|---|---|---|---|
| Mo0Khaled/flutter-tdd-clean-architecture-resocoder-demo | a2f5ab4040e65f75b4662f24f9729c32ff89c788 | 10 | 56/62 | `lib\...` |
| thisisyusub/tdd-learn-example | 6d532baba9c95f91c60cd7d59de5fa6896af9964 | 16 | 117/122 | `lib\...` |
| queendevelopers/Flutter-Counter-Example-With-Tests | 2927afb3b8b921df6535a20d9985b8f2c8ab0e0c | 2 | 32/32 | `lib/...` |
| sr-Te/Flutter-CleanArchitecture-TDD | e2b22625417c30e454be5b82ea7cebacc587ea28 | 31 | 290/405 | `lib/...` |
| KuldeepRawat64/clean-flutter-poc | 0ff954e284e6a6caab77f82ed63501edc7318660 | 9 | 111/119 | `lib/...` |
| albinson-arias/record_result (Dart) | 4873e312c9884c0abedfd504a94fc7a04ee38e2f | 2 | 24/24 | `lib/...` |
| braglath/flutter_test_gen (Dart) | cc31470e94546af4167b6c557e4e3218e27181f5 | 13 | 415/496 | `lib/...` |

## 3. Read the source

- package:coverage 1.17.0-wip, dart-lang/tools at `23cb6c3dc0c6ab6199b12f989ed804cd4341e96d`,
  `pkgs/coverage/lib/src/formatter.dart`: `formatLcov` writes the same records as 1.6.0:
  SF, FN, FNDA (non-zero only), FNF, FNH, DA, LF, LH, BRDA, end_of_record. No TN, BRF or BRH.
- flutter/flutter at `df2f99c347cf048153998a8066f9884c18d8ab36`,
  `packages/flutter_tools/lib/src/test/coverage_collector.dart`: `flutter test --coverage`
  calls that `formatLcov` with paths relative to the current directory; `--merge-coverage`
  runs `lcov --add-tracefile`.

## Not verified

- Running `flutter test --coverage`: no Flutter SDK was found in the allowed registries, and
  storage.googleapis.com and pub.dev are blocked.
- Running a current (3.x) Dart SDK, `dart test`, or any producer on Windows.
- A real CRLF tracefile: every Windows-path report found uses LF. CRLF inputs are synthetic.
