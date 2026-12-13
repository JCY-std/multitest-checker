// n 为 1..8，a 的元素为 -2..2。允许最大子段为空。
static int cur;
static int best;

int solve(int n, const int a[]) {
    best = 0;
    for (int i = 0; i < n; ++i) {
        cur += a[i];
        if (cur < 0) {
            cur = 0;
        }
        if (cur > best) {
            best = cur;
        }
    }
    cur = 0;  // 保留这行时安全，R = {cur}，D = {best}。删除后可触发错误。
    return best;
}
