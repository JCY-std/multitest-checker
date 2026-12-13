// n 为 1..8。w 是从下标 0 开始的行优先矩阵，0 表示无边，正权为 1..3。
static int used[9];
static int dis[9];

int solve(int n, const int w[]) {
    for (int i = 1; i <= n; ++i) {
        used[i] = 0;
        // 修复时补上 dis[i] = 0;
    }
    // 0 表示尚不可达，其余值为从 1 出发的距离加 1。
    dis[1] = 1;
    for (int i = 1; i <= n; ++i) {
        int u = 0;
        for (int v = 1; v <= n; ++v) {
            // 两点图中边权从 1 变为 2 时，这里仍会读到 dis[2] = 2。
            if (!used[v] && dis[v] != 0 && (u == 0 || dis[v] < dis[u])) {
                u = v;
            }
        }
        if (u == 0) {
            break;
        }
        used[u] = 1;
        for (int v = 1; v <= n; ++v) {
            int weight = w[(u - 1) * n + v - 1];
            if (!used[v] && weight > 0) {
                int candidate = dis[u] + weight;
                if (dis[v] == 0 || candidate < dis[v]) {
                    dis[v] = candidate;
                }
            }
        }
    }
    return dis[n] - 1;
}
