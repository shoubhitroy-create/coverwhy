package demo;

public class Shapes {
    static int over(int a) {
        return a;
    }
    static int over(int a, int b) {
        return a + b;
    }
    static <T> T pick(T a) {
        return a;
    }
    static class Inner {
        int used() {
            return 1;
        }
        int unused() {
            return 2;
        }
    }
    enum Color { RED }
    record Point(int x) { }
    public static void main(String[] args) {
        java.util.function.IntUnaryOperator op = q -> q + 1;
        java.util.function.IntUnaryOperator never = q -> q - 1;
        int s = over(1) + pick(2) + new Inner().used() + op.applyAsInt(1) + Color.RED.ordinal() + new Point(1).x();
        System.out.println(s);
    }
}
