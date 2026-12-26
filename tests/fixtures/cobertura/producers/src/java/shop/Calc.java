package shop;

public class Calc { //@+
    interface Op {
        int apply(int x);
    }

    static class Neg implements Op { //@+
        public int apply(int x) {
            return -x; //@+
        }
    }

    int sign(int x) {
        if (x < 0) { //@+
            return -1; //@+
        }
        return 1; //@-
    }

    Op anon() {
        return new Op() { //@+
            public int apply(int x) {
                return x; //@-
            }
        };
    }
}
