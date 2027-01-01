int classify(int n) {
    if (n < 0)
        return -1;
    return 1;
}
int both(int a) {
    int x;
    if (a)
        x = 1;
    else
        x = 2;
    return x;
}
int compound(int a, int b) {
    if (a && b)
        return 1;
    return 0;
}
int total(const int *items, int count) {
    int out = 0;
    for (int i = 0; i < count; i++)
        out += items[i];
    return out;
}
int never(int a) {
    while (a)
        a--;
    return a;
}
