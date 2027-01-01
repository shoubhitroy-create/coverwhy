#include "calc.h"

int calc_clamp_fee(int amount, int max_fee) {
    if (amount < 0) {
        return 0;
    }
    if (amount > max_fee) {
        return max_fee;
    }
    return amount;
}
