# Case study: why Django coverage rose after a refactor

Two real historical changes in [django-auth-adfs](https://github.com/snok/django-auth-adfs) illustrate why test counts and coverage percentages answer different questions. Reports were generated in a local disposable environment using the project's Django test runner. The upstream project was not contacted or modified. This is an educational reproduction, not an external adoption or endorsement claim.

## Case 1: a refactor changed measured line counts

The parent [5ea3c87](https://github.com/snok/django-auth-adfs/commit/5ea3c87036461e727132efbdfba6d30d17a3687f) precedes [3fd34c7](https://github.com/snok/django-auth-adfs/commit/3fd34c7fad0fd368d7ccb96dbb76e29b63ef760a), the October 17, 2024 commit consolidating request handling into a helper and changing MFA exception handling. The tests did not change between these revisions.

| Native coverage.py measurement | Parent | Refactor |
| --- | ---: | ---: |
| Passing tests | 59 | 59 |
| Covered executable lines | 484 | 485 |
| Measured executable lines | 567 | 562 |
| Missing executable lines | 83 | 77 |
| Executable-line coverage | 85.36% | 86.30% |
| Files measured | 11 | 11 |
| Reported excluded lines | 0 | 0 |

Coverage increased by 0.937 percentage points, but covered executable lines increased by only one and the denominator decreased by five.

CoverWhy 0.6.1's count-only comparison:

```text
484/567 (85.36%) -> 485/562 (86.30%) executable lines  +0.937 pp
Net covered executable lines: 484 -> 485 (+1); total measured executable lines: 567 -> 562 (-5). Line identity is unknown without source/diff data.
   +0.833 pp  both      178/206 -> 175/197  django_auth_adfs/backend.py
   +0.104 pp  both      17/24 -> 21/28  django_auth_adfs/rest_framework.py
```

The backend had three fewer covered lines and nine fewer measured lines; the REST Framework integration had four more covered lines and four more measured lines. These additive impacts account for the headline change. Both files remained in the report, so the JSON `scope_changed` flag is false for this pair. This is a change in measured executable-line counts, not a changed coverage configuration.

Counts alone do not identify the specific statements that ceased to be measured, establish semantic-path gains or losses, or show whether the refactor improved test quality.

## Case 2: more tests, unchanged coverage totals

The December 1, 2026 change [d18c2e4](https://github.com/snok/django-auth-adfs/commit/d18c2e4251069aa266e47f30efeffd7c81c6fb2a) adds tests for LoginRequiredMiddleware on top of [17cc921](https://github.com/snok/django-auth-adfs/commit/17cc92183c8be0439bc196641359488207bf3008). It changes tests and test configuration files, not the measured production package.

| Native coverage.py measurement | Parent | Added tests |
| --- | ---: | ---: |
| Passing tests | 59 | 61 |
| Covered executable lines | 487 | 487 |
| Measured executable lines | 564 | 564 |
| Executable-line coverage | 86.35% | 86.35% |
| Middleware covered/measured | 20/22 | 20/22 |

```text
487/564 (86.35%) -> 487/564 (86.35%) executable lines  +0.000 pp
```

The added assertions exercise middleware redirect and exemption behavior although the measured line totals are unchanged. Statement coverage measures execution of lines, not every behavior or assertion.

## Reproduce with native reports

The investigation used Linux, CPython 3.12.16, Django 4.2.18, Django REST Framework 3.15.2, coverage.py 7.18.0, and CoverWhy 0.6.1. The upstream project's existing .coveragerc measures only django_auth_adfs and was unchanged. All four suites reported OK with no skips or failures. The pinned dependencies below are for disposable historical reproduction, not production guidance.

```bash
set -euo pipefail
work="$(mktemp -d)"
git clone --filter=blob:none https://github.com/snok/django-auth-adfs.git "$work/django-auth-adfs"
uv venv --python 3.12.16 "$work/venv"
python="$work/venv/bin/python"

uv pip install --python "$python" \
    asgiref==3.14.0 certifi==2026.11.20 cffi==2.1.1 \
    charset-normalizer==3.5.3 coverage==7.18.0 coverwhy==0.6.1 \
    cryptography==43.0.1 django==4.2.18 django-filter==24.3 \
    djangorestframework==3.15.2 idna==3.22 mock==5.1.0 \
    pycparser==3.12 PyJWT==2.9.0 pyyaml==6.0.5 \
    requests==2.32.3 responses==0.25.3 sqlparse==0.6.1 urllib3==2.6.3

mkdir "$work/reports"
cd "$work/django-auth-adfs"
for rev in \
    5ea3c87036461e727132efbdfba6d30d17a3687f \
    3fd34c7fad0fd368d7ccb96dbb76e29b63ef760a \
    17cc92183c8be0439bc196641359488207bf3008 \
    d18c2e4251069aa266e47f30efeffd7c81c6fb2a
do
    git checkout --detach "$rev"
    export COVERAGE_FILE="$work/reports/$rev.coverage"
    "$python" -m coverage run manage.py test -v 1
    "$python" -m coverage json -o "$work/reports/$rev.json"
    "$python" -m coverage report
done

coverwhy="$work/venv/bin/coverwhy"
"$coverwhy" --version
"$coverwhy" \
    "$work/reports/5ea3c87036461e727132efbdfba6d30d17a3687f.json" \
    "$work/reports/3fd34c7fad0fd368d7ccb96dbb76e29b63ef760a.json"
"$coverwhy" \
    "$work/reports/17cc92183c8be0439bc196641359488207bf3008.json" \
    "$work/reports/d18c2e4251069aa266e47f30efeffd7c81c6fb2a.json"
```

All four reports use coverage.py JSON format 3 with branch_coverage false. The totals were independently reconciled against the file summaries.

```bash
"$python" - "$work/reports" <<'PY'
import json
import pathlib
import sys

for path in sorted(pathlib.Path(sys.argv[1]).glob("*.json")):
    report = json.loads(path.read_text())
    files = [f["summary"] for f in report["files"].values()]
    totals = report["totals"]
    for key in ("covered_lines", "num_statements", "excluded_lines"):
        assert sum(f[key] for f in files) == totals[key]
    print(path.stem, totals["covered_lines"], totals["num_statements"])
PY
```

Raw capture SHA-256 values from December 25, 2026 are shown below. Regenerated reports may differ because coverage.py includes timestamps.

| Revision | Capture SHA-256 |
| --- | --- |
| 5ea3c87036461e727132efbdfba6d30d17a3687f | `43bbfe7b7f8290452f3973c426f78da38cefb825268092475dd876d751e83992` |
| 3fd34c7fad0fd368d7ccb96dbb76e29b63ef760a | `67463999ef1c7c10d878b1ab8e0f80d1c1d9005a4d02c237ca0306b14d1cff37` |
| 17cc92183c8be0439bc196641359488207bf3008 | `022e1881b23256a3d08ee51d9d91962b166dc80b2b7a2b94dd4c0ce39abcb475` |
| d18c2e4251069aa266e47f30efeffd7c81c6fb2a | `a0e14e0b0cfac6ac22f87dc706346faeed801c0085522b79f91b7032d916692b` |

If you have two comparable native JSON reports from your own project, use [CoverWhy 0.6.1](https://pypi.org/project/coverwhy/0.6.1/) or the [browser demo](https://shoubhitroy-create.github.io/coverwhy/) locally (up to 10 MiB per report in the browser). Keep your existing CI gates. Voluntary feedback is welcome in the [trial discussion](https://github.com/shoubhitroy-create/coverwhy/discussions/30).
