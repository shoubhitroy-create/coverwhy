# 02: Less code was measured

Same commit, same tests. The base run measures every package (`./...`), the head run only the root package (`.`).

| | `./...` | `.` |
| --- | ---: | ---: |
| Covered statements | 1627 | 1627 |
| Measured statements | 2378 | 1735 |
| Coverage | 68.42% | 93.78% |

Coverage rises by 25.36 points and not one more statement is covered.

## Source

- [BurntSushi/toml](https://github.com/BurntSushi/toml) at [`d733fc535e4a9f3c454e421a87b90ade5d49bf31`](https://github.com/BurntSushi/toml/tree/d733fc535e4a9f3c454e421a87b90ade5d49bf31), MIT licence
- Go 1.27.5, linux/amd64
- We chose both package patterns to show the effect. This is not a change the project made, and the project does not use or endorse CoverWhy.

## Commands

[`reproduce.sh`](reproduce.sh) does everything. The measurement:

```sh
go test -count=1 -coverprofile=base.out ./...
go test -count=1 -coverprofile=head.out .
```

Compare, from the repository root:

```sh
D=examples/diagnosis-demos/02-scope-driven-increase/reports
python3 coverwhy.py $D/base.out $D/head.out --explain
```

## Expected counts, by hand

Ten files are only in the base report, all with 0 covered statements:

15+16+42+28+50+105+300+70+2+15 = **643**, and 2378 - 643 = **1735**.

## What existing tools say

Full output is in [`existing-tools.txt`](existing-tools.txt).

- `go tool cover -func`: total 68.5%, then 93.8%. It does not compare two profiles or explain the jump.
- `go test ./...` itself prints seven packages at `0.0%` that the second run does not mention.

**Already solved?** Mostly. Anyone who reads both `go test` logs side by side can see it. Go has no built-in comparison, so somebody has to look.

## What CoverWhy adds

> The percentage increased because less code was measured. The number of covered statements did not increase.

It lists the ten files. With `--strict-scope` it exits 1 when the file lists differ, so CI can stop on it.

## What CoverWhy cannot conclude

- Whether the files were deleted, renamed or just not measured. Here they still exist.
- Whether leaving them out is wrong. Excluding commands and test helpers is often reasonable.
- That those packages are untested. `internal/toml-test` runs during the root tests, but Go does not credit it without `-coverpkg`.
