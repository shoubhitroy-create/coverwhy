public final class Tax {
    public static int compute(int cents, int percent) {
        if (percent <= 0) {
            return 0;
        }
        return (cents * percent) / 100;
    }
}
