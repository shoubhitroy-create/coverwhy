#include "util.h"
int from_b(int x);
int called(int x) {
    if (x > 100)
        return 0;
    return twice(x);
}
int never(void) {
    return 1;
}
int main(void) {
    return called(1) + from_b(1) == 0;
}
