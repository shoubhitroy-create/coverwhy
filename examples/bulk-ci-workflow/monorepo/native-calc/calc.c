#include "calc.h"

int scaled_sum(int a, int b) {
    if (a < 0) {
        return 0;
    }
    return (a + b) * 2;
}
