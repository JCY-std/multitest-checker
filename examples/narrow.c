// 给定 n=5，循环恰好执行 10 次。源码和输入中没有直接给出阈值 10。
int g;
int solve(int n) {
    int old = g;
    int i = 0;
    while (i < n + n) {
        ++i;
    }
    g = i - (n + n);
    return old;
}
