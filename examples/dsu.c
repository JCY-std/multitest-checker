// n 为 2..8，link 为 0 或 1。节点 1 永远是所在集合的代表元。
static int fa[9];

static int find(int x) {
    if (x == 1 || fa[x] == x) {
        return x;
    }
    int root = find(fa[x]);
    fa[x] = root;
    return root;
}

int solve(int n, int link) {
    for (int i = 1; i <= n; ++i) {
        fa[i] = 0;  // 修复时改成 fa[i] = i;
    }
    if (link) {
        int representative = find(2);
        fa[representative] = 1;
    }
    // 先合并再在下一轮只查询，find(2) 会读到上一轮写入的 fa[0] = 1。
    int root = find(2);
    return root == 1;
}
