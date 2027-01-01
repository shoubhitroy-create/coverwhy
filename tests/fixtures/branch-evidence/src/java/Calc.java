public class Calc {
    static int classify(int n) {
        if (n < 0)
            return -1;
        return 1;
    }
    static int both(boolean a) {
        int x;
        if (a)
            x = 1;
        else
            x = 2;
        return x;
    }
    static int compound(boolean a, boolean b) {
        if (a && b)
            return 1;
        return 0;
    }
    static int total(int[] items) {
        int out = 0;
        for (int item : items)
            out += item;
        return out;
    }
    static int never(int a) {
        while (a != 0)
            a--;
        return a;
    }
    static int pick(int k) {
        switch (k) {
            case 0: return 10;
            case 1: return 11;
            default: return 12;
        }
    }
    static int caught(String s) {
        try {
            return s.length();
        } catch (NullPointerException e) {
            return -1;
        }
    }
}
