// n、m 均为 1..8，文本和模式从下标 0 开始，字符为 1 或 2。
static int pat[9];
static int nxt[9];

int solve(int n, int m, const int text[], const int pattern[]) {
    for (int i = 1; i <= m; ++i) {
        pat[i] = pattern[i - 1];
    }
    nxt[1] = 0;
    for (int i = 2; i <= m; ++i) {
        int k = nxt[i - 1];
        while (k > 0 && pat[k + 1] != pat[i]) {
            k = nxt[k];
        }
        if (pat[k + 1] == pat[i]) {
            ++k;
        }
        nxt[i] = k;
    }

    int count = 0;
    int p = 0;
    for (int i = 0; i < n; ++i) {
        // 模式从 [1,1] 缩为 [1] 时，匹配文本 [1,1] 会读到旧 pat[2]。
        while (p > 0 && pat[p + 1] != text[i]) {
            p = nxt[p];
        }
        if (pat[p + 1] == text[i]) {
            ++p;
        }
        if (p == m) {
            ++count;
            // 修复时补上 p = nxt[p];
        }
    }
    return count;
}
