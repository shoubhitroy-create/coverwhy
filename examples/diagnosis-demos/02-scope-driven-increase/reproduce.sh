#!/usr/bin/env bash
# Same commit, same tests; only the package pattern given to `go test` differs.
. "$(dirname "$0")/../common.sh"
checkout https://github.com/BurntSushi/toml.git d733fc535e4a9f3c454e421a87b90ade5d49bf31 "$WORK/toml"
cd "$WORK/toml"
export GOFLAGS=-mod=readonly GOTOOLCHAIN=local
record "go version" go version
record "go test -count=1 -coverprofile=base.out ./..." sh -c "go test -count=1 -coverprofile='$OUT/reports/base.out' ./... | sed -E 's/[0-9.]+s/TIME/'"
record "go test -count=1 -coverprofile=head.out ." sh -c "go test -count=1 -coverprofile='$OUT/reports/head.out' . | sed -E 's/[0-9.]+s/TIME/'"
record "go tool cover -func=base.out | tail -1" sh -c "go tool cover -func='$OUT/reports/base.out' | tail -1"
record "go tool cover -func=head.out | tail -1" sh -c "go tool cover -func='$OUT/reports/head.out' | tail -1"
record "diff <(go tool cover -func=base.out) <(go tool cover -func=head.out) | grep -c '^<'   # functions only in base, plus the total line" \
  sh -c "go tool cover -func='$OUT/reports/base.out' > '$WORK/b'; go tool cover -func='$OUT/reports/head.out' > '$WORK/h'; diff '$WORK/b' '$WORK/h' | grep -c '^<'"
