package shop;

public class Main { //@-
    public static void main(String[] args) {
        Calc c = new Calc(); //@+
        c.sign(-1); //@+
        c.anon(); //@+
        new Calc.Neg().apply(1); //@+
    } //@+
}
