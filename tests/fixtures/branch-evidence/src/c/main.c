int classify(int), both(int), compound(int, int), total(const int *, int), one(void);
int main(void) {
    int v[2] = {1, 2};
    classify(5);
    both(1);
    both(0);
    compound(1, 1);
    total(v, 2);
    one();
    return 0;
}
