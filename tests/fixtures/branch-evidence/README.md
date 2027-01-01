# Branch-evidence fixtures (real producer output)

Generated 2026-12-30 on Linux by `generate.sh` from the programs in `src/`.
The only edit is that the temporary build directory was replaced by `/work`.
Expected counts in `test_branch_evidence.py` are derived by hand from those
sources; `producer-summaries.txt` is `lcov --summary` output. Neither comes
from `coverwhy_branch_evidence.py`.

| reports | producer |
|---|---|
| coveragepy*.{json,info,xml} | coverage.py 7.18.1 (branch; `-nobranch` without; `-shard2` other inputs) |
| gcc*.info, gxx.info | gcc/g++ 13, lcov 2.0 geninfo, `--rc branch_coverage=1` (`-nobranch` without) |
| gcc-lcov-merged.info | `lcov -a gcc.info gcc-shard2.info` |
| jacoco.jacocoxml | JaCoCo 0.8.13 agent and CLI, OpenJDK 21 |
| c8.{info,xml} | c8 12.0.0, Node 22 |
| nyc.{info,xml} | nyc 18.0.0 (Istanbul), Node 22 |

The JaCoCo jars come from Maven Central (`org.jacoco:org.jacoco.agent:0.8.13:jar:runtime`,
`org.jacoco:org.jacoco.cli:0.8.13:jar:nodeps`); c8 and nyc from `npm install c8 nyc`.

```sh
COVERAGE=/path/to/coverage ./generate.sh OUT agent.jar cli.jar NODE_PREFIX
```
