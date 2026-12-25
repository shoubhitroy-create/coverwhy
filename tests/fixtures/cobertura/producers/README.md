# More Cobertura producers, Coverlet first

Made 2026-12-26 on Linux. Used by `test_cobertura_producers.py`. The sources in
`src/` were written for this and carry the expected result: `//@+-` marks a
measurable line, `+` run and `-` not run, one column per test program. The C#
marks were written before the first run and matched Coverlet on every line. The
only edit to the reports is the scratch directory, replaced by `work`.

## Level 1: the producer was run

| report | producer | producer's covered/valid | marked lines |
|---|---|---|---|
| coverlet-tests-a.xml | Coverlet 10.1.1 console | 26/47 | 26/47 |
| coverlet-tests-b.xml | same, second test program, two modules | 25/51 | 25/51 |
| coverlet-merged.xml | same, `--merge-with` run A | 39/51 | 39/51 |
| coverlet-sourcelink.xml | same, `--use-source-link` | 26/47 | 26/47 |
| coverlet-linked.xml | same, one file compiled into two modules | 10/14 | **7/8** |
| coverlet-one-file.xml | same, one source file in total | 1/2 | 1/2 |
| gocover.xml | gocover-cobertura 1.6.0, Go 1.27.5 | 7/11 | 7/11 (from `gocover-input.out`) |
| simplecov.xml | simplecov-cobertura 3.2.0, SimpleCov 0.22.0, Ruby 3.3.6 | 9/11 | 9/11 |
| java-cobertura.xml | Cobertura 2.1.1 (Ubuntu package) | 11/13 | 11/13, see below |
| jacoco-cover2cover.xml | JaCoCo 0.8.11, cover2cover 3f78052 | none written | 11/14, as JaCoCo's own counter |

- `coverlet-linked.xml`: Coverlet adds up modules, so a source file compiled
  into two of them counts twice (6 lines of `Guard.cs`). CoverWhy counts a
  source line once and adds a note.
- `java-cobertura.xml`: the tool warned that it could not instrument the
  anonymous class `Calc$1`, so line 24 is missing. JaCoCo does report it.
- For Go, marks guessed by hand were wrong about closing braces, so the oracle
  is the raw coverprofile instead.

### How Coverlet was run, and how that differs from the NuGet package

nuget.org was refused by the network policy, so `coverlet.collector`,
`coverlet.msbuild`, xunit and MSTest could not be used. `coverlet.core` and
`coverlet.console` were compiled from the official tag v10.1.1 (a84a5a9), with
Mono.Cecil 0.11.6 compiled from its tag (5de7d8c) and the other libraries taken
from Ubuntu's .NET SDK 10.0.116. Differences from the shipped package: own
project files, those library builds, and the tracker template compiled for
net8.0 instead of netstandard2.0. The measured programs are plain console
programs (net8.0, Debug), not a test framework.

Coverlet v6.0.4 (2a6f949), core library plus a small driver replacing its
option parsing, gave the same bytes as `coverlet-tests-b.xml` but for the
timestamp.

```sh
dotnet coverlet.console.dll TestsA.dll --target dotnet --targetargs TestsA.dll -o out/ -f cobertura -f lcov -f json
go test ./... -coverprofile=go.out -covermode=count && gocover-cobertura < go.out > gocover.xml
ruby -I <each lib> run.rb
cobertura-instrument --datafile c.ser --destination inst classes   # then run, then cobertura-report --format xml
python cover2cover.py jacoco.xml src   # its Python 2 output, printed as b'...' on Python 3, was unwrapped
```

## Level 2: a published report was parsed

From danielpalme/ReportGenerator at eef1c3ac3179dee399f45de517f8138210e4d59e
(Apache-2.0), under `src/Testprojects/`. Not copied here; SHA-256 prefix and
counts only. "Own count" is a separate ElementTree script.

| file | SHA-256 | producer | own count | CoverWhy |
|---|---|---|---|---|
| CSharp/Reports/Cobertura_coverlet.xml | 4f56bcf771ed45cd | 156/255 | 156/255 | same |
| CSharp/Reports/Cobertura_dotnet-coverage.xml | 52738061e71771d5 | 163/235 | 158/221 | same, notes |
| CSharp/Reports/Cobertura_dotnettest.xml | 27b887a88a87d253 | 163/235 | 158/221 | same, notes |
| CSharp/Reports/Cobertura_dotnettest_old.xml | 48493cb93657efd5 | 3639/14183 | 136/199 | same, notes |
| CSharp/Reports/Cobertura_altcover.xml | 25952877e7dcbe1f | rate only | 116/174 | same, note |
| C++/Reports/Cobertura_CPPCoverage.xml | 8260c186f3d45649 | rate only | 0/2 | same, note |
| Java/Reports/Cobertura2.1.1.xml | 68f04d200b68c1b5 | 24/36 | 24/36 | same |
| Java/Reports/Cobertura2.1.1-MultiSource.xml | 25f723c6afc50e7b | 24/36 | 24/36 | same, note |
| Other/Cobertura_Istanbul.xml | 987c18eb8ba59915 | 1452/11340 | 1452/11340 | same |
| Other/Cobertura_Swift.xml | 12213796e89dd7db | 1/2 | 1/2 | **rejected**: `<class>` directly in `<package>` |

Their `coverlet.ps1` shows the Coverlet one came from `dotnet test
/p:CollectCoverage=true` (coverlet.msbuild) in a Windows checkout, with paths
then rewritten to `C:\temp`. Microsoft's `lines-valid` (235) is the number of
method-level records; the same line in several methods or classes is counted
again. The 14183 in the old file is not explained by its records.

## Level 3: only the source was read

Coverlet's `CoberturaReporter.cs` at both tags; the collector, MSBuild and MTP
integrations call the same reporter.

- `filename` is relative to the longest folder shared by all measured files, so
  loading one more module renames every file (compare reports A and B).
- 6.0.4 writes `\` on Windows, 10.1.1 always `/`.
- With `DeterministicReport` names look like `/_/src/...`; not run.
- `coverlet.collector` writes to `TestResults/<random guid>/` (its docs).

## Other tools on the same reports

| report | ReportGenerator 5.6.4 | pycobertura 4.1.0 statements/misses |
|---|---|---|
| coverlet-tests-a.xml | 26/47 | 47/24 |
| coverlet-linked.xml | 10/14 | 14/6 |
| jacoco-cover2cover.xml | not run | 38/13 (every class repeats its file's lines) |

ReportGenerator merges reports A and B to 39/51, as Coverlet's own merge does.

## Still unverified

The NuGet packages of Coverlet, a real xunit/MSTest run, or
deterministic reports, and any run on Windows made for this project.
nuget.org, rubygems.org and repo1.maven.org answered 403; proxy.golang.org did
not resolve, so Go fetched the modules directly, checked against `go.sum`.
