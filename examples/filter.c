// n + 1 > 1 蕴含 n >= 1，内层读不可能发生。
int g;
int solve(int n) {
    if (n + 1 > 1) {
        if (n < 1) {
            return g;
        }
    }
    g = n;
    return g;
}
