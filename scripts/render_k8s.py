"""写出各服务的 Deployment 与 Service。"""
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1] / "deploy" / "k8s" / "apps"
MODULES = {
    "has": ("pucaibot.services.has.main", 8080, "http"),
    "wsas": ("pucaibot.services.wsas.main", 8081, "http"),
    "iam": ("pucaibot.services.iam.main", 50051, "grpc"),
    "agent-session": ("pucaibot.services.agent_session.main", 50051, "grpc"),
    "knowledge-server": ("pucaibot.services.knowledge.main", 50051, "grpc"),
    "onsite-server": ("pucaibot.services.onsite.main", 50051, "grpc"),
    "puc-version-server": ("pucaibot.services.puc_version.main", 50051, "grpc"),
    "sim-control": ("pucaibot.services.sim_control.main", 50051, "grpc"),
    "note-server": ("pucaibot.services.note.main", 50051, "grpc"),
    "suggestion-server": ("pucaibot.services.suggestion.main", 50051, "grpc"),
    "agent-server": ("pucaibot.services.agent.main", 50051, "grpc"),
    "mcp-server": ("pucaibot.services.mcp.main", 50051, "grpc"),
    "memory-server": ("pucaibot.services.memory.main", 50051, "grpc"),
    "prompt-server": ("pucaibot.services.prompt.main", 50051, "grpc"),
    "rag-server": ("pucaibot.services.rag.main", 50051, "grpc"),
    "function-tool-server": ("pucaibot.services.function_tool.main", 50051, "grpc"),
    "data-center": ("pucaibot.services.data_center.main", 50051, "grpc"),
    "llm-gateway": ("pucaibot.services.llm_gateway.main", 50051, "grpc"),
    "database-gateway": ("pucaibot.services.database_gateway.main", 50051, "grpc"),
}


def deployment(name: str, module: str, port: int, kind: str) -> str:
    if kind == "http":
        probe = "httpGet:\n              path: /health\n              port: http"
    else:
        probe = "tcpSocket:\n              port: grpc"
    memory = "1Gi" if name == "knowledge-server" else "256Mi"
    return f"""apiVersion: apps/v1
kind: Deployment
metadata:
  name: {name}
spec:
  replicas: 1
  selector:
    matchLabels:
      app: {name}
  template:
    metadata:
      labels:
        app: {name}
    spec:
      containers:
        - name: {name}
          image: pucaibot/{name}:0.1.0
          imagePullPolicy: IfNotPresent
          command: ["python", "-m", "{module}"]
          envFrom:
            - configMapRef:
                name: pucaibot-common
          env:
            - name: REDIS_MODE
              valueFrom:
                configMapKeyRef:
                  name: pucaibot-common
                  key: REDIS_MODE
            - name: REDIS_ADDRS
              valueFrom:
                configMapKeyRef:
                  name: pucaibot-common
                  key: REDIS_ADDRS
            - name: REDIS_PASSWORD
              valueFrom:
                configMapKeyRef:
                  name: pucaibot-common
                  key: REDIS_PASSWORD
          ports:
            - name: {kind}
              containerPort: {port}
          readinessProbe:
            {probe}
          resources:
            requests:
              cpu: 50m
              memory: 64Mi
            limits:
              cpu: 500m
              memory: {memory}
---
apiVersion: v1
kind: Service
metadata:
  name: {name}
spec:
  selector:
    app: {name}
  ports:
    - name: {kind}
      port: {port}
      targetPort: {port}
"""


def main() -> None:
    ROOT.mkdir(parents=True, exist_ok=True)
    for name, (module, port, kind) in MODULES.items():
        (ROOT / f"{name}.yaml").write_text(deployment(name, module, port, kind), encoding="utf-8")
    print(f"wrote {len(MODULES)} apps")


if __name__ == "__main__":
    main()
