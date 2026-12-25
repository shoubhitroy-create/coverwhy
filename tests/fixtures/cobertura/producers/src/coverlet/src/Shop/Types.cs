using System;
using System.Collections.Generic;
using System.Threading.Tasks;

namespace Shop;

public class Box<T>
{
    public T Value { get; } //@++

    public Box(T value) { Value = value; } //@++

    public class Lid<TKey>
    {
        public bool Open(TKey key)
        { //@+-
            return key != null; //@+-
        } //@+-
    }

    public bool Never() => false; //@--
}

public static class Loader
{
    public static async Task<int> LoadAsync(int n)
    { //@++
        await Task.Yield(); //@++
        if (n > 1) //@++
        { //@+-
            await Task.Delay(1); //@+-
            return n; //@+-
        }
        return 0; //@-+
    } //@++

    public static IEnumerable<int> Numbers()
    { //@+-
        yield return 1; //@+-
        yield return 2; //@--
    } //@--

    public static Func<int, int> Twice()
    { //@-+
        return x => //@-+
        { //@--
            return x * 2; //@--
        }; //@-+
    } //@-+
}

public class A { public int X() => 1; } public class B { public int X() => 2; } //@+-
