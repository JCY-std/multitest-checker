// 两个调用点应分别得到 1 和 0。只有第二次赋值会保留到下一轮。
int g;
static int echo(int x) {
    return x;
}
int solve(void) {
    int old = g;
    g = echo(1);
    g = echo(0);
    return old;
}
