package shared;
public class A {
    static int f(boolean flag) {
        if (flag) {
            return 33;
        }
        return 44;
    }
    public static void main(String[] args) {
        f(Boolean.parseBoolean(args[0]));
    }
}
