using Stock;
using Xunit;

public class ShelfTests
{
    [Fact]
    public void Put_adds()
    {
        var shelf = new Shelf();
        shelf.Put(3);
        Assert.Equal(3, shelf.Items);
    }

    [Fact(Skip = "fixture: a genuinely skipped test")]
    public void Later()
    {
    }
}
