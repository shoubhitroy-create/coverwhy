# Native two-module JaCoCo line evidence

The two self-authored modules deliberately share the Java package `shared`
and source basename `A.java`, but live under distinct repository project
prefixes `one/src` and `two/src`. Their controlled local Git patch modifies
both branch-return lines in each module.

Native reports were generated with OpenJDK 21.0.13.1 and official JaCoCo
0.8.16 from separate class directories, using `javac -g`, the JaCoCo Java
agent, one run per Boolean choice, and `jacococli report`. Each module's two
execution data files were also combined by native `jacococli merge` to
produce its independent `combined.xml` control. The two requested module
prefixes map distinct actual source files despite identical sourcefile keys
in the reports. No suffix or inferred module name is used.

Both modules' single true-run reports cover 2/4 changed lines. Combining
module one's true and false native shards with module two's true shard
covers 3/4 changed lines, exactly the same as the native combined report
for module one plus the single report for module two.

The fixture receipt array binds exact native report bytes to the genuine
local candidate Git revision in `revisions` and the fixed producer/compiler
configuration. The receipt remains a caller assertion, not independently
authenticated coverage provenance.
