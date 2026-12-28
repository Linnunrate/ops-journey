OBS_START=2026-12-26 21:37:20 CST
OBS_END_EXPECTED=2026-12-27 21:37:20 CST
- VM boot: 2026-12-26 21:36:17 CST（观察开始前约 1 分钟）
- 基线重启数（21:37:21）：demo-config=21, demo-nginx=4, ops-app=6, ops-mysql=4, ingress-nginx=3, ops-demo=2
- 注意：所有 Pod 在 21:36 左右因 VM 重启同时重启；上述计数为本次基线，24h 内不得再增加
