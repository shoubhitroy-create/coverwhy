#include <stdio.h>
#include <stdlib.h>
#include <string.h>

#include "calc.h"

int main(void) {
    const char *fail_job = getenv("COVERWHY_MONOREPO_FAIL_JOB");
    if (calc_clamp_fee(50, 100) != 50) {
        fprintf(stderr, "unexpected fee for in-range amount\n");
        return 1;
    }
    if (calc_clamp_fee(150, 100) != 100) {
        fprintf(stderr, "unexpected fee for capped amount\n");
        return 1;
    }
    if (fail_job != NULL && strcmp(fail_job, "native-calc") == 0) {
        fprintf(stderr, "intentional native test failure probe for native-calc\n");
        return 1;
    }
    printf("native-calc C tests passed (2 checks)\n");
    return 0;
}
