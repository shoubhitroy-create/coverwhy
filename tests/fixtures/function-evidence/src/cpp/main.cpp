template <typename T> T pick(T a) { return a; }
int over(int a) { return a; }
int over(int a, int b) { return a + b; }
struct Box {
    int v;
    Box() : v(1) {}
    int get() const { return v; }
    int unused() const { return 0; }
};
int main() {
    Box b;
    auto lam = [](int q) { return q; };
    int s = pick(1) + static_cast<int>(pick(2.0)) + over(1) + b.get() + lam(1);
    return s == 0;
}
