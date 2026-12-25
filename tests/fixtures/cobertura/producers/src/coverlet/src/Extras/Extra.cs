namespace Extras;

public record Point(int X, int Y); //@-+

public struct Meter
{
    public static int Feet(int m)
    { //@-+
        return m * 3; //@-+
    } //@-+
}
