#include <string.h>
#include "stock.h"

int main(int argc, char **argv)
{
    if (argc > 1 && strcmp(argv[1], "reserve") == 0)
        return reserve(5, 2) == 3 ? 0 : 1;
    if (argc > 1 && strcmp(argv[1], "reject") == 0)
        return reserve(5, 9) == -1 ? 0 : 1;
    if (argc > 1 && strcmp(argv[1], "restock") == 0)
        return restock(5, 5) == 10 ? 0 : 1;
    if (argc > 1 && strcmp(argv[1], "reorder") == 0)
        return reorder(1, 4) == 3 ? 0 : 1;
    return 2;
}
