The XML is an intact native Java 21 / JaCoCo 0.8.13 XMLFormatter output from
two separately compiled controlled Calc.java modules. Their source package
and sourcefilename match; differing return constants yield distinct bytecode.
One execution takes the true path, the other the false path. The native root
has 8/12 lines and 2/4 branch outcomes; each module has 4/6 lines and 1/2
branches. The native display names "Billing Core" and "Shared API" appear in
nested module/bundle group hierarchies. The report is not edited to create the
mapping example. No real project data, provider upload, or hosted service was
used.


Additional intact native comparison reports were generated from the same
controlled Java 21 / JaCoCo 0.8.13 module programs. Each compiled program
contains pick(boolean), main(String[]) and the implicit unexecuted constructor:
pick returns one of two constants; the distinct modules use constants 2/4
and 3/5. Each module is instrumented with the native runtime agent. For
`native-display-groups-head.xml`, run both yes and no choices with append=true
on the second execution per module, then generate grouped XML via JaCoCo
XMLFormatter, Analyzer, and CoverageBuilder. Native root counters: 10/12 lines,
4/4 branches, 28/34 instructions, 4/6 methods. Names and memberships are the same
as the baseline XML. `native-display-groups-one.xml` uses the same two
executions but visits only the Billing Core module/bundle in the native
exporter; root 5/6 lines, 2/2 branches, 14/17 instructions and 2/3 methods.
`native-display-groups-expanded.xml` adds
`public static int unused() { return 9; }` to Billing Core's existing Calc.java,
recompiles that module, runs both choices in both modules, and exports both
groups. Native root 10/13 lines, 4/4 branches, 28/36 instructions, 4/7 methods.
All three files are unchanged native XML; tests use separately labeled
controlled reduced-metadata projections only for unavailable optional metrics.
