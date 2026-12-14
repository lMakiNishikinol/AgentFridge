# AgentFridge 前端

本文件维护前端统一规范。技术栈为 **React 19 + TypeScript + Vite + Tailwind CSS v4 + shadcn/ui + React Router v7 + TanStack Query + Zustand / Immer + Axios + RHF / Zod**，使用 npm。

当前外观采用 shadcn 风格的黑白灰主题，支持浅色、深色和跟随系统。PR3 前端复核和主题变更见[本轮记录](docs/PR3前端复查修复与黑白主题_20261027.md)。

2026-10-27 用户重新确定登录、聊天路由和横竖屏布局，已完成对应前端。此前部分页面路由建议已被替代，当前不创建独立事件、任务或提案页面；这些功能未因此从固定需求中取消。确认范围见[实现记录](docs/前端路由布局确认与实现_20261027.md)，协议缺口见[接口协调待确认](docs/聊天历史与助手选择接口协调_待确认_20261027.md)。

2026-10-28 用户确认新增菜谱、冰箱及人体健康界面，已完成前端与开发演示。新页面范围、验证及接口预留见[三页面实现记录](docs/菜谱冰箱健康页面_实现与接口预留_20261028.md)。这段记录保留当时的演示范围；当前接线状态见下方 2026-12-11 联调说明。

## 1. 启动与预览

Node.js `22.13+（22.x）` 或 `24+`，npm `>=10`。依赖以 package-lock.json 为准，不混用包管理器或锁文件。

```powershell
Set-Location -LiteralPath 'E:\workingland\huawei_ICT\AgentFridge\apps\frontend'
npm ci
# 仅在没有 .env.local 时，从 .env.example 复制并调整。
npm run dev
```

默认地址 `http://localhost:5173`。`/` 和 `/login` 均显示登录页；已登录则进入 `/chat`。开发环境可点击“进入界面预览”，无需后端账号，查看带明确标识的对话、冰箱、菜谱及健康参考示例。预览不建立真实会话、不调用云端助手、不生成真实画像；示例历史、食材修改和摄入记录仅在本标签页 sessionStorage 保存，刷新恢复、退出清理。存储不可用时保留当前内存演示，退出也会清除。生产始终关闭预览入口，不能通过环境变量开启。

预览路径：点击“冰箱”筛选分类、展开营养、打开任一卡片修改文字或选择照片；点击“菜谱”切换今日／近七天、打开详情并记录实际食用或补录饮食；点击“个人健康”切换默认参考／个性化示例。演示照片仅使用临时 object URL，不上传、不持久保存，移除或关闭后释放。健康场景仅为客户端交互选项，不是服务器画像。

| 命令 | 用途 |
| --- | --- |
| `npm run dev` | 开发服务 |
| `npm run typecheck` | 应用及构建配置类型检查 |
| `npm run lint` | ESLint，警告视为失败 |
| `npm test` | Node 测试：错误、SSE、Query、表单、会话、聊天 ID、库存与摄入口径 |
| `npm run build` | 类型检查并生成 dist |
| `npm run preview` | 构建预览；不作为生产服务器，不使用开发 API 代理 |

新增依赖同步 package.json 和 package-lock.json。保留自己的本地环境文件，不提交 node_modules、dist、实际密码或凭据。

## 2. 当前路由与导航

单一 Data Router，页面和较大布局按路由懒加载。

| 路径 | 行为 |
| --- | --- |
| `/`、`/login` | 共用登录布局；已登录自动进入 `/chat` |
| `/chat` | 冰箱助手的新对话入口，首次发送前不建历史 URL |
| `/chat/main/:id` | 聊天记录，id 为八位小写十六进制 |
| `/fridge` | 冰箱批次卡片、临期提示、资料与修改弹窗 |
| `/recipes` | 菜谱历史、确认摄入与营养概览、偏好及食用记录 |
| `/profile` | 大幅人体与健康需求、明确偏好／限制、默认／个性化演示；无 user_id 参数 |
| `/about` | 项目与助手说明 |
| `/settings/models` | 独立配置聊天、识图、向量模型的 API 地址、模型名称和 Key |
| `*`、非法历史 ID | 404；实际记录缺失时显示聊天资源状态 |

受保护页面检查后端 Cookie 会话，未登录进入 `/login`。局域网地址不替代会话；前端不选择用户 ID，家庭范围由后端确定。

**普通导航一律用 NavLink。** 按用户本轮要求，仅 AuthEntryLayout、ProtectedLayout、ChatPage 可使用声明式 Navigate，分别处理入口跳转、登录保护、首次创建会话后的 URL。ESLint 只对三个文件放行；Link、useNavigate、redirect、浏览器地址 API 等仍被禁止。提交、展开和刷新使用按钮。

点击“新对话”、主导航“对话”、菜谱规划或健康需求入口，均进入 `/chat`。旧 `/chat/health/:id` 地址显示 404。开发预览会清除本标签页缓存中的旧分支示例，并保留有效的 main 记录。此前的旧路由兼容方案由本次决定替代。

## 3. 横竖屏布局

- 横屏：应用导航在左侧，聊天区旁显示统一历史列表，支持搜索、置顶、单层文件夹、归档和回收站恢复。
- 竖屏：应用导航置顶；聊天页左上角按钮打开占满屏幕的历史面板。Radix Dialog 提供焦点约束，选中记录后导航并关闭，关闭按钮和 Esc 可退出。
- 主切换使用 CSS `orientation: portrait`，兼容竖屏平板；窄横屏缩窄历史栏。视口使用 100dvh，内容独立滚动。
- 竖屏主导航横向滚动，主题与退出固定可达；普通业务页不使用聊天历史布局。健康页横屏人体左／需求右，竖屏上下排列。
- Enter 发送、Shift + Enter 换行，中文输入法组合输入不触发发送。

## 4. 目录与组件规范

```text
src/
├── main.tsx
├── app/
│   ├── App/
│   ├── router/router.tsx
│   ├── layouts/                  # AuthEntry、Protected、App、Chat 布局
│   ├── components/AppNavigation/
│   ├── providers/                # Query、会话和 SSE 装配
│   └── styles/index.css
├── pages/                       # login、chat、fridge、recipes、profile、about、error
├── features/
│   ├── session/                 # Cookie 会话 API、读取与登录/退出
│   ├── chat/                    # 助手配置、历史适配器、组件与草稿交互
│   ├── fridge/                  # 库存 DTO／适配器、批次卡片、编辑表单及独立演示
│   ├── recipes/                 # 历史／摄入视图、接口预留、表单及独立演示
│   ├── profile/                 # W12、健康视图适配、人体及默认／个性化演示
│   └── tasks/                   # W09 与嵌入式任务状态
├── shared/
│   ├── api/                     # Axios、JSON 信封、SSE 及校验
│   ├── query/                   # QueryClient、查询键、失效与退出缓存处理
│   ├── forms/useAppForm.ts
│   ├── nutrition/               # 营养展示模型；演示精确加法不用于生产计算
│   ├── hooks/useUpdatesStream.ts
│   ├── store/createAppStore.ts
│   ├── components/              # BrandMark、ErrorState、ui/<Component>/
│   └── utils/                   # 错误收窄、cn、预览存储
└── types/global.d.ts
```

业务目录按需创建。依赖方向 `app → pages → features → shared`，shared 不反向依赖业务，feature 不依赖 page/app，页面不互相导入，跨业务组合由页面或应用层完成。

后续新增页面时，在 pages 下创建同名组件目录，再注册到 ProtectedLayout / AppLayout 的 children，并在 AppNavigation 增加 NavLink；只有需要聊天历史的区域才使用 ChatLayout。API、schema 和业务 Hook 放对应 feature，不复制整套布局。

`@/` 指向 src，在 Vite、根 tsconfig.json 和 tsconfig.app.json 中保持一致；根别名也供 shadcn CLI 解析。跨层使用别名，组件同目录使用相对路径。DTO 保留契约字段名，不随内部命名转换 snake_case。

**每个自有 React 组件都有与它完全同名的目录，内部同时包含同名 TSX 和 CSS Module。** 页面、布局、Provider 与弹层也遵守。一文件只定义一个组件；辅助类型和纯函数可以同文件。无 DOM 的 Provider 同样保留并导入 CSS Module，以注释说明无需可视样式。

```text
ChatComposer/
├── ChatComposer.tsx
└── ChatComposer.module.css
```

组件、TSX 与组件目录 PascalCase；普通目录/工具 lowerCamelCase，Hook 为 useXxx，store 为 useXxxStore。

## 5. 状态、表单与样式

- **TanStack Query** 管理会话、库存、任务、画像与聊天读取等服务端状态，不复制一份到 Zustand。稳定 QueryClient 已挂载，默认 staleTime=30s、gcTime=5min，重新聚焦或网络恢复可刷新过期查询。
- **Zustand + Immer** 管理当前助手、新对话修订号、预览开关等客户端共享交互。使用 createAppStore，默认 devtools + immer、selector 订阅，devtools 仅开发启用；不默认 persist 健康资料或会话凭据。
- **RHF + Zod** 管理字段、错误与提交状态。useAppForm 默认 onBlur / onChange 重校验，区分 Zod 输入和转换后的输出；原生输入优先 register，受控组件用 Controller，不重复注册。
- 表单提供 label、htmlFor、aria-describedby、aria-invalid，使用 FieldError。异步提交返回/await mutateAsync；提交按钮显式 type=submit，普通 Button 默认 type=button。
- 422 按实际 details 映射字段，409 重新读取后审阅；数量保留十进制字符串，不用 valueAsNumber 或 coerce.number 隐式转换计量。
- Tailwind v4 负责布局与通用样式，复杂局部规则写 CSS Modules；不在组件内写 style、style 标签或 CSS-in-JS。全局 CSS 只放主题、Tailwind 入口与基础规则。
- 组件颜色统一引用 background/foreground、card、muted、accent、border、primary、destructive 等语义变量，禁止另写固定的浅色背景或绿色文字。登录页、侧栏、弹层和错误页都随主题切换；红色用于错误、临期、过期及明确风险，不将全部剩菜或长期存放统一标红。
- 模块类名全部 camelCase；Vite 固定 `localsConvention: 'camelCaseOnly'`、`generateScopedName: '[name]__[local]___[hash:base64:8]'`。使用 @apply 时按实际位置 @reference 全局入口，不重复引入整份 Tailwind。

shadcn/ui 使用 TypeScript、非 RSC、new-york、Tailwind v4 与语义主题变量。基础组件为 Button、Input、Label、Textarea、Field、FieldDescription、FieldError，类名合并用 cn。[源码来源与 MIT 许可](src/shared/components/ui/README.md)随组件保存。

```powershell
npx shadcn@4.22.1 info
npx shadcn@4.22.1 add <组件名>
```

CLI 可能生成小写平铺、多组件文件；**先拆到各自同名目录、补齐并导入 CSS Module、修正引用，再纳入项目**。CLI 清单不一定识别自定义目录，不能据此覆盖组件或关闭 ESLint。

### 外观切换

登录页右上角、应用导航底部（竖屏时顶部）提供主题菜单，选择浅色、深色或跟随系统。偏好仅以 `agentfridge.theme` 保存至 localStorage，与登录和家庭数据分开；默认跟随系统，系统外观变化及其他标签页的偏好变化会同步。存储不可用时仍可在当前页面切换。

ThemeProvider 通过 html 的 light/dark 类切换全局变量，index.html 在 React 挂载前恢复偏好以减少首屏闪色。Provider、切换按钮仍遵守同名目录与 CSS Module 规范，不引入 CSS-in-JS 或外部字体请求。

## 6. API、会话与 SSE

AJAX 统一使用 shared/api/http.ts 的 Axios，withCredentials=true、默认15秒超时；禁止原生 fetch / XMLHttpRequest，不在组件内另建实例。检查 HTTP 状态与 ok/data/error；查询成功也须判断任务 data.state。通过 Zod 收窄未知响应，不断言未校验的数据。

W02 读取家庭摘要和 CSRF，不依赖 user_id；W01 登录成功进入聊天，密码不持久化，登录 mutation 无订阅后立即回收。W03 退出携带 X-CSRF-Token 并验证 logged_out。退出保留活动会话 Query 对象、更新认证状态并清理业务缓存，避免 client.clear 使观察者保留旧登录状态。

SessionRuntime 安装统一 Axios 会话拦截器：登录与只读请求不附加 CSRF，其他写请求默认使用当前会话 token，显式提供的请求头不被重写；不做 ASCII 过滤或枚举大小写转换弥补后端问题。受保护 API 返回401时清除认证和业务缓存，由现有路由保护进入登录页；403保留拒绝语义，不强制退出，也不自动重放写入。W01/W02 的401由其自身会话流程处理，避免递归检查。

画像只读 W12 `GET /api/v1/profile`，不附 user_id、不提供用户选择器或任意 household_id。真实接口不可用时显示失败和重试，不使用演示或默认参考填充失败。适配器按已冻结字段严格校验 `scope`、`mode`、`label`、`targets`、`inferred`、`default_reference`、`missing_fields`：默认模式不生成数值目标，推测一律标为待确认，资料缺项单独列出。家庭记录不能自动作为某个人的完整摄入。

W07 `GET /api/v1/inventory` 已接入游标读取，使用严格 Zod DTO 和 Decimal 字符串。合并页面必须具有同一 inventory_version；不同版本不拼接，提示刷新。分类与搜索已改为服务端筛选（`category`／`q` 进入 Query key，换筛选从第一页开始，输入 300ms 防抖）；预览模式在本地按同一语义筛选。上方数量仍只统计已加载批次，不能当作冰箱全量统计。

2026-10-29 修复读取映射：保留后端明确提供的到期时间、长期存放标记、照片引用、营养、购买／制作／开封日期和备注；精确时刻优先于仅日期，未知仍为 null。已有风险提示独立保留，不被未来到期时间掩盖，也不从风险字符串虚构到期时刻。

`FridgeGateway`、`RecipesGateway` 是前端适配接口，不是新增 HTTP 契约。已接线：批次修正（`POST /inventory/{lot_id}/corrections`，有照片时走 `corrections/photos` 的 multipart）、库存服务端筛选、菜谱与摄入逐页读取、`POST /intakes`、`GET /intakes/summary`。实现按契约只提交改动字段：未改动的日期不下发，避免把精确时刻降成日期；数量或单位清空写 null；营养提供即整组替换并在界面说明缺失项；每次提交生成一个幂等 Key。摄入概览优先使用服务端全范围汇总，加载或失败时退回已加载记录。仍未接线：菜谱纠错／删除／导出入口，对应界面保留"暂不可用"。W06 只用于原未完成观察，不能作为所有已入库批次的编辑接口。

聊天统一使用 main。真实发送调用 `POST /chat/conversations/main/{route_id}/messages`，补答携带详情返回的 `waiting_request_id`，首次发送成功后进入八位 ID 的历史路由。列表、详情、置顶、文件夹与管理操作均使用后端 API；原 `/chat/requests` 预留提交 helper、`PendingContractError` 和主动抛错测试路由已移除。SSE 仍推送任务与业务状态变化，收到任务更新后重新读取聊天；当前不是逐 token 回复流。

SSE 沿用 W13 `/api/v1/updates` 同源 EventSource。SessionRuntime 在真实会话有效后建立唯一订阅，未登录、预览或退出不连接。原生 EventSource 负责重连，应用不另开并行连接。

SSE error 会通过 W02 再检查会话，同一时间的重复检查由 Query 合并。确认401后退出并关闭流；网络失败不伪装为退出，界面提示连接异常。SSE 自身不暴露 HTTP 状态，不能把每次断线都直接判成401。

- 建连/重连后失效当前家庭的已挂载查询；task.updated 刷新任务，inventory.updated/profile.updated 刷新相应快照和相关提案。事件只通知，结果由 Axios 重读。
- 家庭使用 household 命名空间，预览使用 preview，均不依赖用户 ID；命名空间不构成后端授权，退出清理。
- 查询仅对 Axios 网络/5xx 错误最多重试2次；取消、4xx 和普通程序错误不重试。mutation 默认 retry=false，业务写入的幂等 Key 和版本继续按契约处理。
- 当前未定义聊天 token 流或完整事件重放，不自造增量协议，也不宣称可靠 Last-Event-ID 补发。
- 新页面不另建 SSE 连接；补齐后端已实现的 recipes.updated，失效当前身份的菜谱／摄入视图查询。库存和画像继续沿已有通知失效查询。查询范围按 household／preview 隔离，退出清除所有开发演示键但保留主题。
- 浏览器只访问用户业务 API，不直连 PostgreSQL、工具域、AgentArts、云模型或私有存储。

W09 的 `features/tasks` 提供类型校验、读取与嵌入式 TaskStatus。HTTP200/ok=true只代表查询成功，任务仍可能failed、waiting_user或retryable；状态不能统一显示为成功。组件分别显示原任务 request_id 和本次查询 request_id，并提供复制/选中。聊天适配器可通过前端会话视图的可选 taskId 提供关联；未给ID不发请求，不新增任务页面或伪造任务。完整聊天历史/任务归档仍待后端接口对齐。

### 食物、摄入和健康展示规则

- 预计到期由后端提供。前端仅按有效时刻区分 `0 < 剩余时间 <= 24h` 临期、`<= 0` 已过期；存放较久须有后端标记，不设置前端任意天数。未知到期不等于安全或过期。
- 零食卡片不显示进入和预计过期时间，保留营养及资料修改入口；如有明确风险仍显示警示。新鲜食材、剩菜和未知食材按用户要求展示日期，缺值待补充。
- 每张卡片均可打开资料弹窗。照片和文字可分别或组合输入；沿事件设计限制为 JPEG／PNG／WebP、最多三张、每张 5MB，服务端仍需验证真实格式及总大小。热量须有每份／每 100g 等基准，日期、数量和缺值不隐式猜测。
- 接受菜谱、制作、取出与实际食用分开；摄入须有食用日期与实际份量。营养留空是未知，不用整份菜谱自动补齐，不从当前一页合计全天。当前精确小数求和只服务开发演示，生产汇总和营养计算由后端提供。
- 健康默认参考标注“默认，未个性化”，由后端定义适用范围、来源和版本；开发样例不给统一个体默认数值。虚构个性化目标明确标注演示，对话推测待确认，不能覆盖明确目标或限制。人体是本地 SVG 信息示意，不表示诊断。
- 弹窗具有标题、说明、焦点约束、关闭／Esc、未保存修改确认和字段错误。提交失败就近提示，不显示保存成功；普通 API 错误保留可选中的 request_id。

基线与已落地字段见[接口规范 v0.1](../../docs/接口规范/接口规范_v0.1.md)。历史 typed fetch 按用户要求使用 Axios。

| 环境变量 | 默认值 | 用途 |
| --- | --- | --- |
| VITE_API_BASE_URL | /api/v1 | 构建时公开的同源前缀，不能放凭据 |
| API_PROXY_TARGET | http://127.0.0.1:8000 | 仅 Vite 开发代理目标 |
| VITE_FRONTEND_PREVIEW | true | 仅开发预览，生产始终关闭 |

## 7. 错误处理

自定义 AppRouteError 固定在 `src/types/global.d.ts`，使用时由 shared/utils/routeError.ts 的 type guard 收窄 unknown。它描述可展示的路由错误，不重定义后端信封。

主动 throw 使用 satisfies AppRouteError，标准响应错误用 isRouteErrorResponse。未知异常安全500兜底，不显示 Error.message、堆栈、SQL 或原始响应体。表单及 mutation 的预期错误就近展示；边界不自动捕获独立异步事件。

404 和错误页有可访问标题、焦点、返回入口和恢复动作。SPA界面404不保证Nginx回退HTML的HTTP状态也是404，接口状态仍由后端决定。

## 8. public 规范

public 仅放固定 URL、可原样公开的资源。favicon.svg 保留；其他目录按需创建，不用占位文件预建。

```text
public/
├── favicon.svg
├── robots.txt                   # 按需
├── manifest.webmanifest          # 真正接入 PWA 时再添加
└── static/
    ├── images/<模块名>/
    ├── icons/
    ├── fonts/
    ├── files/
    └── media/
```

资源目录和文件名小写英文加连字符，引用 `/static/...`，不写 `/public/...` 或使用 @/ 导入。需要哈希和构建检查的资源放源码，通过 import 引入。

不放源码、README、真实测试数据、上传图片、健康资料或密钥。不建 public/assets、public/index.html，/assets 保留给 Vite 哈希资源。固定资源更新用版本文件名，缺失资源返回404而非回退HTML。

当前 `public/static/images/fridge/demo-*.svg` 是六张本地黑白食品示意图，界面标注“示意图”，没有外部图片请求；不能当作真实库存照片。人体 SVG 为独立 HumanFigure 组件，样式仍在其 CSS Module。用户照片不写入 public。

## 9. 局域网与 Nginx

配置为 [deploy/nginx.conf](deploy/nginx.conf)，是置于 http 上下文的 server 片段，不能作为完整主配置直接运行。先检查并构建，再部署 dist，由同源 /api 转发后端。

```powershell
npm ci
npm run lint
npm test
npm run build
```

Linux 同机示例：

```bash
sudo mkdir -p /usr/share/nginx/html
sudo cp -r dist/. /usr/share/nginx/html/
sudo cp deploy/nginx.conf /etc/nginx/conf.d/agentfridge.conf
sudo nginx -t
sudo nginx -s reload
```

主配置加载 mime.types 并包含 conf.d/*.conf。root 指向直接含 index.html 的目录，server_name 按实际地址设置；proxy_pass 替换成可达后端，末尾不加 /，保留 /api/v1。Cookie、Origin、Secure/SameSite 与后端约定一致。

Windows 的 root 可设为 `E:/workingland/huawei_ICT/AgentFridge/apps/frontend/dist`，主配置 http 内 include 本文件，先运行 nginx.exe -t，再 nginx.exe -s reload。初次后台启动使用 `Start-Process .\nginx.exe -WindowStyle Hidden`。

开发需要局域网设备访问时使用 `npm run dev -- --host 0.0.0.0`，通过开发机局域网地址访问，API仍走Vite代理；可信Origin由后端负责人按实际地址配置。当前按域名根路径部署，子路径需同步 base/basename。

模板保留深链接回退、静态资源404、/assets长期缓存、/static短缓存、API与SSE关闭缓冲/读取超时、20m上传上限。后端继续校验文件；模板存在不代表完成真实Nginx、HTTPS和SSE心跳联调。

## 10. 协作与验证

本助手按当次用户授权处理 Git 交付；此前本地实现回合未提交或推送，本次 2026-10-29 已获用户明确授权检查、修复并创建 PR。只有 A 可以合并，A 的改动仍需非作者审查。

不修改全局README。交付前检查类型、Lint、测试、构建以及登录入口、默认助手、八位ID、刷新恢复、横竖屏、全屏历史、画像数据边界和退出。真实接口、浏览器模拟和本地预览分开记录，不能互相替代。

当前 58 项测试覆盖单一 main 入口、旧分支预览缓存清理、ID 碰撞、预览续聊、错误收窄、SSE 与缓存隔离、表单、库存与摄入，以及本轮新增的接口适配用例（批次修正掩码、摄入映射与汇总、历史分页与置顶版本、W12 校验、公开错误码映射）。`scripts/apiContractSmoke.mjs` 用适配器自身的协议模块对真实 FastAPI 做联调冒烟，默认跳过无库存批次时的修正分支；运行方式见文件头。[检查与修复记录](../../docs/开发/开发与联调记录.md#backend-validation)保留此前的真实登录及双标签同步记录，本轮接口复核见[前端接口接线与后端接口复核](../../docs/审查/前端接口接线与后端接口复核_20261206.md)。

官方参考：[Navigate](https://reactrouter.com/7.18.4/api/components/Navigate)、[Radix Dialog](https://www.radix-ui.com/primitives/docs/components/dialog)、[TanStack Query](https://tanstack.com/query/latest/docs/framework/react/guides/important-defaults)、[shadcn Vite](https://ui.shadcn.com/docs/installation/vite)、[RHF resolver](https://github.com/react-hook-form/resolvers#typescript)。

主题参考：[shadcn 语义变量](https://ui.shadcn.com/docs/theming)、[Vite 深色模式](https://ui.shadcn.com/docs/dark-mode/vite)。


## 2026-12-11 真实联调与接口对齐

完整接口核对、待接功能与部署交接见[本轮说明](docs/接口对齐审查与联调交接_20261211.md)。本轮未提交 Git、推送分支或部署云端。

- 聊天文件夹为单层，每段聊天归属一个文件夹；删除文件夹把记录移回未分类。归档可恢复，删除进入回收站，恢复时保留原分类和归档状态。已确认的库存、菜谱和画像不会随聊天删除而撤销。
- 食品卡片“删除”打开移除弹窗，记录吃完／丢弃／录入错误／其他原因。后台保留批次与调整流水；当前库存和智能体工具排除已移除批次，不自动生成摄入。
- 模型设置三类独立保存，只验证正在保存的类别。API 地址填写 OpenAI 兼容接口的基础地址，例如 `https://api.example.com/v1`，不带 `/chat/completions` 或 `/embeddings`。Key 留空保留已有值；页面只接收是否已配置，不接收明文。支持保存后测试连接；测试会调用对应模型服务。
- 聊天／识图设置由下一次模型请求读取；更换向量模型或地址后，需要重建对应集合并重启 RAG。新模型维度通过 RAG 部署配置指定，不能把旧集合的向量直接混用。

本地后端目录执行 `uv run alembic upgrade head`，本次新版本为 `20261211_pg_0009`。先用真实账号登录，再保存聊天连接并测试。模型连接不代替 AgentArts 的运行时入口和平台凭据：后端需配置 `AF_AGENTARTS_ENABLED=true`、端点、区域及既有 AK/SK。

AgentArts 与 RAG 进程配置 `AGENTFRIDGE_MODEL_SETTINGS_URL=<业务后端>/api/v1/settings/models/runtime` 和 `AGENTFRIDGE_MODEL_SETTINGS_TOKEN`，令牌与后端 `AF_SERVICE_MODEL_SETTINGS_TOKEN` 一致。云端运行时必须能访问该 URL；仅更新网页或后端不会更新已有运行时镜像。详细发布顺序见交接文档。

## 2026-12-12 聊天记录批量管理

在聊天记录的“对话”或“已归档”分类点击“批量管理”，逐条勾选或“全选当前结果”，然后选择“加入文件夹”或“批量删除”。手机端先展开全屏聊天记录，操作相同。

- 全选仅覆盖当前搜索与分类筛选结果；更改搜索或分类会清空勾选。多选期间点击记录只勾选，不跳转聊天。
- 加入文件夹需要先创建文件夹；每段对话仍只归属一个文件夹，移动不改变归档状态。删除经一次确认后移入回收站，沿用原有恢复入口。
- 批量操作复用 `POST /api/v1/chat/conversations/main/{id}/management`，逐条提交原版本、独立幂等键及 `move`／`delete` 动作；沿用 Axios、会话与 CSRF，不新增批量后端端点或数据库迁移。
- 每条独立提交，整批不保证原子性。弹窗显示处理进度，完成后统一刷新聊天列表与详情；部分失败时展示成功数量与各条失败原因，仅保留失败项的勾选以便重试。

实现入口：[历史侧栏](src/features/chat/components/HistorySidebar/HistorySidebar.tsx)、[批量确认弹窗](src/features/chat/components/HistoryBatchDialog/HistoryBatchDialog.tsx)、[批量管理 Hook](src/features/chat/hooks/useBatchChatManagement.ts)。组件继续使用同名目录、TSX 与 CSS Module，颜色沿用深浅主题语义变量。

本轮最终复验：生产构建、105 项前端测试及全项目 ESLint 均通过。浏览器预览覆盖桌面及 390×844 手机布局、深浅主题、批量移动、搜索范围、取消删除、回收站持久化与恢复，以及注入单条失败后的保留勾选和重试。浏览器使用开发预览数据；本轮未执行生产数据库或云端联调。
