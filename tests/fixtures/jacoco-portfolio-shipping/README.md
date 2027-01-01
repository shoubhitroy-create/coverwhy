# Controlled independent grouped shipping project

These are intact native Java 21.0.13.1 / JaCoCo 0.8.13 XMLFormatter reports
generated for a distinct controlled local shipping project (two separately
compiled modules, Freight.java and Insurance.java), not the existing
billing/shared Calc.java fixture. Native root LINE counters are 9/13 at base
(5/7 freight and 4/6 insurance) and 11/13 at head (6/7 and 5/6). Base runs each
module once on its true path; head appends the false path. The native report
uses group paths one/classes and two/classes; the caller mapping assigns
freight/classes and insurance/classes. A line count is the native reported
group-qualified line count, not unique source across repositories.

Native source and exporter recipe:

```java
// one/src/ship/Freight.java
package ship;
public class Freight {
    static int quote(boolean express) {
        int base = 3;
        if (express) {
            return base + 5;
        }
        return base;
    }
    public static void main(String[] args) {
        quote(args[0].equals("yes"));
    }
}
```

```java
// two/src/ship/Insurance.java
package ship;
public class Insurance {
    static int quote(boolean premium) {
        if (premium) {
            return 12;
        }
        return 4;
    }
    public static void main(String[] args) {
        quote(args[0].equals("yes"));
    }
}
```

Compile each with `javac -g -d MODULE/classes MODULE/src/ship/CLASS.java`.
Instrument both with the JaCoCo runtime agent 0.8.13 and distinct
`destfile=MODULE.exec`: true path with `append=false`, then false path with
`append=true`. For each stage, load both .exec files with JaCoCo's
ExecFileLoader, analyze each module's compiled classes separately using
Analyzer and CoverageBuilder, visit XMLFormatter report group "shipping",
visit child group "one" or "two", then visit each module bundle "classes"
with its source directory locator. This yields the intact native base.xml
and head.xml. No host, provider, or third-party repository was contacted.
