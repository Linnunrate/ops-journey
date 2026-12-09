# 环境基线

## 系统
Linux rocky9-01 5.14.0-741.24.1.el9_9.x86_64 #1 SMP PREEMPT_DYNAMIC Fri Nov 20 14:41:40 UTC 2026 x86_64 x86_64 x86_64 GNU/Linux
Rocky Linux release 9.9 (Blue Onyx)

## 资源
2
               total        used        free      shared  buff/cache   available
Mem:           3.5Gi       642Mi       1.9Gi       1.0Mi       1.2Gi       2.9Gi
Swap:          2.0Gi          0B       2.0Gi
文件系统              容量  已用  可用 已用% 挂载点
/dev/mapper/rlm-root   17G  3.1G   14G   19% /

## 网络
lo               UNKNOWN        127.0.0.1/8 ::1/128 
ens160           UP             192.168.152.101/24 fe80::20c:29ff:fed5:7377/64 
docker0          DOWN           172.17.0.1/16 fe80::c87e:d4ff:fe76:fbb9/64 
default via 192.168.152.2 dev ens160 proto static metric 100 
172.17.0.0/16 dev docker0 proto kernel scope link src 172.17.0.1 linkdown 
192.168.152.0/24 dev ens160 proto kernel scope link src 192.168.152.101 metric 100 

## 工具
Docker 29.10.1
Docker Compose version v5.8.1
Python 3.11.13
git version 2.52.1

## 安全与服务
SELinux: Enforcing
firewalld: active (running)
                Time zone: Asia/Shanghai (CST, +0800)
System clock synchronized: yes
              NTP service: active
failed units:

## Docker
Storage=overlayfs CgroupDriver=systemd CgroupVersion=2

采集时间: 2026-12-09 15:11:12 CST
