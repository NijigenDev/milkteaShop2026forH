# AGENTS.md

## 前端 JavaScript 静态检查护栏

修改或新增 `project/app/web/static/js/` 下的前端脚本后，提交前必须在仓库根目录执行与 CI 一致的静态检查：

```bash
npm ci && npm run lint:js
```

### 规则与约定

- ESLint 扁平配置位于根目录 `eslint.config.mjs`，仅校验 `project/app/web/static/js/**/*.js`，显式忽略 `project/app/web/static/vendor/**`。
- 启用 `eslint:recommended` 核心规则（含 `no-undef`、`no-redeclare`、`no-unreachable`、`no-dupe-keys`），并将 `no-unused-vars` 设为 `"error"`（`caughtErrors: "all"`、`caughtErrorsIgnorePattern: "^_"`），以 `--max-warnings=0` 严格失败。
- 浏览器只读外部全局变量已声明 `bootstrap` 与 `Chart`；请勿在模板中编写包含 Jinja2 表达式的长内联 `<script>`，应通过 `<script id="..." type="application/json">{{ data|tojson }}</script>` 传参并在独立 `.js` 文件中解析。
