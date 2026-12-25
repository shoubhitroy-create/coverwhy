using Shop;

var cart = new Cart { Owner = "a" };
cart.Add(5);
cart.Add(7);
_ = cart.CountOver(6);
_ = cart.Size();
_ = cart.Owner;
var box = new Box<int>(1);
_ = box.Value;
_ = new Box<string>.Lid<string>().Open("k");
_ = await Loader.LoadAsync(2);
foreach (int n in Loader.Numbers()) { break; }
_ = new A().X();
