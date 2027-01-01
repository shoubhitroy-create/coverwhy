# .NET — `unavailable_offline_coverage_tool`

Status: **`unavailable_offline_coverage_tool`**

Although the .NET SDKs (`10.0.115` and `8.0.134`) are installed on this host,
no offline NuGet packages are cached for testing or coverage collection:

- No `Microsoft.NET.Test.Sdk`
- No `xunit`, `nunit`, or `MSTest` package
- No `coverlet.collector` or `coverlet.msbuild`
- No `~/.nuget/packages/` cache (`dotnet build --no-restore` fails with `NETSDK1004`)

Per the kit's integrity rules, **no Cobertura XML or TRX/JUnit report is fabricated**.
Running `produce.py --language dotnet` explicitly exits non-zero and prints
`unavailable_offline_coverage_tool` unless you restore packages in a networked or
pre-warmed NuGet environment.

For saved, read-only Coverlet Cobertura examples, see
[`examples/workspace-kits/dotnet/`](../../../workspace-kits/dotnet/).
