using System.Collections.Generic;
using System.Linq;

namespace Shop;

// Marks: //@AB gives the expected state per test program (A, then B):
// '+' measurable and run, '-' measurable and not run. Unmarked lines are not
// measurable. Written by hand from the C# debug sequence-point rules.
public partial class Cart
{
    private readonly List<int> _prices = new(); //@++

    public string Owner { get; set; } = "nobody"; //@++

    public void Add(int price)
    { //@++
        if (price < 0) //@++
        { //@--
            throw new System.ArgumentException("price"); //@--
        }
        _prices.Add(price); //@++
    } //@++

    public int CountOver(int limit) => _prices.Count(p => p > limit); //@+-

    public string Size()
    { //@+-
        switch (_prices.Count) //@+-
        {
            case 0:
                return "empty"; //@--
            case 1:
                return "one"; //@--
            default:
                return "many"; //@+-
        }
    } //@+-
}
