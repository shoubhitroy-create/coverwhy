package tax;

public final class TaxCalcTest {
    public static void main(String[] args) {
        if (TaxCalc.computeTaxCents(1000, false) != 100) {
            System.err.println("taxable computation failed");
            System.exit(1);
        }
        if (TaxCalc.computeTaxCents(1000, true) != 0) {
            System.err.println("exempt computation failed");
            System.exit(1);
        }
        if ("java-tax".equals(System.getenv("COVERWHY_MONOREPO_FAIL_JOB"))) {
            System.err.println("intentional native test failure probe for java-tax");
            System.exit(1);
        }
        System.out.println("java-tax plain Java tests passed (2 checks); JaCoCo agent unavailable offline");
    }
}
