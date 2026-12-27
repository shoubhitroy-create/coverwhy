package fixtures;
public class A {
    public static int f(int x) {
        if (x > 0) {
            return 10;
        }
        return 2;
    }
    public static int missed() {
        return 30;
    }
    static class Nested {
        static int v() { return 4; }
    }
    public static void main(String[] args) {
        if (f(1) < 0) throw new AssertionError();
        Nested.v();
    }
}
