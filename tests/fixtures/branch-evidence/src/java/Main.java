public class Main {
    public static void main(String[] args) {
        Calc.classify(5);
        Calc.both(true);
        Calc.both(false);
        Calc.compound(true, true);
        Calc.total(new int[] {1, 2});
        Calc.pick(1);
        Calc.caught(null);
        Plain.one();
    }
}
