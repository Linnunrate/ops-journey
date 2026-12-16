"""Shared metric metadata for collection, reports and web pages."""

METRIC_META: tuple[tuple[str, str, str], ...] = (
    ("cpu_percent", "CPU 使用率", "%"),
    ("mem_percent", "内存使用率", "%"),
    ("disk_percent", "磁盘使用率", "%"),
    ("load1", "1 分钟负载", ""),
    ("net_rx_bps", "网络接收", "B/s"),
    ("net_tx_bps", "网络发送", "B/s"),
)

METRIC_KEYS: tuple[str, ...] = tuple(key for key, _, _ in METRIC_META)
METRIC_LABELS: dict[str, str] = {key: label for key, label, _ in METRIC_META}
METRIC_UNITS: dict[str, str] = {key: unit for key, _, unit in METRIC_META}

# Report-only thresholds; alert rules are implemented separately in W6.
ABNORMAL_THRESHOLDS: dict[str, float] = {
    "cpu_percent": 85.0,
    "mem_percent": 85.0,
    "disk_percent": 80.0,
    "load1": 2.0,
}
