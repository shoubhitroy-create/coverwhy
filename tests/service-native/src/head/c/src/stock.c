#include "stock.h"

int reserve(int have, int want)
{
    if (want <= 0 || want > have)
        return -1;
    return have - want;
}

int reorder(int have, int limit)
{
    if (have < limit)
        return limit - have;
    return 0;
}

int restock(int have, int batch)
{
    int next = have + batch;
    if (next > 100)
        next = 100;
    return next;
}
