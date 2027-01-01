#include <iostream>

#include "cpp_bonus.hpp"

int main() {
    if (apply_bonus(10, true) != 20) {
        std::cerr << "double_day bonus mismatch\n";
        return 1;
    }
    if (apply_bonus(10, false) != 10) {
        std::cerr << "standard bonus mismatch\n";
        return 1;
    }
    std::cout << "native-calc C++ tests passed (2 checks)\n";
    return 0;
}
