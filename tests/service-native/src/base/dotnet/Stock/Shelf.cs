namespace Stock;

public class Shelf
{
    private int items;

    public int Items => items;

    public bool Take(int count)
    {
        if (count <= 0 || count > items)
        {
            return false;
        }
        items -= count;
        return true;
    }

    public void Put(int count)
    {
        items += count;
    }
}
