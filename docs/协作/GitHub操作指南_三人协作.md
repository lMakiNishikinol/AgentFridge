# A/B/C 三人协作操作指南：GitHub Desktop 与 Git CLI

> 2026-10-26 更新｜配合[正式协作规范](../../CONTRIBUTING.md)使用，适用于 A/B/C 三人；本轮统一 PR 格式与本地模板已获用户确认。所有 Issue 编号、分支、版本和样例路径均为示例，不代表已经创建。本轮只修改本地文档，以下命令没有实际执行。

三人均可选择 **GitHub Desktop + 网页** 或 **Git CLI + 网页**，两种方式使用同一套仓库、分支和审查规则。Git CLI 是 `git` 命令；可选的 GitHub CLI 是 `gh` 命令，用于 Git 本身不管理的 Issue、PR 和审查。文本编辑器负责修改代码、Markdown、提示词与配置。

**2026-10-25 最新规则：所有测试版本、个人开发／个人产出、实验、rubbish、正式代码、SQL、资料与文档，都先 Commit／Push 到任务分支，再创建 PR；仅 A 可以合并任何分支或 PR。B/C 负责开发、推送、讨论与 Review，不点击合并／Update branch，不启用自动合并。rubbish 用注明“仅留档，不合并”的 Draft PR 保存，正式主线仅保留目录说明。** 需要同步其他分支或处理合并冲突时由 A 执行，第 8.5 节区分成员操作。

| 你要做什么 | 阅读位置 |
| --- | --- |
| 了解概念、分工与准备 | 第 1—2 节，三人共同阅读 |
| 使用 GitHub Desktop 完成一轮任务 | 第 3 节 |
| 复制 Issue、PR 模板并给队友审查 | 第 4—6 节，两种操作方式通用 |
| 排查常见问题 | 第 7 节 |
| 使用 Git CLI 完成一轮任务、同步与处理冲突 | 第 8.1—8.7 节 |
| 从命令行管理 GitHub Issue／PR | 第 8.8 节，可选安装 `gh` |

同一份本地副本可以交替使用 Desktop 与 CLI；每次先确认当前仓库、分支和工作区状态。同一个步骤只做一次，已用 Desktop 完成的操作无需再用命令行重复执行。

2026-10-25 更新：真实仓库已由用户建立并上传，地址见 [项目 README](../../README.md)。本指南中首次建仓步骤仅适用于尚未取得副本的成员，不重复初始化；新的 [接口协作规则](../../CONTRIBUTING.md)第 9 节和 [v0.1 契约](../接口规范/接口规范_v0.1.md)用于联调。


## 1. 先认清八个词

| 名词 | 在本项目中是什么意思 |
| --- | --- |
| Repository／仓库 | 团队共同保存文件和历史的位置；仓库根目录为 AgentFridge，应用与资产在 apps 下 |
| Issue | 一张任务或问题单，写清谁做、交什么、怎样验收 |
| Clone | 把远端仓库下载为带 Git 历史的本地副本；不是下载 ZIP |
| Branch／分支 | 从共同基线分出来完成一个任务的工作线 |
| Commit／提交 | 把一组已选文件的改动保存到本地 Git 历史 |
| Push／推送 | 把本地提交传到 GitHub；提交后没有推送，队友还看不到 |
| Pull Request／PR | 请求把任务分支合入 `main`，供队友审查；不是「拉取代码」按钮 |
| Review／Merge | Review 是审查，Merge 是把认可的改动并入目标分支 |

`Fetch` 检查远端新提交；`Pull` 把当前分支远端更新同步到本地。只点 Fetch 不一定已把队友的文件更新到本地。修改文件、Commit、Push、PR 合并、AgentArts 发布是不同步骤。

## 2. 开始前准备

真实仓库已由用户建立。尚未取得副本的成员执行首次克隆；已有正确 Git 副本则直接同步，不重新初始化或覆盖资料。仓库地址见 README，成员权限由 A 核对。

1. A 确认默认分支为 `main`、B/C 写权限和正式规范中的仓库设置；B/C 使用自己的 GitHub 账号接受邀请。三人各用自己的账号。
2. Desktop 路线安装并登录 [GitHub Desktop](https://desktop.github.com/)；CLI 路线安装 [Git](https://git-scm.com/install/)。准备 VS Code 等编辑器。
3. Desktop 路线在 `File → Clone repository → URL` 填真实仓库地址，选择新的本地位置并 Clone。CLI 路线按第 8.1 节克隆。已经拥有正确 Git 副本的成员直接打开，不重复克隆。
4. 首次提交前，检查自己的 Git 提交姓名与邮箱；Desktop 在设置中配置，CLI 在第 8.1 节配置。提交作者信息与 GitHub 登录权限是两件事。
5. 三人共同阅读 README、正式协作规范和本指南。A 查[主方案](../方案/智能冰箱项目实施方案_六周.md)第 11 节，B/C 分别查 [B 路线](../学习/B_AgentArts学习路线_三天节点详版.md)、[C 路线](../学习/C_AgentArts学习路线_三天节点详版.md)。

若 Desktop 提示创建 Fork，先检查是否登录错账号、邀请未接受或缺少写权限，再由 A 核对权限；团队直接在同一仓库建分支，不要求每人先 Fork。Clone 的官方操作见 [GitHub Desktop 克隆说明](https://docs.github.com/en/desktop/adding-and-cloning-repositories/cloning-and-forking-repositories-from-github-desktop)。

给 A 的准备提醒：未来只把 `AgentFridge` 作为项目根目录。当前文档已在该目录内，仓库初始化方式由 A 自行选择；不要把整个 `huawei_ICT` 的历史和内部工作资料误传进去，也不要向已有文件的目录盲目 Clone。

## 3. GitHub Desktop：完成一轮任务

三人的操作相同，任务内容、审查人和交付路径按职责替换。以下演示使用 B 的文档任务，A/C 也按同一流程操作；所有编号需替换成真实编号。

| 成员 | 任务示例 | 分支示例 | 审查安排 |
| --- | --- | --- | --- |
| A | 库存事件幂等接口 | `feat/11-a-inventory-idempotency` | B 或 C 独立复现；A 对技术实现负责，不能自我批准 |
| B | 识图未知路径交接 | `docs/12-b-vision-handoff` | C 审查；接口／适配变更由 A 参与 |
| C | 知识来源与无检索结果处理 | `docs/13-c-knowledge-sources` | B 审查；接口变更由 A 参与 |

### 第一步：开任务或领取已有任务

在 GitHub 仓库页面进入 `Issues`。已有任务就打开认领；没有则点 `New issue`，使用本文后面的任务模板。设置 Assignee 为自己，没有权限设置时请 A 协助。

标题示例：`[S1][B][F02-F03] 识图未知路径与交接样例`。

这一任务的交付是可复现的工作流和说明，不是只看完课程。验收可关联固定方案 V01、V02、V03：可见食品返回候选，黑袋保留未知路径，不可访问图片明确失败。准备个人平台资产的实际版本和外部调用证据。

### 第二步：同步 main，再建分支

在 Desktop 确认 `Current Repository` 是团队的 AgentFridge，`Current Branch` 是 `main`。在无未提交改动时点 `Fetch origin`；如出现 `Pull origin`，继续点击完成同步。

通过 `Current Branch → New Branch` 建立 `docs/12-b-vision-handoff`，确认从最新 `main` 建立。以后正式功能可用 `feat/12-b-vision-unknown`。每个任务重新建分支，不使用同一个分支做完六周全部任务。

创建／发布分支的按钮说明见 [GitHub Desktop 分支管理](https://docs.github.com/en/desktop/making-changes-in-a-branch/managing-branches-in-github-desktop?platform=windows)。

### 第三步：编辑交付文件，并记录平台改动

用编辑器打开克隆目录。可按团队约定新建 `docs/交接/B-S1-识图交接.md`；这是未来示例位置，本轮并未创建这份交接文件。

至少写清：

- 目标、对应 Issue、负责人、工作流名称与实际版本。
- 输入字段、类型、节点引用及结束输出映射。
- 一组成功、一组未知和一组失败样例及实际结果。
- 运行方式：平台预览还是已发布 API；日期、Trace 引用和脱敏证据。
- 依赖的接口、未完成部分，以及队友重跑所需的步骤。

B/C 在 AgentArts 控制台操作后，要把提示词、节点映射和版本说明同步进文件。若平台暂不能导出，就手写可复现节点表并补必要截图。仅修改云端而未提交记录，队友无法审查这次变化。

需要 A 的工具但尚未就绪时，可先用明确标记的模拟响应排错，同时在 Issue 记录依赖；最终验收前改用真实工具，并分别记录结果。

### 第四步：Commit，再 Push

返回 Desktop 的 `Changes`，逐个点开差异，确认只选中本次相关文件。若意外出现大量依赖、图片、备份或密钥，先取消选中并请 A 处理忽略配置，不能直接全部提交。

在 Summary 填：`docs: 补充识图未知路径交接 (#12)`，然后点击 `Commit to docs/12-b-vision-handoff`。

首次上传任务分支点 `Publish branch`；已经上传过则点 `Push origin`。这里发布的是已有仓库内的分支，和创建 GitHub 仓库、发布 AgentArts 都是不同操作。

### 第五步：在 GitHub 网页开 PR

推送后，网页通常提供比较分支的入口；也可进入 `Pull requests → New pull request`，选择：

```text
base: main
compare: docs/12-b-vision-handoff
```

检查差异确实是自己的任务，按第 5 节填写统一标题和 [PR 模板](../../.github/pull_request_template.md)，选择审查人。B 的平台说明请 C 审查；C 的资料和工作流请 B 审查；接口和适配草稿请 A 参与。还在开发时可开 Draft，准备交付后再标记可审查。

这次如果只交接说明、整个识图任务还没验收完成，正文写 `Refs #12`；只有本 PR 合并就完成该 Issue 时才写 `Closes #12`。

### 第六步：根据反馈继续改

审查者提出问题后，在原任务分支改文件、Commit、Push，同一个 PR 会继续更新，不需要为每轮修改再开一个 PR。

在评论里说明修改内容和新增证据。有实质改动后请对方重新审查；没有验证的部分照实保留。无法完成就记录阻塞与依赖，不把未完成项目勾选为通过。

### 第七步：合并、联调、收尾

按团队约定，只有 A 在条件满足后执行合并；B/C 即使看到绿色按钮也不合并。A 自己的 PR 仍需 B 或 C 非作者审查。若还需云端发布或真实联调，Issue 保持打开，负责人补上版本、结果与证据后再关闭。

合并后回到 Desktop，先确认工作区没有遗留改动，切换 `main`，Fetch 并 Pull；下一项任务从更新后的 `main` 建新分支。确认远端任务分支已合并后，再按界面提示清理本地旧分支。

第一轮做完，你应该能把「Issue → 任务分支 → 文件／平台改动 → Commit → Push → PR → 审查 → 合并 → 验收」完整走通。

## 4. 可以直接复制的任务模板

下列文本复制到 Issue 正文即可；本轮没有安装自动 Issue 模板。

```markdown
## 目标与依据
对应阶段：S__；功能：F__；主方案章节／验收用例：__
本任务要实现的可观察行为：__

## 分工与预算
负责人：A、B 或 C 中的一人（网页 Assignee 设置为实际账号）
协作者／审查者：__
预计工时：__h，计入既有阶段预算；实际工时持续更新
状态：待开始

## 交付物
- 文件／平台资产：__
- 版本／契约：__
- 输入输出样例及运行证据：__

## 依赖
- 关联 Issue：#实际编号；需要谁提供什么：__
- 依赖未完成时，可先做：__

## 验收清单
- [ ] 正常路径可按步骤复现
- [ ] 适用的未知或错误路径符合预期
- [ ] 队友能使用脱敏样例和版本说明重跑
- [ ] 若需平台发布／真实联调，已有对应证据

## 当前限制
未实现、未测试或仍用模拟响应的部分：__
```

阻塞时，在原 Issue 评论复制：

```markdown
状态：阻塞
现象与最小复现：__
预期结果／实际结果：__
已尝试：__
需要谁提供什么：__
已耗工时：__h；仍可继续的部分：__
相关版本、Trace 或脱敏错误：__
```

## 5. 已确认的 PR 格式与模板

2026-10-26 用户已确认统一格式，并要求写入本地 [`.github/pull_request_template.md`](../../.github/pull_request_template.md)。该文件是正文的唯一模板源，本节说明填写方式，不另维护第二份完整模板。

**当前只有本地模板文件，尚未推送或合入远端默认分支；网页是否自动预填以实际远端状态为准。** 现在需要时手工复制文件内容；以后合入默认分支后，再使用平台自动呈现的模板。模板不自动生成标题、指定审查人、设置 Draft 或强制阻止合并。

### 5.1 标题怎样写

```text
类型(模块): 本次改动的具体内容 (#Issue编号)
```

| 类型 | 含义 |
| --- | --- |
| `feat` / `fix` | 新功能／问题修复 |
| `docs` / `test` | 文档／测试 |
| `refactor` / `chore` | 重构／配置与维护 |
| `experiment` / `rubbish` | 实验／仅留档 |

模块从 `frontend`、`backend`、`agents`、`sql`、`store`、`docs`、`rubbish` 中选择。它表示本次主要改动范围，不是 Git 分支名。例如：

```text
feat(backend): 增加进出事件幂等校验 (#12)
fix(agents): 修复识图失败后仍返回成功的问题 (#18)
docs(store): 补充菜谱资料来源与使用说明 (#23)
rubbish(rubbish): 检测算法试写，仅留档，不合并 (#25)
```

数字仅为示例，替换成真实 Issue 编号。先认领或创建任务，不为符合标题编造编号。个人产出和实验也按同一格式提交；未就绪时使用 Draft。

### 5.2 正文怎样填

| 模板部分 | 必填内容／适用规则 |
| --- | --- |
| 关联任务 | 默认 `Refs #实际编号`；本次合并即完成全部验收时才改为 `Closes #实际编号`，不得保留占位编号 |
| 本次改动 | 要解决的问题、具体修改、主要文件或平台资产 |
| 验证记录 | 实际场景、输入与操作、结果和证据；标明真实、模拟、人工检查、失败及未执行的部分 |
| 集成与发布 | 接口／数据库／配置变化、适用的 AgentArts 版本、部署或迁移需求、责任人和恢复限制 |
| 提交前自查 | 按实际完成情况勾选；不适用条目不勾选，并明确说明“不适用” |

纯文档改动可以记录 Markdown 链接、内容一致性等人工检查，未涉及接口或部署的条目写“不适用”，不用伪造运行测试。AgentArts 改动应提供实际资产／发布版本、映射和证据；模拟通过不能写成真实发布版联调通过。

### 5.3 Desktop／网页和 GitHub CLI 怎样使用

- **Desktop／网页**：按第 3 节推送任务分支，打开 PR 创建页；按第 5.1 节填写标题，把本地模板正文复制过去并填完，再选择非作者审查。网页若已载入对应模板，则直接填写并核对与仓库模板一致。
- **Git CLI + 网页**：按第 8.3 节推送后，网页填写方式相同。
- **可选 GitHub CLI**：复制模板到仓库外临时文件，填写并检查正文，再使用第 8.8 节的 `--body-file` 命令；不要直接上传空模板。

rubbish 内容必须创建 Draft PR，标题注明“仅留档，不合并”，正文交代留档用途，不进入 main。至少一名非作者审查、仅 A 合并以及 B/C 不启用自动合并的规则不变；A 自己的 PR 同样需要 B 或 C 审查。

本次只确认 PR 格式与 PR 模板，Issue 自动模板尚未创建，也未因此获批。本轮没有执行示例中的推送、PR 创建或合并命令。

## 6. 三人怎样给队友 Review

1. 先读关联 Issue 的验收目标，再看 PR 说明。
2. 进入 `Files changed`，逐份看差异；看不懂就针对具体字段、节点或步骤提问。
3. 按 PR 样例重跑。平台资产需要具备权限、版本一致；没有权限就在评论里明确写出，不能冒充已运行。
4. 对问题点评论，例如「黑袋样例仍返回具体菜名，与 V02 不符；请保留 unknown 并补结束节点输出」。
5. 在 `Review changes` 选择 `Comment`、`Request changes` 或 `Approve`，提交审查，并写清自己核对了什么。

非作者的「我按这组输入重跑，得到这些结果」比一句「LGTM」更有用。Approve 只表示认可本次检查范围，不能代替没有做过的测试。具体按钮见 [GitHub 官方 PR 审查说明](https://docs.github.com/en/pull-requests/how-tos/review-pull-requests/reviewing-proposed-changes-in-a-pull-request)。

## 7. 常见问题

| 现象 | 处理方法 |
| --- | --- |
| Commit 了，队友看不到 | 检查是否 Publish branch／Push origin；再检查网页所在分支 |
| Fetch 之后文件没变化 | 确认是否需要 Pull，并检查 Current Branch；不要只刷新编辑器 |
| 文件改在 main 上，还没 Commit | 在 Desktop 创建任务分支，将这些未提交改动带到新分支，检查后再 Commit |
| 已经把任务 Commit 到本地 main | 先停止推送，请 A 协助保存为任务分支并恢复本地 main；不要盲目 Reset 或强推 |
| 显示有未提交改动，不能切分支 | 先识别改动属于哪个任务，再提交到正确分支或由 A 协助暂存；不要直接 Discard |
| PR 里包含队友无关改动 | 检查建分支的基点与比较分支，请 A 协助整理；不要继续叠加新任务 |
| PR 提示冲突 | 保存提交并在原 PR 请求 A 处理分支合并，作者配合确认内容；B/C 不自行合并，不直接全部选 ours/theirs |
| 推送被拒绝 | 核查账号、权限、仓库和规则提示；若远端有更新先协调同步，不用强推绕过 |
| 云端应用版本更新了，Git 没差异 | 同步高代码源码、依赖锁、镜像／运行时版本、映射和样例；云端发布不会自动变成本地提交 |
| PR 合并了，线上仍旧版本 | 检查后端部署与 AgentArts 发布状态；Git 合并不触发自动发布，除非以后实际建立了相应流水线 |
| 想撤销已合并改动 | 请 A 用 Revert PR／反向提交处理，平台与数据另行恢复；不改写 main 历史 |
| 误提交了密钥 | 立即通知 A，并撤销／轮换凭据，再清理历史；仅删除当前文件不能解除已泄露凭据的风险 |

只改少量 Markdown 时，也可在网页编辑器中创建新分支，再提交 PR；确认没有直接提交到 `main`。以后使用本地副本前同步远端，避免两边各改一份。

## 8. Git CLI：完成一轮任务

本节供 A/B/C 共同使用，命令示例使用 Windows PowerShell。**在正确的真实仓库副本中，准备执行对应步骤时才运行。** 每条命令成功后再继续；正文中的 Issue #12、PR #34、分支、姓名、邮箱和文件路径都要按真实任务替换。

### 8.1 首次克隆与配置身份

先安装 Git，检查命令可用：

```powershell
git --version
```

在准备存放代码的父目录打开终端。使用本项目真实地址，选择一个尚不存在的本地目录；示例故意使用 `AgentFridge-local`，避免与现有资料目录混淆。

```powershell
git clone "https://github.com/lMakiNishikinol/AgentFridge.git" AgentFridge-local
Set-Location AgentFridge-local
git status
```

已经有正确 Git 副本的成员跳过 Clone，直接进入自己的仓库目录。Git 仅允许克隆到不存在或为空的目标目录，不向现有文档目录覆盖克隆，见 [Git 官方 clone 文档](https://git-scm.com/docs/git-clone)。认证时使用自己的账号和受控凭据配置，不把令牌写入 URL 或文档。

首次在该副本提交前，配置本仓库的作者信息；姓名和邮箱替换为本人信息。邮箱也可使用本人 GitHub 账号的隐私邮箱。

```powershell
git config user.name "你的姓名"
git config user.email "你的提交邮箱"
git config --get user.name
git config --get user.email
```

以上未使用 `--global`，只影响该仓库。设置姓名邮箱不会授予 GitHub 写权限；推送权限仍由登录账号、邀请与仓库设置决定。

### 8.2 领取 Issue，从最新 main 建分支

先在网页按第 3 节领取任务、填写第 4 节模板。纯 Git 不创建 GitHub Issue；想用命令行管理 Issue 时看第 8.8 节。

在自己的 Git 仓库内，工作区干净时执行：

```powershell
git status
git switch main
git pull --ff-only origin main
git switch -c docs/12-b-vision-handoff
git branch --show-current
```

`git status` 应没有遗留修改；新任务从更新后的 `main` 建立。`--ff-only` 在本地与远端分叉时会停止，避免悄悄创建合并提交，见 [Git 官方 pull 文档](https://git-scm.com/docs/git-pull)。如失败，先查清是否在本地 `main` 做过任务提交，保留这些提交并由 A 与作者整理，不继续建分支或强推。

### 8.3 修改、检查、提交和推送

按 Issue 修改代码／文档。B/C 的平台改动还需保存提示词、映射、样例和版本；A 的代码改动按对应接口／页面／设备任务提供验证证据。下面仍以 B 的交接文件为例，这份示例交接文件需在任务实施时实际编写，本轮未创建。

```powershell
git status --short
git diff
git add "docs/交接/B-S1-识图交接.md"
git diff --cached
git commit -m "docs: 补充识图未知路径交接 (#12)"
git push -u origin docs/12-b-vision-handoff
```

先检查文件差异，再暂存指定文件；新增文件不一定出现在 `git diff` 中，要结合 `git status` 和 `git diff --cached` 查看。代码任务把示例路径换成真实改动文件，不使用 `git add .` 跳过检查。

`-u` 为该本地分支设置远端跟踪关系。首次推送成功后，后续同一分支的修改继续 Commit，再用 `git push` 上传即可。Commit 只在本地保存，Push 后队友才能看到。

### 8.4 开 PR 并处理反馈

推送成功后，在 GitHub 网页进入 `Pull requests → New pull request`，确认 `base: main`、`compare: 自己的任务分支`。按第 5 节填写统一标题与仓库 PR 模板，按正式规范指定非作者审查。命令行创建 PR 的可选操作见第 8.8 节。

收到反馈后继续在原任务分支改文件：

```powershell
git add "docs/交接/B-S1-识图交接.md"
git diff --cached
git commit -m "docs: 按审查意见补全失败样例 (#12)"
git push
```

同一 PR 会更新。补充验证结果并请审查者复查；尚需云端发布或真实联调时使用 `Refs #12`，只有本次合并就完整交付时才使用 `Closes #12`。

### 8.5 任务期间同步 main 与处理冲突

当公共契约等改动已合入 main，而任务仍在继续时，B/C 先检查并保存自己的任务提交，在原 PR 说明需要同步哪些主线改动，交给 A 处理。B/C 不自行执行 `git merge`、rebase 或网页 Update branch；未提交的工作也不要通过覆盖目录解决。

**以下跨分支同步与冲突命令仅供 A 执行。** A 与作者确认工作区及分支后，在对应任务分支操作；不在本地 main 合并任务后直推，以免绕过 PR：

```powershell
git status
git branch --show-current
git fetch origin
git merge -m "merge: 同步 main 到任务分支" origin/main
```

这里由 A 把主线合入任务分支。GitHub 正式 PR 仍由 A 在非作者审查后使用 Squash 合入 main；同步不代替审查。A 不用 rebase 或强推改写队友已推送历史。

无冲突时重跑受影响验收，再 `git push` 更新 PR。若出现冲突，按以下步骤处理：

1. `git status` 查看冲突文件，与同文件维护者确认两边分别要保留的内容。
2. 在编辑器中整理正确结果，移除 `<<<<<<<`、`=======`、`>>>>>>>` 等冲突标记，不直接全选 ours／theirs。
3. 对解决后的具体文件执行 `git add`；下面路径按真实冲突文件替换。

```powershell
git add "docs/交接/B-S1-识图交接.md"
git diff --cached
git commit -m "merge: 解决与 main 的冲突"
```

确认结果并重跑受影响验证，通过后再 `git push`。若暂时无法决定正确结果，可在该次 merge 尚未完成时运行 `git merge --abort` 返回合并前状态，并记录阻塞。开始 merge 前应提交好自己的改动；未提交改动可能影响恢复，见 [Git 官方 merge 文档](https://git-scm.com/docs/git-merge)。

如果是同一任务分支远端更新，B/C 可以在工作区干净时快进拉取；有分叉就停止并请 A 处理，不强推覆盖。A 完成同步并推送后，作者确认分支干净，在原任务分支运行 `git pull --ff-only`，重跑受影响验收并请非作者复查；失败时先沟通，不自行生成合并提交。

### 8.6 三人怎样在本地复现他人的 PR

GitHub 网页可以看差异，但需要运行验证时，审查者应取得 PR 的实际任务分支。以下假设 PR #34 来自 B 的 `docs/12-b-vision-handoff`，且自己工作区干净：

```powershell
git status
git fetch origin
git switch -c review/34-vision origin/docs/12-b-vision-handoff
git log -1 --oneline
```

这个 `review/...` 分支仅在本地用于复现，不向远端发布，也不改变团队短期任务分支规则。按 PR 说明检查实际版本、输入和结果，再到网页提交审查。作者推送新提交后，需要再次 Fetch 并更新本地审查分支，不能沿用旧运行结果：

```powershell
git fetch origin
git pull --ff-only origin docs/12-b-vision-handoff
```

若命令失败或发现自己在审查分支做过修改，先保存并查明差异。审查分支不用于直接修改作者分支；问题通过 Review 返回作者。A 的 PR 同样由 B 或 C 独立复现，不能由 A 自己批准。

### 8.7 合并后同步与收尾

满足至少一名非作者审查、问题解决和验收要求后，仅 A 在网页执行 `Squash and merge`，并清理已合入的远端任务分支。B/C 不执行合并；CLI 路线也通过 PR，不用本地合并加直推代替审查。仅留档的 rubbish PR 不合入 main，分支按 A 决定保留或处理。

每位成员在工作区干净时回到主线：

```powershell
git status
git switch main
git pull --ff-only origin main
git fetch --prune origin
```

`fetch --prune` 清理失效的远端跟踪引用，不删除本地任务分支。下次任务从最新 `main` 另建分支。

核实 PR 已合并、没有未推送成果、不再需要旧分支后，可尝试清理本地分支：

```powershell
git branch -d docs/12-b-vision-handoff
```

团队采用 Squash，Git 有时会因原提交未按祖先关系合入而拒绝 `-d`，即使 PR 已合并；这不表示需要再次合并。可以先保留分支，核实内容与提交后再处理，不把 `-D` 当成自动下一步。删除条件见 [Git 官方 branch 文档](https://git-scm.com/docs/git-branch)。

如还需 AgentArts 发布、后端部署或真实联调，Issue 保持打开，由 B／C／A 按既有责任补齐对应证据后再关闭。Git 分支收尾不代替云端交付。

### 8.8 可选：GitHub CLI 管理 Issue、PR 和审查

不安装 `gh` 也能用 Git CLI 配合网页完成上述全部流程。如果希望从终端管理 GitHub 事项，可安装 [GitHub CLI](https://cli.github.com/)，登录自己的账号：

```powershell
gh auth login
gh auth status
```

以下在已关联真实团队远端的仓库内执行。`gh` 登录与 Git 的 HTTPS／SSH 认证配置按实际环境核对；安装 `gh` 不代表所有 Git 认证已自动配置。

**创建 Issue。** 将第 4 节模板填完整，保存为仓库外临时文件，例如 `$env:TEMP\agentfridge-issue-body.md`；不把临时正文混入项目提交。然后执行：

```powershell
gh issue create --title "[S1][B][F02-F03] 识图未知路径与交接样例" --body-file "$env:TEMP\agentfridge-issue-body.md" --assignee "@me"
```

先看返回的真实 Issue 编号，再据此命名任务分支，不假设返回编号必为 #12。参数见 [gh issue create 官方文档](https://cli.github.com/manual/gh_issue_create)。

**创建 PR。** 完成 Git Commit／Push 后，先把本地模板复制到仓库外的临时正文文件。已有同名临时文件时，先检查并保留有用正文，再复制，避免覆盖未完成草稿：

```powershell
Copy-Item -LiteralPath ".github/pull_request_template.md" -Destination "$env:TEMP\agentfridge-pr-body.md"
```

用编辑器打开临时文件，按第 5 节替换占位内容、填写实际验证结果，确认内容完整后，才在实际任务分支执行以下创建命令：

```powershell
gh pr create --base main --head docs/12-b-vision-handoff --title "docs(agents): 识图未知路径交接 (#12)" --body-file "$env:TEMP\agentfridge-pr-body.md"
```

记录真实 PR 编号，并在网页指定审查人；仍在开发时可加 `--draft`。多行正文通过 `--body-file` 读取，避免换行和引号转义错误，见 [gh pr create 官方文档](https://cli.github.com/manual/gh_pr_create)。

**提交审查。** 非作者完成实际检查后，按结果选择一种操作，正文替换成真实检查范围。以下 #34 需替换为真实 PR 编号：

```powershell
gh pr review 34 --approve --body "填写实际核对的版本、输入和结果"
```

需要修改时改用 `gh pr review 34 --request-changes --body "填写问题、复现步骤和修改要求"`，一般评论可用 `--comment`。不要对自己 PR 提交批准，也不要未重跑就复制「通过」结论。参数见 [gh pr review 官方文档](https://cli.github.com/manual/gh_pr_review)。

**合并 PR，仅供 A 执行。** 审查和检查完成后才运行；B/C 不执行此命令，也不启用自动合并：

```powershell
gh pr merge 34 --squash
```

不使用管理员绕过审查。合并后在网页核实结果并清理远端任务分支，本地按第 8.7 节同步。合并参数见 [gh pr merge 官方文档](https://cli.github.com/manual/gh_pr_merge)。

## 9. 遇到问题先找哪个文档

| 问题 | 入口 |
| --- | --- |
| 不知道项目要做什么 | [README](../../README.md) |
| 不知道任务怎样拆、谁审查、何时算完成 | [正式协作规范](../../CONTRIBUTING.md) |
| 不知道自己的 AgentArts 学习和实现顺序 | [B 路线](../学习/B_AgentArts学习路线_三天节点详版.md)、[C 路线](../学习/C_AgentArts学习路线_三天节点详版.md) |
| 不清楚字段、工作流或验收口径 | [主方案](../方案/智能冰箱项目实施方案_六周.md)第 9、12、13 节 |
| 想提出新功能、换路线或改变范围 | 先建提案 Issue，将新想法单列文档；获得用户确认后再更新固定方案和[确认记录](../归档/2026-10-25/智能冰箱方案与协作确认记录.md) |

本指南中的命令与界面操作参考 Git、GitHub 官方文档（核对日期 2026-10-23）；按钮名称可能随界面语言与版本变化。Desktop 与 CLI 均执行已经确认的正式协作规范。
