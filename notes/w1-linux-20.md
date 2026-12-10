# W1 Linux 20 命令自测
日期: 2026-12-10
环境: rocky9-01 / devops

1. uptime：08:54 时 up 19 min，load 0.00/0.00/0.00，2 核，空闲。 
2. free -h：total 3.5Gi，available 3.0Gi，swap 2.0Gi 未用，内存充足。 
3. df -h：根分区 17G 用 3.1G（19%）；/boot 960M 用 500M（53%），留意内核更新。 
4. df -i：根分区 inode 8910848 用 56079（1%），无 inode 压力。 
5. du：/var/log 86M；/var/lib/docker 160K（hello-world 仅 21.8kB，正常）. 
6. ps：CPU 最高是 kworker/0:1-events 0.3%，systemd 0.1%，无用户进程抢 CPU。 
7. top：161 个任务，1 running（top 自己），96.9% idle，load 0.00，正常。 
8. is-active：sshd、firewalld、docker 都是 active。 
9. failed：无输出，没有失败单元。 
10. docker status：active (running)，Main PID 1058，内存 123.1M；启动日志有 nftables info，暂不影响. 
11. ip -br a：ens160 UP、192.168.152.101/24；docker0 DOWN、172.17.0.1/16；lo 127.0.0.1。
12. ip route：default via 192.168.152.2 dev ens160；172.17.0.0/16 linkdown；192.168.152.0/24 直连。
13. ss -lnt：只监听 22（IPv4/IPv6）；8000 尚未启动，符合预期。
14. curl -I：默认超时；curl -4 -I 返回 HTTP/2 200，IPv4 正常，GitHub 访问用 -4。
15. journalctl：sshd 监听 22；登录全部 Accepted publickey，来源 192.168.152.1，无失败。
16. Failed password：0；secure 日志只有 publickey 登录/断开，无暴力破解。
17. find：最近变动的日志有 wtmp/lastlog、sssd、audit、firewalld、dnf、sa09。
18. namei -l：/ 555、home 755、/home/devops 700、repo/docs 755、文件 644；devops 可读写，其他用户进不了 home。
19. tar：/tmp/ops-journey-docs.tar.gz 内含 docs/ 和 docs/requirements.md；-t 验证通过。
20. dnf/rpm：仓库 appstream/baseos/crb/docker-ce-stable/epel/extras；docker-ce 29.10.1、python3.11 3.11.13。 
