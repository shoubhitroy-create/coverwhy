'use strict';
function used(x) { return x; }
function unused() { return 0; }
class A { run() { return 1; } }
class B { run() { return 2; } }
used(1);
new A().run();
[1].map((v) => v);
