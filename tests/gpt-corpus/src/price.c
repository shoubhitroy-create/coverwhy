int price(int n) {
    if (n > 0)
        return 15;
    return 8;
}
int unused(void) { return 3; }
int main(int argc, char **argv) {
    if (argc == 1)
        return price(0) != 8;
    return price(1) != 15;
}
