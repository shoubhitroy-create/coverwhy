package tax;

public final class TaxCalc {
    private TaxCalc() {
    }

    public static int computeTaxCents(int amountCents, boolean exempt) {
        if (amountCents < 0) {
            throw new IllegalArgumentException("amountCents must be nonnegative");
        }
        if (exempt) {
            return 0;
        }
        return (amountCents * 10) / 100;
    }
}
