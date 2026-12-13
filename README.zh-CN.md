# call-cli（`v2.1.0`）

> **文档说明**：完整的中英双语可视化 README 重写（Wave 2C）待后续更新。旧版 v1 源码已永久归档于 `v1-legacy` 分支与 `v1.3-final` 标签。

基于 TypeScript、Node.js 24+（`node:sqlite`）、ACP/OMP 传输与 `@botiverse/oar` 构建的跨 CLI 会诊与受监管任务微内核。

## 运行要求

- Node.js `>=24`
- Python `3.12+`（仅用于运行或测试 Hermes 薄壳插件集成）
- 可选：`sops`（用于加密密钥注入及非回环 `serve` / `remote` 的 Bearer 鉴权）

## 快速开始

```sh
npm ci
npm run build
npm test
node dist/src/cli.js guide --json
```

关于 v2.1 命令（`guide`、`doctor`、`models`、`cast`、`start`、`watch`、`pulse`、`list`、`show`、`events`、`steer`、`intervene`、`answer`、`close`、`serve`）、`--agy-mode <single|swarm>` / AGY 模型简写及 SOPS 鉴权默认值，请参阅 [skill/SKILL.md](skill/SKILL.md) 与 [skill/references/protocol.md](skill/references/protocol.md)。

## 本地校验

```sh
npm run build
npm run lint
npm test
python3 -m unittest discover -s tests -p 'test_*.py' -v
```
