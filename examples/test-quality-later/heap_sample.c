#include <stdlib.h>
int main(void) {
    volatile int *p = malloc(sizeof *p);
    if (p == NULL) return 1;
    p[0] = 3;
    free((void *)p);
    return p[0];
}
