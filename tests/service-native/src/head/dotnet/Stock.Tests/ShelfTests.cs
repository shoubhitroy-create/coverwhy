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

    [Fact]
    public void Take_removes()
    {
        var shelf = new Shelf();
        shelf.Put(3);
        Assert.True(shelf.Take(2));
        Assert.Equal("low", shelf.Level());
    }

    [Fact(Skip = "fixture: a genuinely skipped test")]
    public void Later()
    {
    }
}
