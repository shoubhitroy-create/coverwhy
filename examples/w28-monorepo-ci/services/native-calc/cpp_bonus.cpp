#include "cpp_bonus.hpp"

int apply_bonus(int points, bool double_day) {
    if (points <= 0) {
        return 0;
    }
    if (double_day) {
        return points * 2;
    }
    return points;
}
