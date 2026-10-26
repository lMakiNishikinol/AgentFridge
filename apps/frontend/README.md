# AgentFridge 前端

本 README 是 `apps/frontend/` 内的统一开发规范。技术栈为 **React 19 + TypeScript + Vite + Tailwind CSS v4 + React Router v7 + Zustand + Immer + Axios**，包管理器统一使用 npm。

当前仅完成最小初始化：`/` 路由显示空白页，无 Vite／React Logo、示例计数器或业务页面。后续目录结构由 A 进一步指定；当前文件位置仅服务于初始化，不提前规定完整业务目录。

## 1. 环境与常用命令

Node.js 要求 `22.13+（22.x）` 或 `24+`，npm 要求 `>=10`。本次初始化环境为 Node.js `24.14.1`、npm `11.11.0`。实际安装版本由 `package-lock.json` 锁定，React／React DOM 保持 19.x、React Router 保持 7.x、Tailwind 保持 4.x。

在本目录运行：

```powershell
cd E:\workingland\huawei_ICT\AgentFridge\apps\frontend
npm ci
Copy-Item .env.example .env.local
npm run dev
```

已有 `.env.local` 时保留自己的配置，无需重复复制。访问 `http://localhost:5173`，看到空白页即为当前预期。后端未启动不影响空白页启动。

| 命令 | 用途 |
| --- | --- |
| `npm run dev` | 启动 Vite 开发服务，端口 5173 |
| `npm run typecheck` | 检查应用与 Vite 配置的 TypeScript 类型 |
| `npm run lint` | ESLint 检查，警告也视为失败 |
| `npm run build` | 先检查类型，再生成 `dist/` |
| `npm run preview` | 本地预览构建产物，不作为生产服务器 |

新增依赖使用 `npm install`／`npm install -D`，同时提交 `package.json` 与 `package-lock.json`；其他成员或部署环境使用 `npm ci`。不混用其他包管理器的锁文件，不提交 `node_modules/`、`dist/` 和本地环境文件。

## 2. 当前最小文件

```text
frontend/
├── deploy/nginx.conf     # Nginx server 配置
├── src/
│   ├── App.tsx           # 唯一的空白首页路由
│   ├── main.tsx          # React 与 BrowserRouter 入口
│   ├── index.css         # Tailwind v4 全局入口
│   ├── http.ts           # Axios 统一实例
│   ├── store.ts          # 默认组合 Immer 与 DevTools 的 store 工厂
│   └── vite-env.d.ts     # 环境变量类型
├── .env.example
├── eslint.config.js
├── index.html
├── package.json
├── package-lock.json
├── tsconfig*.json
├── vite.config.ts
└── README.md
```

## 3. 组件、类型与状态

- 使用 TypeScript 和函数组件，保持 `strict` 检查；组件名使用 PascalCase，变量、函数、Hook 和普通属性使用 camelCase，Hook 以 `use` 开头。
- API 字段保持[接口规范 v0.1](../../docs/接口规范/接口规范_v0.1.md)的命名与语义，不因内部 camelCase 约定改写后端 DTO，不另建一套字段映射或错误码。
- 组件局部状态使用 React Hook；确需跨组件共享的状态使用 Zustand，并通过 `src/store.ts` 的 `createAppStore` 创建，默认组合 `immer` 和 `devtools`。
- Zustand 更新默认使用 `set((state) => { ... })` 的 Immer 草稿方式；组件按 selector 订阅需要的字段，避免无差别订阅整个 store。DevTools 只在开发环境启用，生产关闭。
- `persist`、`subscribeWithSelector` 等由 Zustand 自带，按实际需求引入；当前不预置持久化，不把会话凭据、敏感健康信息或后端任务事实默认写入 localStorage。

## 4. 样式规范

- 使用 **Tailwind CSS v4 + CSS Modules** 协同工作：布局、间距和常用视觉属性优先用 Tailwind；复杂局部规则写在独立的 `*.module.css` 文件。
- Tailwind 通过 `@tailwindcss/vite` 插件接入，入口为 `@import "tailwindcss";`；不混入 v3 的 `@tailwind base/components/utilities` 配置。
- CSS Modules 的局部类名统一使用 **camelCase**，例如 `.pageContainer`、`.emptyState`，通过 `styles.pageContainer` 使用。`*.module.css` 的文件主体与对应组件同名，如 `InventoryPage.module.css`。
- `vite.config.ts` 固定 `localsConvention: 'camelCaseOnly'`、`generateScopedName: '[name]__[local]___[hash:base64:8]'`，开发与构建使用相同规则。哈希是编译产物，不手写或依赖最终字符串；驼峰规范针对模块局部类名，不改变 Tailwind 工具类。
- 全局 CSS 仅用于 Tailwind 入口、必要的全局基础样式与主题变量。组件内部默认不写 `style`、`<style>` 或 CSS-in-JS；确有运行时样式需求时在代码中说明必要性，再做局部例外，不整段关闭检查。
- 在 CSS Modules 内使用 Tailwind v4 的 `@apply` 或主题引用时，按需先 `@reference "./index.css";`，路径按该模块位置调整，避免重复导入整份 Tailwind。

## 5. 路由与导航

- 路由统一使用 **React Router v7**，当前采用 `BrowserRouter + Routes + Route`，从 `react-router` 导入；不混用其他路由库。
- **所有页面导航统一使用 `NavLink`**。禁止通过 `Link`、`Navigate`、`useNavigate`、`redirect`、原生 `<a>`、`window.location`、History API 或点击按钮修改地址来替代导航。
- 导航按钮需要按钮外观时，对 `NavLink` 应用样式；提交、展开、确认等不改变页面地址的行为使用普通按钮。
- ESLint 已拦截常见的替代导航导入、原生锚点与全局跳转写法。当前首页没有导航元素，后续新增导航时直接使用 `NavLink`。

## 6. 请求与接口边界

- **AJAX 一律使用 Axios**，复用 `src/http.ts` 导出的 `http`，不在组件内另建实例，不直接使用 `fetch` 或原生 `XMLHttpRequest`。实例固定 Axios `xhr` adapter，避免走 fetch adapter；浏览器传输由 Axios 内部管理。
- 业务端点、DTO、错误信封、幂等与版本规则以[现有接口规范](../../docs/接口规范/接口规范_v0.1.md)为唯一来源。本次不重复定义接口，不添加模拟业务端点。旧文档中的 “typed fetch” 在本前端按 2026-10-26 最新要求使用类型化 Axios 实现。
- `http` 默认 `baseURL=/api/v1`、`withCredentials=true`、超时 15 秒，保留 Axios 原始响应与错误；后续业务调用同时检查 HTTP 状态与响应中的 `ok/error`，不把 200 或空数据自动当作业务成功。
- 当前仅接通通用请求配置，没有登录、CSRF 注入或业务请求实现。接入会话接口时按契约取得 `csrf_token` 并与后端核对传递方式；有状态写入必须携带 CSRF、相应动作的 `Idempotency-Key` 和规定版本，重试不自动更换动作 Key，不默认重试写入。
- 上传使用 Axios 与 `FormData`，不要全局硬编码 `Content-Type: application/json` 或手写 multipart boundary。数量／营养十进制字符串、未知 `null` 等语义沿用契约。
- W13 SSE 按既有契约使用同源 `EventSource`，仅用于事件订阅，不承担 AJAX 请求；当前未实现 SSE。事件到达后的任务与快照查询仍走 Axios，不引入基于 fetch 的 SSE 客户端。
- 页面只访问 backend 的用户 `/api/v1`，不直连 MySQL、AgentArts、云模型或带密钥的 OBS 服务。

| 环境变量 | 默认值 | 作用 |
| --- | --- | --- |
| `VITE_API_BASE_URL` | `/api/v1` | 浏览器可见，构建时写入产物；修改后需重启开发服务或重新构建 |
| `API_PROXY_TARGET` | `http://127.0.0.1:8000` | 仅 Vite 开发代理的后端地址，保留 `/api/v1` 路径 |

日常使用相对 `/api/v1` 保持同源：开发由 Vite 转发 `/api`，部署由 Nginx 转发。示例后端地址是本地占位，不代表已部署。Vite 开发代理保留请求 Origin，后端按实际页面来源检查会话与 CSRF。`VITE_*` 会公开到浏览器，绝不能放平台 Key、密码或私有凭据。

## 7. Nginx 部署

配置文件固定在 [`deploy/nginx.conf`](deploy/nginx.conf)。这是放进 Nginx `http {}` 内的 **server 配置片段**，不是完整主配置；不要直接用 `nginx -c deploy/nginx.conf` 启动。

先构建：

```powershell
npm ci
npm run lint
npm run build
```

Linux 同机部署示例（服务器已安装 Nginx，已将 `dist/` 与配置上传到当前目录）：

```bash
sudo mkdir -p /usr/share/nginx/html
sudo cp -r dist/. /usr/share/nginx/html/
sudo cp deploy/nginx.conf /etc/nginx/conf.d/agentfridge.conf
sudo nginx -t
sudo nginx -s reload
```

部署前核对以下配置：

- 主配置的 `http {}` 已包含 `/etc/nginx/conf.d/*.conf`，并加载 `mime.types`。若已有占用同一域名／默认站点的配置，先协调该站点的启用配置。
- `root` 指向构建产物目录，即直接包含 `index.html` 的目录；`server_name` 替换为实际域名。当前按域名根路径 `/` 部署。
- `proxy_pass http://127.0.0.1:8000` 替换为可达的 FastAPI 地址，**末尾不加 `/`**，保留 `/api/v1/...`。后端在容器中时按实际服务网络修改，不能把 Nginx 容器内的 `127.0.0.1` 当成另一个容器。
- HTTPS 证书、监听端口与上游入口按真实服务器配置接入，Cookie 的 Secure／SameSite 和允许 Origin 与后端保持一致。此示例只提供 HTTP 站点模板。
- `client_max_body_size 20m` 给契约规定的最多 3 张、每张 5MB 图片及 multipart 元数据留出空间；后端仍须执行契约规定的格式、单图与总量检查。

使用 Windows Nginx 时，将 `root` 改为如 `E:/workingland/huawei_ICT/AgentFridge/apps/frontend/dist`；在 Nginx 主配置的 `http {}` 内加入 `include E:/workingland/huawei_ICT/AgentFridge/apps/frontend/deploy/nginx.conf;`。在该 Nginx 安装目录运行 `nginx.exe -t`，通过后运行 `nginx.exe -s reload`；首次运行使用 `Start-Process .\nginx.exe -WindowStyle Hidden`。

配置已包含 BrowserRouter 深链接回退、哈希静态资源缓存、首页重新验证、API 转发和 SSE 禁用缓冲／读取超时。上线时验证首页、子路由刷新、缺失资源 404、API 路径与 SSE 心跳；后端／SSE 尚未实现时不能将代理模板视为联调通过。Vite `preview` 不使用开发代理，后端同源验证应通过 Nginx。

## 8. 协作与验收

- 本模块修改先进入任务分支；本轮 AI 可以准备代码、验证、提交和推送任务分支，**不得创建或提交 PR**。A 的 PR 由真人提交；B/C 按用户授权可以使用 AI 提交 PR。该最新要求优先于旧文档中的一般 PR 操作说明。
- 仍只有 A 可以合并任何分支／PR；A 自己的修改也需要非作者审查，不启用自动合并。其余协作规则见 [CONTRIBUTING](../../CONTRIBUTING.md)。
- 交付前执行 `npm run lint`、`npm run typecheck`、`npm run build`，确认 `/` 仍为空白页，源码没有模板 Logo／计数器。业务页面与目录规范等待 A 的后续指令。
- 本次仅初始化前端，不代表后端、AgentArts、登录、SSE 或生产 Nginx 已联调成功。

2026-10-26 初始化验证：Lint、类型检查、生产构建通过；浏览器首页为空白，无控制台警告或错误；CSS Modules 驼峰导出与 8 位哈希编译结果通过核对；npm 依赖审计为 0 个漏洞。本机未发现 Nginx 可执行程序，`nginx -t` 与真实后端代理／SSE 联调未执行。

实现方式参考官方文档：[Vite CSS Modules](https://vite.dev/config/shared-options#css-modules)、[Tailwind v4 Vite 插件](https://tailwindcss.com/docs/installation/using-vite)、[React Router v7](https://reactrouter.com/7.9.6/start/declarative/installation)、[Zustand Immer](https://zustand.docs.pmnd.rs/reference/middlewares/immer)、[Axios](https://axios-http.com/docs/req_config)、[Nginx proxy_pass](https://nginx.org/en/docs/http/ngx_http_proxy_module.html#proxy_pass)。
