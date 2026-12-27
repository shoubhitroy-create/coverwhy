#include <stdlib.h>
__attribute__((noinline)) static void sample(void) {
    volatile char *p = malloc(96);
    if (p != NULL) p[0] = 1;
}
int main(void) { sample(); return 0; }
