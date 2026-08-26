# 部署形态与运维

平台支持 Docker Compose 与 Kubernetes/Helm 两种部署模式，覆盖开发演示与生产环境。

## Compose 单机部署

docker-compose 一键拉起 API、rag-worker、Milvus、OpenSearch、RabbitMQ 与 Langfuse，
适合本地开发与 PoC 演示；数据卷持久化，重启不丢数据。

## Helm 生产部署

生产环境使用 Kubernetes + Helm 部署：API 与 rag-worker 以无状态 Deployment 运行，
API 可配置 HPA 按 CPU/QPS 水平扩容，rag-worker 依据消息队列积压深度弹性伸缩。

## 健康检查

API 暴露 liveness 与 readiness 探针，依赖的中间件全部就绪后才接入流量；
发布采用滚动更新并配合就绪检查，实现零停机升级。
