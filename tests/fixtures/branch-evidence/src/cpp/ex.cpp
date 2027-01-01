#include <string>
#include <stdexcept>
template <class T> int sign(T v) { return v > 0 ? 1 : 0; }
int length(int n) {
    std::string s(n, 'x');
    return static_cast<int>(s.size());
}
int guard(int n) {
    try {
        if (n < 0) throw std::runtime_error("neg");
    } catch (const std::exception &) {
        return 1;
    }
    return 0;
}
int main() { length(3); guard(1); sign(1); sign(-1.0); return 0; }
