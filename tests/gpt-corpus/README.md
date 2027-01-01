# Four native jobs in a two-language checkout

Run `python3 tests/gpt-corpus/regenerate.py /tmp/new-cw-corpus` with a fresh, absent output directory. Use Node 24.24.0 and GCC/gcov 14.2.0. Rerun from the checkout with `CW_NATIVE_CORPUS=/tmp/new-cw-corpus python3 -m unittest -v test_gpt_corpus`. No packages or network required. Temporary directory names, diagnostic PIDs and test timing can vary. Compare independent measurements and re-read the new manifest when regenerating. The manifest records local file hashes, not authenticated producer provenance.

The four extensionless files in reports are unedited native reports. Node's TAP and JUnit sidecars are UTF-8 text in the matching JSON file. Recover exact bytes with `json.loads(path.read_bytes())["xml"].encode("utf8")`. Node reported a listener-count warning using three simultaneous reporters. All three outputs were checked against the expected exit and source evidence. The warning and process results are in commands.json.

The independent hand-labeled expected.json uses C control flow with gcov's source listing and JavaScript line complements from Node's separate TAP summary. C lines 5 and 11 are unmeasured, line 6 is measured with zero hits. Node counts its own physical line set, including braces. These counts do not imply identical producer semantics.

| Selected jobs | Covered / measured lines | Native outcome |
| --- | --- | --- |
| C positive | 6 / 9 | pass |
| C both | 8 / 9 | both pass |
| JS positive | 6 / 10 | pass |
| JS negative | 7 / 10 | intentional assertion failure |
| JS both | 8 / 10 | one fails |
| All four | 16 / 19 | one fails |

Native Node reports each show two of three branches. Their branch identity sets differ, so the combined branch count must remain unavailable. GCOV was invoked without branch instrumentation reporting. The all-job count is a selected line union, never a CI verdict. No product parser or provider is involved in generation.
