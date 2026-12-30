"""The estate the local simulator runs. Keys match simulator roles."""

# key: (display name, kind, depends on)
NODES: dict[str, tuple[str, str, list[str]]] = {
    "api-gateway": ("API Gateway", "gateway",
                    ["auth-service", "user-service", "payment-service", "inventory-service"]),
    "auth-service": ("Authentication Service", "service", ["postgres"]),
    "user-service": ("User Service", "service", ["postgres"]),
    "payment-service": ("Payment Service", "service", ["auth-service", "postgres", "message-queue"]),
    "inventory-service": ("Inventory Service", "service", ["postgres"]),
    "notification-service": ("Notification Service", "service", ["message-queue"]),
    "postgres": ("PostgreSQL Database", "database", []),
    "message-queue": ("Message Queue", "queue", []),
}

# fault type -> node kinds it applies to (None = any); some only make sense on one node
FAULT_TARGETS: dict[str, list[str]] = {
    "latency": [k for k in NODES if k != "api-gateway"] + ["api-gateway"],
    "unavailable": list(NODES),
    "error_rate": [k for k in NODES],
    "memory_pressure": [k for k, (_, kind, _) in NODES.items() if kind in ("service", "gateway")],
    "traffic_spike": ["api-gateway"],
    "suspicious_logins": ["auth-service"],
    "bad_release": ["payment-service"],  # deploys pricing 1.4.3, which has a deliberate bug
}
