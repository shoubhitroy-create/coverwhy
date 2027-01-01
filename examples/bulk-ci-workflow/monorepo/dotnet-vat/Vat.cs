namespace Bulk.Vat;

public static class VatCalculator
{
    public static int Compute(int cents, int percent)
    {
        if (percent <= 0)
        {
            return 0;
        }
        return (cents * percent) / 100;
    }
}
