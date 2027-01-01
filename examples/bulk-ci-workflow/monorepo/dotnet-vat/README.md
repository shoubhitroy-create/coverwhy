# dotnet-vat (Offline coverlet Note)

`dotnet-vat` is included in layout discovery (`Vat.csproj`) to exercise
multi-language monorepo detection. Generating a real Cobertura XML report via
`coverlet.collector` requires cached NuGet packages. In strict offline
environments without a populated NuGet cache, `run.sh` honestly marks
`dotnet-vat` as `unavailable` rather than downloading packages or fabricating a
Cobertura report.
