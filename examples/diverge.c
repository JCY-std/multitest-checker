// b=1 返回时留下 g=1。b=0 从不返回，但依然能触发一次读。
int g;
int h;
int solve(int b) {
    if (b) {
        g = 1;
        return 0;
    }
    for (;;) {
        h = g + 1;
    }
}
