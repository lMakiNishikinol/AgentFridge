# AgentFridge 前端

本 README 是 `apps/frontend/` 的统一开发规范。技术栈为 **React 19 + TypeScript + Vite + Tailwind CSS v4 + React Router v7 + shadcn/ui + TanStack Query + Zustand + Immer + Axios + React Hook Form + Zod**，统一使用 npm。

2026-10-26 用户已确认采用 `app / pages / features / shared` 结构和 `@/` 别名，并补充组件同名目录、全局错误接口与页面要求。当前 `/` 和 `/about` 是最简测试页面；路由错误页和 404 页可复用。业务模块按需创建，当前没有业务请求或业务页面。

2026-10-27 用户明确要求配置 SSE、shadcn/ui、TanStack Query 和 RHF + Zod，本轮已完成基础接入。此前[业务页面规划](docs/前端MVP页面路由与开发顺序_建议待确认.md)仍待审查，本次技术配置不代表该页面规划已获批准。

## 1. 环境与命令

Node.js 要求 `22.13+（22.x）` 或 `24+`，npm 要求 `>=10`；本次环境为 Node.js `24.14.1`、npm `11.11.0`。依赖版本由 `package-lock.json` 锁定，React／React DOM 保持 19.x、React Router 保持 7.x、Tailwind 保持 4.x。

```powershell
cd E:\workingland\huawei_ICT\AgentFridge\apps\frontend
npm ci
Copy-Item .env.example .env.local
npm run dev
```

已有 `.env.local` 时保留自己的配置。开发地址为 `http://localhost:5173`，测试页面不依赖后端启动。

| 命令 | 用途 |
| --- | --- |
| `npm run dev` | 启动 Vite 开发服务，端口 5173 |
| `npm run typecheck` | 检查应用和 Vite 配置的 TypeScript 类型 |
| `npm run lint` | ESLint 检查，警告视为失败 |
| `npm test` | 用 Node 内置测试运行器验证错误收窄、分类与安全兜底，无新增测试依赖 |
| `npm run build` | 先检查类型，再生成 `dist/` |
| `npm run preview` | 本地预览构建产物，不作为生产服务器 |

新增依赖使用 `npm install`／`npm install -D`，提交 `package.json` 与 `package-lock.json`；其他成员和部署环境使用 `npm ci`。不混用其他包管理器的锁文件，不提交 `node_modules/`、`dist/` 或本地环境文件。

## 2. 源码结构与依赖边界

当前实际结构：

```text
frontend/
├── public/
│   └── favicon.svg
├── src/
│   ├── main.tsx
│   ├── vite-env.d.ts
│   ├── app/
│   │   ├── App/
│   │   │   ├── App.tsx
│   │   │   └── App.module.css
│   │   ├── router/
│   │   │   └── router.tsx
│   │   ├── providers/
│   │   │   ├── AppProviders/          # 同名 TSX + CSS Module
│   │   │   └── UpdatesProvider/      # 同名 TSX + CSS Module
│   │   └── styles/
│   │       └── index.css
│   ├── pages/
│   │   ├── home/HomePage/
│   │   │   ├── HomePage.tsx
│   │   │   └── HomePage.module.css
│   │   ├── about/AboutPage/
│   │   │   ├── AboutPage.tsx
│   │   │   └── AboutPage.module.css
│   │   └── error/
│   │       ├── RouteErrorPage/
│   │       │   ├── RouteErrorPage.tsx
│   │       │   └── RouteErrorPage.module.css
│   │       └── NotFoundPage/
│   │           ├── NotFoundPage.tsx
│   │           └── NotFoundPage.module.css
│   ├── shared/
│   │   ├── api/
│   │   │   ├── http.ts
│   │   │   ├── connectUpdates.ts
│   │   │   └── updatesEvents.ts
│   │   ├── query/                    # QueryClient、查询键与 SSE 缓存协调
│   │   ├── forms/useAppForm.ts
│   │   ├── hooks/useUpdatesStream.ts
│   │   ├── store/createAppStore.ts
│   │   ├── components/
│   │   │   ├── ErrorState/           # 同名 TSX + CSS Module
│   │   │   └── ui/                   # 每个基础组件仍使用自己的同名目录
│   │   │       ├── Button/
│   │   │       ├── Input/
│   │   │       ├── Label/
│   │   │       ├── Textarea/
│   │   │       ├── Field/
│   │   │       ├── FieldDescription/
│   │   │       └── FieldError/
│   │   └── utils/                    # cn.ts、routeError.ts
│   └── types/
│       └── global.d.ts
├── tests/                            # 路由错误、SSE、Query 与表单集成测试
├── components.json                   # shadcn/ui 配置
├── deploy/nginx.conf
├── docs/文件结构规范确认记录_20261026.md
├── .env.example
├── eslint.config.js
├── index.html
├── package.json
├── package-lock.json
├── tsconfig*.json
├── vite.config.ts
└── README.md
```

| 目录 | 职责 |
| --- | --- |
| `app/` | 应用装配、路由配置、Provider 与全局样式；具体业务逻辑归 feature |
| `pages/` | URL 对应的页面入口；页面专用组件、Hook 和样式就近放置 |
| `features/`（按需） | 按业务组织 API、DTO、业务组件、Hook 与 store，如 `inventory`、`foodEvents`；不预建全部业务目录 |
| `shared/api/` | 统一 Axios 实例和共用传输配置；具体业务接口函数放 feature |
| `shared/query/` | TanStack Query 工厂、身份隔离查询键、SSE 失效与生命周期协调 |
| `shared/forms/` | RHF + Zod 共用配置；业务表单 schema 放所属 feature |
| `shared/store/` | Zustand 工厂；具体业务 store 放 feature 的 `stores/` |
| `shared/components/` | 无特定业务依赖的公共 UI |
| `shared/utils/` | 无业务依赖的纯函数和运行时校验 |
| `src/types/` | 全局声明文件；本次自定义错误接口固定在 `global.d.ts` |
| `shared/hooks/types/constants/assets/`（按需） | 公共 Hook、显式导入的公共类型、常量及构建资源；不复制业务 DTO |

依赖方向为 `app → pages → features → shared`，允许上层直接引用更低层。`shared` 不反向依赖业务层，feature 不依赖 page 或 app，页面之间不互相导入。跨业务组合由 page 或 app 完成；确需跨 feature 复用时提供明确公共入口，避免引用内部文件和循环依赖。

`@/` 固定指向 `src/`，在 Vite `resolve.alias`、根 `tsconfig.json` 和 `tsconfig.app.json` 的 `paths` 中保持一致；根配置也供 shadcn CLI 正确解析输出路径。跨层使用 `@/shared/api/http` 等别名，同组件目录内使用 `./Component.module.css` 等相对路径。路由配置文件可以包含 JSX，但不导出组件；`main.tsx` 是挂载入口。

## 3. 组件、命名与状态

**每个自有 React 组件必须有与组件完全同名的独立文件夹，内部同时包含同名 TSX 和 CSS Module。页面和 App 也遵守此规则。**

```text
FoodCard/
├── FoodCard.tsx
└── FoodCard.module.css
```

- 一个组件文件只定义一个具名组件；子组件拆成自己的同名目录，不在父文件内继续定义组件。辅助纯函数、Props 类型可以留在组件文件中。
- 组件、TSX 文件和组件文件夹使用 PascalCase；普通目录与文件使用 lowerCamelCase，如 `foodEvents`、`routeError.ts`。Hook 使用 `useXxx.ts`，业务 store 使用 `useXxxStore.ts`。
- CSS Module 必须与组件成对创建并导入。简单组件也保留对应文件；组件样式优先归此文件，避免无关样式混入全局入口。
- 使用 TypeScript 函数组件和严格类型检查；API 字段保持[接口规范 v0.1](../../docs/接口规范/接口规范_v0.1.md)的命名与语义，不按内部命名习惯改写 DTO。
- 组件局部交互使用 React Hook；跨组件共享的客户端状态通过 `@/shared/store/createAppStore` 创建，默认组合 `immer` 与 `devtools`，使用 selector 订阅需要的字段。
- 库存、任务、提案、画像等服务端状态统一使用 TanStack Query，不再向 Zustand 复制一份响应。客户表单使用 RHF + Zod，不把所有输入放入全局 store。
- Zustand 更新默认使用 `set((state) => { ... })` 的 Immer 草稿方式，DevTools 仅开发环境启用。`persist`、`subscribeWithSelector` 等按需使用，不默认持久化会话或健康信息。

## 4. 样式规范

- Tailwind CSS v4 与 CSS Modules 协同使用：布局、间距等优先用 Tailwind，局部复杂规则写入组件的 `*.module.css`。
- Tailwind 通过 `@tailwindcss/vite` 接入，全局入口为 `app/styles/index.css` 的 `@import "tailwindcss";`；不混入 v3 配置。
- 局部类名统一 camelCase，例如 `.pageContainer`、`.errorState`。Vite 固定 `localsConvention: 'camelCaseOnly'`、`generateScopedName: '[name]__[local]___[hash:base64:8]'`，开发和构建一致；不手写最终哈希类名。
- 全局样式仅放 Tailwind 入口、主题变量和必要基础规则。默认不在组件内编写 `style`、`<style>` 或 CSS-in-JS；必要的运行时样式例外须说明原因，不整段关闭检查。
- CSS Modules 使用 Tailwind 的 `@apply` 或主题引用时，按实际位置 `@reference` 全局入口；例如页面模块可使用 `@reference "../../../app/styles/index.css";`。不重复导入整份 Tailwind。

## 5. 路由与错误处理

路由使用 React Router v7 的 **Data Router**：在 `app/router/router.tsx` 创建单一 `createBrowserRouter`，由 App 的 `RouterProvider` 挂载。此调整用于捕获 loader、action 和路由组件渲染期间的异常；不额外嵌套 BrowserRouter。

| 路径／场景 | 行为 |
| --- | --- |
| `/` | 最简 Home 测试页 |
| `/about` | 最简 About 测试页 |
| `/__dev/error` | 仅开发环境：loader 主动抛出全局类型的对象，显示 503 错误页 |
| 任意未匹配路径 | 显示完整 404 页 |
| 后续路由抛出异常 | 根 `errorElement` 显示 RouteErrorPage |

所有页面导航统一使用 **NavLink**。不使用 Link、Navigate、useNavigate、redirect、原生锚点、window.location 或 History API 代替导航。提交、展开等操作使用按钮；错误页的“重新尝试”调用 `useRevalidator` 重跑当前路由读取，不进行程序化跳转。

自定义错误接口全局声明在 **`src/types/global.d.ts` 的 `AppRouteError`**。它只描述前端允许展示的路由错误，不重新定义后端 JSON 错误信封。抛出时使用 `satisfies AppRouteError` 做编译检查：

```ts
throw {
  kind: 'appRouteError',
  status: 503,
  title: '服务暂时不可用',
  message: '请稍后重试。',
  retryable: true,
} satisfies AppRouteError
```

- `useRouteError()` 的返回值始终按 `unknown` 处理。`shared/utils/routeError.ts` 中的 `isAppRouteError` 验证标记、整数状态码范围、文案、重试标志和可选问题编号，完成运行时收窄；不使用 `as AppRouteError` 跳过校验。
- 标准路由响应错误使用 React Router 的 `isRouteErrorResponse` 收窄，再映射为可展示文案。未识别的异常统一显示安全的 500 兜底，不输出原生 Error.message、堆栈或原始响应体。
- 只有刻意构造的 AppRouteError 中的文案可直接展示；调用方应写适合用户阅读的说明，不能把内部异常、SQL、凭据或未经筛选的后端响应放入该对象。
- 404 提供 NavLink 返回首页；可恢复的错误额外提供重试按钮及忙碌状态。错误区域有标题、键盘焦点、移动端布局和可见焦点样式。
- 测试抛错路由和首页测试错误链接受 `import.meta.env.DEV` 控制，生产构建移除；生产访问该测试路径显示 404。Home／About 本身仍是测试页面，等待后续业务替换。
- 错误边界覆盖路由生命周期，不自动捕获事件处理器或独立异步回调中的异常；这些位置需显式处理。SPA 的 404 是界面状态，Nginx 回退的 HTML 请求仍可能返回 HTTP 200，接口 HTTP 状态继续由后端决定。

## 6. public 资源规范

`public/` 仅放需要保持固定 URL、原样公开的静态文件。Vite 在开发时从站点根目录提供这些文件，构建时原样复制到 `dist/`，不会自动加哈希。详细行为见 [Vite 官方资源说明](https://vite.dev/guide/assets#the-public-directory)。

扩展位置约定如下，除现有 favicon 外，其余有实际用途时再创建：

```text
public/
├── favicon.svg                    # 已有，index.html 引用 /favicon.svg
├── robots.txt                     # 按需，明确搜索引擎策略后再增加
├── manifest.webmanifest           # 按需，真正接入 PWA 后再增加
└── static/                        # 按需，公共固定路径资源
    ├── images/<模块名>/           # 图片，例如 images/inventory/empty-fridge.v1.svg
    ├── icons/                     # 固定路径图标
    ├── fonts/                     # 可公开分发的字体
    ├── files/                     # 可公开下载的资料
    └── media/                     # 音频和视频
```

- 资源文件与普通资源目录采用小写英文及连字符命名，禁止空格和中文路径；CSS Modules 的 camelCase 规则继续独立适用。
- 引用时使用 `/static/images/...` 等站点根路径，不写 `/public/...`，不通过 `@/` 导入 public 文件。当前应用部署在域名根路径 `/`；调整子路径部署时需同步调整 base、路由与资源引用。
- 普通组件使用、需要哈希和构建检查的资源放组件目录或 `src/shared/assets/`，通过 import 引用；public 只用于确需固定 URL 的资源。
- 不在 public 放 README、源码、测试数据、上传中的用户图片、私有资料、密钥或环境配置。目录内部的文件都可能被原样公开，不用占位文件预建空目录。
- 不创建 `public/assets/`、`public/index.html` 或与构建产物冲突的文件。`/assets/` 保留给 Vite 的哈希构建资源，固定资源统一使用 `/static/`。
- public 资源需要缓存更新时修改版本文件名并同步引用，例如 `empty-fridge.v2.svg`。Nginx 对 `/static/` 使用 1 小时缓存；缺失文件直接返回 404，不回退到首页 HTML。

## 7. AJAX 与接口边界

- AJAX 一律使用 **Axios**，复用 `@/shared/api/http` 导出的 `http`；不在组件内另建实例，不直接使用 fetch 或原生 XMLHttpRequest。实例固定 Axios xhr adapter，浏览器传输由 Axios 管理。
- 端点、DTO、错误码、分页、幂等和版本规则以[接口规范 v0.1](../../docs/接口规范/接口规范_v0.1.md)为准，不添加另一套接口定义。旧文档的 “typed fetch” 按本轮已确认要求使用类型化 Axios 实现。
- 当前保留 `baseURL=/api/v1`、`withCredentials=true`、超时 15 秒及 Axios 原始响应／错误。接入业务时同时检查 HTTP 状态和 `ok/error`，不能将 200、空数据或按钮 loading 当作业务成功事实。
- 当前没有登录或 CSRF 注入实现。接入会话后取得 csrf_token 并按后端约定传递；有状态写入携带对应 CSRF、Idempotency-Key 和版本，不默认重试写入或更换同一动作的 Key。
- 上传使用 Axios + FormData，不全局硬编码 JSON Content-Type 或 multipart boundary；十进制字符串、未知 null 等语义沿用契约。
- W13 SSE 使用同源 EventSource，仅用于事件订阅；收到提示后的任务／快照查询走 Axios。现已提供订阅与 Query 缓存协调基础，尚未接入真实会话或后端；未实现业务轮询。
- 页面只访问 backend 用户 `/api/v1`，不直连 MySQL、AgentArts、云模型或带密钥的存储服务。

| 变量 | 默认值 | 用途 |
| --- | --- | --- |
| `VITE_API_BASE_URL` | `/api/v1` | 浏览器可见，构建时写入产物；调整后需重启开发服务或重新构建 |
| `API_PROXY_TARGET` | `http://127.0.0.1:8000` | 仅 Vite 开发代理的后端地址 |

开发由 Vite 转发 `/api`，部署由 Nginx 转发，保留 `/api/v1` 和原始 Origin。示例后端地址仅为占位；`VITE_*` 会公开到浏览器，不能存放凭据。

### 7.1 SSE 通信

- 浏览器提交和查询仍走 Axios；服务端通过 W13 `GET /api/v1/updates` 持续推送通知。SSE 是单向服务端推送，不替代 POST 请求。
- `shared/api/connectUpdates.ts` 管理 EventSource、同源 Cookie 凭据、命名消息监听与关闭；浏览器负责断线重连，不在 error 回调再创建第二条连接。
- `updatesEvents.ts` 对 JSON 和任务通知做 Zod 运行时校验。库存／画像通知只校验 JSON 对象，不自行添加契约未定义的必填字段。无法信任的消息触发正常查询恢复，不直接写入业务缓存。
- 应用只挂载一个 `UpdatesProvider`，`useUpdatesStream` 仅供这个入口调用。当前 `AppProviders` 的 `sessionScope` 默认为 `null`，**不建立 SSE 连接，也不请求会话接口**。后续会话功能通过 W02 验证身份后传入稳定、非空的会话作用域；退出或身份失效时传回 `null`。
- 连接地址由 Axios 的 `baseURL` 加 `/updates` 得到；保持 `/api/v1` 同源代理部署，不改成直接连接 AgentArts。EventSource 不附自定义 Authorization 头。
- 建连或重连时让当前身份的查询失效并重读已挂载数据。`task.updated` 刷新对应 W09 及事件视图；`inventory.updated` 刷新库存、事件和提案视图；`profile.updated` 刷新画像与提案视图。
- 关闭订阅时移除监听、关闭连接、取消查询并移除该身份的业务缓存。通知不覆盖服务端快照，不承诺完整事件重放；真实结果仍读 W07／W09／W12 等用户接口。
- v0.1 尚未定义聊天逐字／token 流，当前不创建另一套聊天流协议。EventSource 不直接暴露 HTTP 错误状态，401／403 的具体处理须配合后续会话读取；不能声称已完成登录过期的端到端联调。

### 7.2 TanStack Query 服务端状态

`AppProviders` 已挂载独立且稳定的 QueryClient。全局默认 `staleTime=30s`、无订阅缓存 `gcTime=5min`；窗口重新获得焦点和网络恢复时允许刷新过期查询。页面可以按实际接口覆盖读取策略。

- 查询函数显式调用统一 Axios 实例，并传递 Query 提供的 `signal`，例如 `http.get('/inventory', { signal })`；Query 不会自动替代请求库。
- 继续解析接口的 `ok/data/error`；任务查询成功也须检查 `data.state`。本轮没有新增业务查询函数或重定义 DTO。
- 查询键使用 `shared/query/queryKeys.ts`，业务键带 `scopeId`；分页条件放在对应键的后续部分，避免不同筛选共用一份缓存。该客户端标识不构成后端家庭授权。
- 仅 Axios 网络或 5xx 读取错误最多重试 2 次；取消、4xx、普通程序异常不自动重试。写入 mutation 默认 `retry=false`。
- mutations 保留后端 CSRF、`Idempotency-Key` 和版本规则；成功后失效相关查询。遇到未知写入结果不能自动换 Key 再提交。
- 客户端缓存不做默认持久化；身份切换和退出由会话功能驱动作用域切换，并清理会话查询本身，不能复用其他身份的数据。

### 7.3 shadcn/ui 基础组件

`components.json` 已配置 TypeScript、非 RSC、`new-york` 样式、Tailwind v4 全局入口与 `@/shared` 别名。UI 源码按官方 registry 手动适配，存放在 `shared/components/ui/<Component>/<Component>.tsx`，同目录保留并导入 CSS Module。

已准备 `Button`、`Input`、`Label`、`Textarea`、`Field`、`FieldDescription`、`FieldError`，[源码来源与 MIT 许可](src/shared/components/ui/README.md)随组件保存。颜色通过全局语义变量统一，沿用现有浅绿底色；预留 `.dark` 变量，但本轮不增加主题切换界面。类名合并统一调用 `shared/utils/cn.ts`，变体样式使用 `class-variance-authority`。

```tsx
import { Button } from '@/shared/components/ui/Button/Button'
import { NavLink } from 'react-router'

// 导航使用 NavLink；Button 只提供外观。
<Button asChild variant="outline"><NavLink to="/about">About</NavLink></Button>
```

普通 Button 默认 `type="button"`，防止误提交；真正的提交按钮显式写 `type="submit"`。Input 和 Textarea 使用 React 19 的 ref 属性，可直接配合 RHF register。表单提供 label、错误关联与 `aria-invalid`。

后续可在前端目录使用 `npx shadcn@4.22.1 add <组件名>`，用 `npx shadcn@4.22.1 info` 检查配置。CLI 可能生成小写平铺文件或在单文件内定义多个组件，**生成后必须先拆分到各自完全同名目录、配套 CSS Module，并修正引用，再纳入项目**；不能覆盖现有适配组件或关闭 ESLint 规避约束。CLI 的安装清单不一定识别项目定制目录，应先检查已有源码。复合组件、Dialog、表格等有实际页面需要时再增加。

### 7.4 RHF + Zod 表单

共用 Hook 为 `shared/forms/useAppForm.ts`，默认使用 `zodResolver`、`mode='onBlur'` 与 `reValidateMode='onChange'`，并区分 Zod 输入和转换后的输出类型。RHF 负责输入、错误及提交状态，Zod 负责边界校验；业务 schema 与 DTO 放所属 feature，不把校验规则散落在多个组件中。

- 原生 Input／Textarea 优先 `register`；受控组件按需使用 RHF `Controller`，同一字段不重复注册。
- 使用 `form.handleSubmit`，将 `formState.errors` 交给 FieldError；设置 label 的 `htmlFor`、字段 id、`aria-describedby` 和 `aria-invalid`，让校验错误可读且可定位。
- 异步提交必须返回或 await mutation 的 Promise，例如 `mutateAsync`，使 `isSubmitting` 覆盖实际提交过程；同时按 mutation 状态禁用重复操作。
- 后端校验仍是最终依据。422 字段错误按实际 details 映射 `setError`，409 冲突要求重新读取并审阅，不仅靠客户端校验放行。
- 食物数量保留十进制字符串，不使用 `valueAsNumber` 或 `z.coerce.number()` 自动转换计量；布尔、日期、null 与空字符串也按契约显式处理。
- `@hookform/resolvers` 固定兼容的 5 系列；本次实际安装 5.9.2，与 RHF 7／Zod 4 一起验证通过。6.0.0 本次触发可选依赖解析冲突，未使用 force 或 legacy-peer-deps 绕过。

使用与本次边界见[组件基础设施配置记录](docs/组件基础设施配置记录_20261027.md)。官方参考：[SSE](https://developer.mozilla.org/en-US/docs/Web/API/Server-sent_events/Using_server-sent_events)、[shadcn Vite](https://ui.shadcn.com/docs/installation/vite)、[Query 默认配置](https://tanstack.com/query/latest/docs/framework/react/guides/important-defaults)、[RHF resolver](https://github.com/react-hook-form/resolvers#typescript)。

## 8. Nginx 部署

配置固定在 [`deploy/nginx.conf`](deploy/nginx.conf)，它是放入 Nginx **http 上下文的 server 片段**，不能直接以 `nginx -c deploy/nginx.conf` 作为完整主配置启动。

```powershell
npm ci
npm run lint
npm test
npm run build
```

Linux 同机部署示例，前提是服务器已安装 Nginx，构建产物与配置已上传到当前目录：

```bash
sudo mkdir -p /usr/share/nginx/html
sudo cp -r dist/. /usr/share/nginx/html/
sudo cp deploy/nginx.conf /etc/nginx/conf.d/agentfridge.conf
sudo nginx -t
sudo nginx -s reload
```

部署时主配置需加载 `mime.types`，并在 http 内包含 `/etc/nginx/conf.d/*.conf`。按实际域名设置 server_name，协调已有默认站点；root 指向直接包含 index.html 的构建目录。

`proxy_pass http://127.0.0.1:8000` 替换为真实可达的 FastAPI 地址，末尾不加 `/`，保留 `/api/v1/...`。容器间访问使用实际服务地址。HTTPS 入口、Secure／SameSite Cookie 和允许 Origin 与后端一致；当前仅提供 HTTP 模板。

Windows Nginx 可将 root 改为 `E:/workingland/huawei_ICT/AgentFridge/apps/frontend/dist`，在主配置 http 内加入 `include E:/workingland/huawei_ICT/AgentFridge/apps/frontend/deploy/nginx.conf;`。在 Nginx 安装目录运行 `nginx.exe -t`，通过后运行 `nginx.exe -s reload`；首次启动使用 `Start-Process .\nginx.exe -WindowStyle Hidden`。

配置包含 SPA 深链接回退、`/assets/` 哈希资源长期缓存、`/static/` 固定资源短期缓存、首页重新验证、API 转发和 SSE 关闭缓冲／读取超时。20m 请求体上限为契约的最多 3 张、每张 5MB 图片及 multipart 元数据留出空间，后端继续校验文件与总量。

Vite preview 不使用开发代理，API 同源验证需通过实际 Nginx。上线时验证子路由刷新、缺失静态资源 404、真实 API 路径和 SSE 心跳；配置模板与仓库合并均不等于部署或联调已完成。

## 9. 协作与验收

- 本助手仅做用户授权的本地修改与验证，不操作暂存、提交、推送、上传分支或创建 PR，由 A 自行处理 Git 交付。B/C 按用户对各自协作角色的授权执行，不能将其授权视为本助手的推送许可。只有 A 可以合并，A 自己的修改仍需非作者审查，不启用自动合并。
- 不修改全局 README。现有协作规范见 [CONTRIBUTING](../../CONTRIBUTING.md)，本次结构与新增要求的确认记录见[前端确认记录](docs/文件结构规范确认记录_20261026.md)。
- 交付前运行 lint、typecheck、test 和 build，并验证 Home／About 导航、真实 loader 抛错、错误重试、404 和返回首页。生产构建不包含开发抛错入口。
- 当前未实现库存、对话、健康等业务页面；后端、云端及生产 Nginx 联调未完成。Nginx 实机语法／运行验证未执行。

2026-10-26 实测：Lint、类型检查、7 项错误处理测试、生产构建通过；6 个组件的同名目录与 CSS Module 配对通过核对。浏览器已验证 Home／About、loader 抛错、重试、返回首页及 404；生产预览已验证 About 直接访问与开发抛错路由移除。favicon 原样复制至构建产物，业务目录保持按需创建。

实现依据：[React Router v7 Data Router](https://reactrouter.com/7.18.4/start/data/installation)、[useRouteError 返回 unknown](https://reactrouter.com/7.18.4/api/hooks/useRouteError)、[Vite 别名](https://vite.dev/config/shared-options#resolve-alias)、[Tailwind v4](https://tailwindcss.com/docs/installation/using-vite)。
