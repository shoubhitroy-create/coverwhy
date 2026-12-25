internal static class Guard
{
    public static int Clamp(int n)
    { //@+
        if (n < 0) //@+
            return 0; //@+
        return n; //@+
    } //@+

    public static int Unused() => 1; //@-
}
