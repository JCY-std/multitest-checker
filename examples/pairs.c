// n 为 1..8，a 的元素为 0 或 1。统计满足 i < j 且 a[i] == a[j] 的下标对。
static int cnt[2];
static int ans;

int solve(int n, const int a[]) {
    ans = 0;
    for (int i = 0; i < n; ++i) {
        int x = a[i];
        ans += cnt[x];
        ++cnt[x];
    }
    // 返回前逐项清零，下一轮可直接读取两个计数桶。
    cnt[0] = 0;
    cnt[1] = 0;
    return ans;
}
