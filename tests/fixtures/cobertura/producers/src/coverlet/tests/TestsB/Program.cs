using Extras;
using Shop;

var cart = new Cart();
cart.Add(20);
_ = cart.Total(true);
_ = new Box<string>("v").Value;
_ = await Loader.LoadAsync(0);
_ = Loader.Twice();
_ = new Point(1, 2).X;
_ = Meter.Feet(3);
