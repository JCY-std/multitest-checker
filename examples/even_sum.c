// n 为 1..100000，a 的元素为 0..100。统计和为偶数的非空连续子数组。
static int cnt[2];

int solve(int n, const int a[]) {
    // 空前缀的和为偶数。此前出现过的同奇偶性前缀都能贡献一个答案。
    cnt[0] = 1;
    cnt[1] = 0;
    int p = 0;
    int ans = 0;
    for (int i = 0; i < n; ++i) {
        p = (p + a[i]) % 2;
        ans += cnt[p];
        ++cnt[p];
    }
    return ans;
}
