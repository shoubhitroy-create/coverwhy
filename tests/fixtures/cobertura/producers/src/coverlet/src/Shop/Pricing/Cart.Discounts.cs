using System.Linq;

namespace Shop;

public partial class Cart
{
    public int Total(bool member)
    { //@-+
        int sum = _prices.Sum(); //@-+
        return member && sum > 10 ? sum - 1 : sum; //@-+
    } //@-+

    public int Refund()
    { //@--
        return 0; //@--
    } //@--
}
