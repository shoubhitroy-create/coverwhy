package shared;
public class A {
    static int f(boolean flag) {
        if (flag) {
            return 11;
        }
        return 22;
    }
    public static void main(String[] args) {
        f(Boolean.parseBoolean(args[0]));
    }
}
